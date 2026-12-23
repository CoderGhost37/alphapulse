"""One-shot commands. Each returns the process exit code."""

import getpass
import re
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx2
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse import auth
from alphapulse.amfi.backfill import BackfillBusyError, Scope, WindowOutcome, backfill
from alphapulse.amfi.http import amfi_client
from alphapulse.cas import importer as cas_importer
from alphapulse.cas.statement import CasReadError, read_cas
from alphapulse.clock import IST, Clock, utc_now
from alphapulse.corporate_actions.importer import import_nse_file
from alphapulse.daily import store as daily_store
from alphapulse.db import create_db_engine
from alphapulse.groww.trade_import import TradeImport, Verdict, import_trades
from alphapulse.instruments import tracking
from alphapulse.jobs.job import JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.market_calendar_store import import_holiday_list, parse_holiday_csv
from alphapulse.models import IndexMembership, Instrument, SectorBacktest
from alphapulse.models.enums import (
    AssetClass,
    HistoryWindowStatus,
    JobStatus,
    Source,
    UpstoxSegment,
)
from alphapulse.picks import plan_store
from alphapulse.picks.plan import PlanWaiting
from alphapulse.raw_store import RawStore
from alphapulse.scoring.backtest import take_backtest
from alphapulse.settings import Settings
from alphapulse.tax import rules as tax_rules
from alphapulse.tax import schemes as tax_schemes
from alphapulse.telegram import TelegramError, open_telegram, read_bot
from alphapulse.universe.caps import CapImport, CaptureOutcome, import_cap_file
from alphapulse.universe.importer import NIFTY_500, import_constituents
from alphapulse.upstox import UpstoxError, UpstoxLoginMissingError, open_client
from alphapulse.upstox.catalogue import equity_keys, listed_counts
from alphapulse.valuation.importer import import_valuations
from alphapulse.valuation.parsing import ValuationFileError


def run_job(settings: Settings, name: str) -> int:
    """Run a job in this process under its lock, as a manual run."""
    engine = create_db_engine(settings)
    try:
        result = Runner(engine).run_now(JOBS[name])
    finally:
        engine.dispose()
    outcome = f"{name} run {result.run_id} {result.status}"
    if result.status is JobStatus.SUCCEEDED:
        print(f"{outcome}, {result.rows_changed} rows changed")
        return 0
    print(f"{outcome}: {result.error}")
    return 1


PLAN_WAITING = {
    PlanWaiting.NO_GROWW_SYNC: "Groww's holdings have never synced.",
    PlanWaiting.STALE_GROWW_SYNC: "Groww's latest sync is older than the previous trading "
    "session. Run the groww_holdings job first.",
    PlanWaiting.MISSING_CLOSE: "A pick or a holding has no daily close on file. Run the "
    "daily_bars job first.",
    PlanWaiting.NO_STOCK_MONEY: "Groww's holdings have no stock money to split.",
    PlanWaiting.INCOMPLETE_GROWW_SYNC: "Groww's latest sync left a holding unsaved, such as an "
    "ISIN the app does not know. See the groww_holdings run on Settings, System.",
    PlanWaiting.SPLIT_PENDING: "A split or bonus went ex after a stock's last close. Wait for "
    "the next daily_bars run.",
}


def plan_cash(text: str) -> Decimal:
    """Money he states is waiting in Groww, as the rebuild route takes it."""
    if re.fullmatch(plan_store.CASH_PATTERN, text) is None:
        raise ValueError(
            "give rupees as up to 12 digits with at most two decimal places and no commas, such as "
            "54000"
        )
    return Decimal(text)


def rebuild_plan(settings: Settings, clock: Clock = utc_now, cash: Decimal | None = None) -> int:
    """Build a new fund picks plan from today's holdings whatever the state of the current one,
    under the same data conditions, as a manual run of the `picks_plan` job and under its lock.
    `cash` is money he states is waiting in Groww, counted with his stocks; without it the plan
    counts his stocks only, as the job's does.
    """
    built: list[plan_store.Built] = []

    def rebuild(context: JobContext) -> int:
        built.append(plan_store.build(context.session, context.started_at, rebuild=True, cash=cash))
        return built[-1].rows

    engine = create_db_engine(settings)
    try:
        result = Runner(engine, clock=clock).run_now(replace(JOBS["picks_plan"], run=rebuild))
    finally:
        engine.dispose()
    if result.status is not JobStatus.SUCCEEDED:
        print(f"picks_plan run {result.run_id} {result.status}: {result.error}")
        return 1
    found = built[-1]
    if found.plan_id is None:
        if found.waiting is not None:
            why = PLAN_WAITING.get(found.waiting, found.waiting.value)
        elif found.late_tick is not None:
            late = found.late_tick
            why = (
                f"{late.name} was ticked at {late.placed_at.astimezone(IST):%d %b %Y %H:%M} IST, "
                f"after Groww's latest sync at {late.synced_at.astimezone(IST):%d %b %Y %H:%M} "
                "IST. Rebuild with --cash after Groww's next sync."
            )
        elif found.refused is plan_store.RebuildRefusal.NO_FUND_LIST:
            why = "No month of fund holdings that covers enough schemes is stored."
        else:
            why = "The month's fund file changed while the plan was worked out. Run it again."
        print(f"No plan was built. {why}")
        return 1
    counted = "" if cash is None else f", counting {cash} rupees of money in Groww"
    print(
        f"Built plan {found.plan_id} with {found.rows - 1} steps{counted}. Ticks on the old plan "
        "stay on it."
    )
    return 0


TODAY_WAITING = {
    daily_store.DayWaiting.NOT_TRADING_DAY: "Today is not a trading day.",
    daily_store.DayWaiting.NO_GROWW_SYNC: "Groww has never synced.",
    daily_store.DayWaiting.GROWW_NOT_TODAY: "Groww has not synced today.",
    daily_store.DayWaiting.INCOMPLETE_GROWW_SYNC: "Groww's latest sync left a holding unsaved.",
    daily_store.DayWaiting.NO_PRICES: "The previous session's closes are not all stored yet.",
    daily_store.DayWaiting.MISSED: "Today's session has closed, so no order can go in today.",
}


def build_today(settings: Settings, clock: Clock = utc_now) -> int:
    """Build today's calls now under the `daily_calls` job's conditions and lock."""
    # Plain values, read inside the job's session: its row is detached once the job commits.
    found: list[tuple[date, date, int, bool] | daily_store.DayWaiting] = []

    def build(context: JobContext) -> int:
        built = daily_store.build(context.session, context.started_at)
        if isinstance(built, daily_store.DayWaiting):
            found.append(built)
            return 0
        row = built.row
        found.append((row.trade_date, row.prices_session, len(row.body["day"]["calls"]), built.new))
        return 1 if built.new else 0

    engine = create_db_engine(settings)
    try:
        result = Runner(engine, clock=clock).run_now(replace(JOBS["daily_calls"], run=build))
    finally:
        engine.dispose()
    if result.status is not JobStatus.SUCCEEDED:
        print(f"daily_calls run {result.run_id} {result.status}: {result.error}")
        return 1
    (outcome,) = found
    if isinstance(outcome, daily_store.DayWaiting):
        print(f"No calls were built. {TODAY_WAITING.get(outcome, outcome.value)}")
        return 1
    trade_date, prices_session, calls, new = outcome
    if not new:
        print(f"Today's calls for {trade_date:%d %b %Y} were already stored; they stay.")
        return 0
    print(
        f"Built {calls} calls for {trade_date:%d %b %Y} from the closes of "
        f"{prices_session:%d %b %Y}."
    )
    return 0


def import_calendar(settings: Settings, year: int, path: Path) -> int:
    """Load a year's full holiday list from a CSV Kushagra made, as a manual source."""
    entries = parse_holiday_csv(path.read_text())
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            written = import_holiday_list(session, year, entries, Source.MANUAL, utc_now())
            session.commit()
    finally:
        engine.dispose()
    print(f"loaded {written} calendar days for {year}")
    return 0


def backtest_sectors(settings: Settings) -> int:
    """Run the sector model's backtest now and print its summary."""
    engine = create_db_engine(settings)
    started = time.monotonic()
    try:
        with Session(engine) as session:
            result = take_backtest(session, now=utc_now())
            session.commit()
            run = session.get_one(SectorBacktest, result.run_id)
            used, summary = run.settings, run.summary
    finally:
        engine.dispose()
    print(
        f"backtest {result.run_id} {result.outcome}, {result.rows_written} rows written "
        f"in {time.monotonic() - started:.1f} s: months {used['first_month']} to "
        f"{used['last_month']}, factors read {', '.join(used['factors_read'])}"
    )
    for horizon, found in summary.items():
        overall = found["overall"]
        print(
            f"{horizon} months: {overall['months']} tested, hit rate {overall['hit_rate']}%, "
            f"mean spread {overall['mean_spread']}, median spread {overall['median_spread']}, "
            f"top third less Nifty 500 {overall['mean_top_less_nifty']} (percentage points)"
        )
    return 0


def _describe(outcome: WindowOutcome) -> str:
    window = f"{outcome.from_date} to {outcome.to_date}"
    if outcome.status is HistoryWindowStatus.FAILED:
        return f"{window}: failed: {outcome.error}"
    done = "done" if outcome.fetched else "done earlier, not fetched again"
    return (
        f"{window}: {done}, {outcome.rows_changed} rows changed, "
        f"{outcome.disagreements} stored NAVs disagreed and were kept"
    )


def backfill_history(settings: Settings, scope: Scope) -> int:
    """Fetch AMFI NAV history for one AMC window by window. Rerun it to resume."""
    engine = create_db_engine(settings)
    try:
        with (
            engine.connect() as connection,
            Session(bind=connection) as session,
            amfi_client() as client,
        ):
            outcomes = backfill(
                session,
                scope,
                client=client,
                store=RawStore(settings.raw_data_dir),
                clock=utc_now,
                sleep=time.sleep,
                delay_seconds=settings.amfi_history_delay_seconds,
            )
    except BackfillBusyError as error:
        print(error)
        return 1
    finally:
        engine.dispose()
    for outcome in outcomes:
        print(_describe(outcome))
    return 0 if all(o.status is HistoryWindowStatus.DONE for o in outcomes) else 1


def import_universe(settings: Settings, index_code: str, as_of: date, path: Path) -> int:
    """Load an index constituent file Kushagra downloaded, as of the date it describes."""
    content = path.read_bytes()
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            result = import_constituents(
                session,
                RawStore(settings.raw_data_dir),
                index_code=index_code,
                as_of=as_of,
                file_name=path.name,
                content=content,
                now=utc_now(),
            )
            session.commit()
    finally:
        engine.dispose()
    print(
        f"{index_code} as of {as_of}: {result.members} members, {result.added} added, "
        f"{result.removed} removed, {result.skipped} placeholder rows skipped, "
        f"{result.to_review} sector placements to review"
    )
    return 0


def import_corporate_actions(settings: Settings, path: Path) -> int:
    """Load NSE's corporate actions CSV for equities as Kushagra downloaded it."""
    content = path.read_bytes()
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            imported = import_nse_file(
                session,
                RawStore(settings.raw_data_dir),
                file_name=path.name,
                content=content,
                now=utc_now(),
            )
            session.commit()
            upload = imported.file
            print(
                f"{path.name}: {upload.lines} lines. Bonuses and splits: {upload.added} stored, "
                f"{upload.already_stored} already stored from an earlier file, "
                f"{upload.listed_by_upstox} already listed by Upstox. {upload.dividends} "
                f"dividends and {upload.other} other lines counted and not stored."
            )
            for problem in upload.problems:
                print(
                    f"Line {problem['line']} ({problem['symbol'] or 'no symbol'}, "
                    f"{problem['purpose']!r}): {problem['reason']}"
                )
            for dispute in imported.disputes:
                print(f"Disagreement: {dispute.text()}.")
    finally:
        engine.dispose()
    return 0


def _trade_sentences(name: str, result: TradeImport) -> list[str]:
    def some(count: int, one: str) -> str:
        return f"{count} {one}" if count == 1 else f"{count} {one}s"

    would = "would be " if result.checked_only else ""
    lines = [
        f"{name}: {some(result.rows, 'row')} from {result.period_start:%d %b %Y} to "
        f"{result.period_end:%d %b %Y}, {result.executed} executed. Checked against Groww's "
        f"holdings of {result.holdings_as_of:%d %b %Y}."
    ]
    if result.not_executed:
        left_out = ", ".join(f"{count} {status}" for status, count in result.not_executed.items())
        lines.append(f"Rows that did not execute, left out: {left_out}.")
    if result.earlier_files:
        lines.append(
            f"Read together with {some(result.earlier_files, 'trade export')} kept earlier."
        )
    if result.earlier_unreadable:
        lines.append(
            f"{some(result.earlier_unreadable, 'trade export')} kept earlier could not be read "
            "again."
        )
    lines.append(
        f"{some(result.count(Verdict.IMPORTED), 'instrument')} {would}imported with "
        f"{some(result.added, 'transaction')}, {result.count(Verdict.ALREADY_IMPORTED)} already "
        f"imported, {result.count(Verdict.SKIPPED)} skipped."
    )
    for outcome in result.outcomes:
        match outcome.verdict:
            case Verdict.IMPORTED:
                lines.append(
                    f"  {outcome.symbol}: {would}imported, {outcome.added} of its "
                    f"{some(outcome.trades, 'trade')} new."
                )
            case Verdict.ALREADY_IMPORTED:
                note = f" {outcome.reason}" if outcome.reason else ""
                lines.append(f"  {outcome.symbol}: already imported.{note}")
            case Verdict.SKIPPED:
                lines.append(f"  {outcome.symbol}: skipped. {outcome.reason}")
    if result.checked_only:
        lines.append("Only checked: nothing was written.")
    return lines


def import_trade_export(settings: Settings, path: Path, *, check_only: bool) -> int:
    """Load Groww's stocks trade export as Kushagra downloaded it, or only check it."""
    content = path.read_bytes()
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            result = import_trades(
                session,
                RawStore(settings.raw_data_dir),
                content=content,
                now=utc_now(),
                check_only=check_only,
            )
            if check_only:
                session.rollback()
            else:
                session.commit()
    finally:
        engine.dispose()
    for line in _trade_sentences(path.name, result):
        print(line)
    return 0


def _read_cas_password(from_stdin: bool) -> str:
    """The statement's password from a hidden prompt or one piped line. Never an argument or an
    environment variable, so it stays out of shell history and process listings.
    """
    if from_stdin:
        if sys.stdin.isatty():
            raise ValueError(
                "--password-stdin reads piped input only. At a terminal, leave it off to be "
                "prompted."
            )
        return sys.stdin.readline().removesuffix("\n").removesuffix("\r")
    if not sys.stdin.isatty():
        raise ValueError("Run this at a terminal, or pipe the password with --password-stdin.")
    return getpass.getpass("Statement password: ")


def _cas_sentences(name: str, result: cas_importer.CasImportResult) -> list[str]:
    verdicts = cas_importer.Verdict
    would = "would be " if result.checked_only else ""
    start = f"{result.period_from:%d %b %Y}" if result.period_from else "an unread date"
    lines = [
        f"{name}: {result.file_type} statement from {start} to {result.period_to:%d %b %Y}, "
        f"{result.folios} folio(s), {len(result.outcomes)} scheme(s). Read by {result.parser}.",
        f"{result.count(verdicts.IMPORTED)} scheme(s) {would}imported with {result.added} "
        f"transaction(s), {result.count(verdicts.ALREADY_IMPORTED)} already imported, "
        f"{result.count(verdicts.BLOCKED)} blocked.",
    ]
    lines += [f"Warning: {warning}" for warning in result.warnings]
    for outcome in result.outcomes:
        title = f"  {outcome.amc} {outcome.folio} {outcome.name}"
        match outcome.verdict:
            case verdicts.IMPORTED:
                lines.append(f"{title}: {would}imported, {outcome.added} new row(s).")
            case verdicts.ALREADY_IMPORTED:
                lines.append(f"{title}: already imported.")
            case verdicts.BLOCKED:
                lines.append(f"{title}: blocked.")
                lines += [f"    {reason}" for reason in outcome.reasons]
        lines += [f"    Note: {note}" for note in outcome.notes]
    if result.checked_only:
        lines.append("Only checked: nothing was written.")
    return lines


def import_cas(settings: Settings, path: Path, *, check_only: bool, password_stdin: bool) -> int:
    """Read a CAMS and KFintech Detailed CAS and import it, or only check it. The password is
    read here and passed to the reader's child process on a pipe.
    """
    content = path.read_bytes()
    password = _read_cas_password(password_stdin)
    try:
        statement = read_cas(content, password)
    except CasReadError as refused:
        print(f"{path.name}: not read. {refused}", file=sys.stderr)
        return 1
    finally:
        del password
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            try:
                result = cas_importer.import_statement(
                    session, statement, now=utc_now(), check_only=check_only
                )
            except cas_importer.CasImportRefusedError as refused:
                print(f"{path.name}: not imported. {refused}", file=sys.stderr)
                return 1
            if check_only:
                session.rollback()
            else:
                session.commit()
    finally:
        engine.dispose()
    for line in _cas_sentences(path.name, result):
        print(line)
    return 0


def import_nifty_pe(settings: Settings, index_code: str, paths: list[Path]) -> int:
    """Load P/E, P/B and dividend yield CSVs Kushagra downloaded from niftyindices.com, each in
    its own transaction. Exits 1 when any file could not be read or loaded nothing.
    """
    failed = 0
    engine = create_db_engine(settings)
    store = RawStore(settings.raw_data_dir)
    try:
        for path in paths:
            try:
                content = path.read_bytes()
                with Session(engine) as session:
                    result = import_valuations(
                        session,
                        store,
                        file_name=path.name,
                        content=content,
                        now=utc_now(),
                        index_code=index_code,
                    )
                    session.commit()
            except (OSError, ValuationFileError) as error:
                failed += 1
                print(f"{path}: not loaded: {error}")
                continue
            days = [row.day for row in result.parsed.rows]
            print(
                f"{path}: {index_code} {min(days):%d %b %Y} to {max(days):%d %b %Y}. Days added "
                f"{result.added}, revised {result.revised}, unchanged {result.unchanged}. "
                f"Lines rejected {len(result.parsed.rejected)}."
            )
            for line in result.parsed.rejected:
                print(f"  line {line.line} {line.reason}: {line.text}")
    finally:
        engine.dispose()
    return 1 if failed else 0


def _cap_sentences(result: CapImport) -> list[str]:
    uploaded, in_use = result.uploaded, result.in_use
    period = f"the six months ended {uploaded.period_end:%d %b %Y}"
    current = f"the six months ended {in_use.period_end:%d %b %Y}"
    match result.outcome:
        case CaptureOutcome.IN_USE:
            lines = [f"AMFI list for {period}: {uploaded.entries} companies. Now in use."]
        case CaptureOutcome.HISTORY:
            lines = [
                f"AMFI list for {period}: {uploaded.entries} companies. Kept as history. "
                f"The list in use is still the one for {current}."
            ]
        case CaptureOutcome.UNCHANGED:
            lines = [f"This file is already the latest list for {period}. Nothing changed."]
            if in_use.id != uploaded.id:
                lines.append(f"The list in use is the one for {current}.")
    counts = result.members
    if counts.members:
        lines.append(
            f"{NIFTY_500} members: {counts.large} large, {counts.mid} mid, {counts.small} small, "
            f"{counts.not_in_list} not in the list."
        )
    else:
        lines.append(f"No {NIFTY_500} members are loaded yet.")
    return lines


def import_cap_list(settings: Settings, path: Path) -> int:
    """Load AMFI's market-cap list XLSX as Kushagra downloaded it."""
    content = path.read_bytes()
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            result = import_cap_file(
                session,
                RawStore(settings.raw_data_dir),
                file_name=path.name,
                content=content,
                clock=utc_now,
            )
            session.commit()
    finally:
        engine.dispose()
    for line in _cap_sentences(result):
        print(line)
    return 0


def _login_sentence(
    settings: Settings, transport: httpx2.BaseTransport | None, clock: Clock
) -> str:
    with open_client(settings, transport=transport, clock=clock) as client:
        status = client.market_status()
        expires = client.login_expires_at
    if expires is None:
        raise UpstoxLoginMissingError("a signed read succeeded without a login")
    days = (expires - clock()).days
    until = f"{expires.astimezone(IST):%d %b %Y} ({days} days)"
    return f"Upstox login valid until {until}. NSE is {status}."


def _catalogue_sentence(session: Session) -> str | None:
    counts = listed_counts(session)
    listings, indices = counts[UpstoxSegment.NSE_EQ], counts[UpstoxSegment.NSE_INDEX]
    if not listings:
        return None
    members = list(
        session.scalars(
            select(Instrument.isin)
            .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
            .where(IndexMembership.index_code == NIFTY_500, IndexMembership.valid_to.is_(None))
        )
    )
    sentence = f"Catalogue: {listings:,} NSE listings and {indices:,} indices."
    if not members:
        return f"{sentence} No {NIFTY_500} members are loaded yet."
    listed = len(equity_keys(session, members))
    return f"{sentence} {listed} of {len(members)} {NIFTY_500} members listed."


def upstox_check(
    settings: Settings,
    *,
    transport: httpx2.BaseTransport | None = None,
    clock: Clock = utc_now,
) -> int:
    try:
        login = _login_sentence(settings, transport, clock)
    except UpstoxError as error:
        login = f"Upstox login not usable: {error}"
        usable = False
    else:
        usable = True
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            catalogue = _catalogue_sentence(session)
    finally:
        engine.dispose()
    print(login)
    print(catalogue or "Catalogue: empty. Run `alphapulse job run upstox_instruments`.")
    return 0 if usable and catalogue else 1


TELEGRAM_TEST = "AlphaPulse can reach this chat. Suggestions and reminders are copied here."


def telegram_test(settings: Settings, *, transport: httpx2.BaseTransport | None = None) -> int:
    try:
        bot = read_bot(settings)
        if bot is None:
            print("Telegram is off: TELEGRAM_BOT_TOKEN_FILE and TELEGRAM_CHAT_ID are not set.")
            return 1
        with open_telegram(bot, transport) as chat:
            chat.send(TELEGRAM_TEST)
    except TelegramError as error:
        print(f"The test message was not sent. {error}")
        return 1
    print("Telegram took the test message.")
    return 0


def _read_new_password(from_stdin: bool, check: Callable[[str], None], prompt: str) -> str:
    """The password from a hidden prompt typed twice, or one piped line, held to `check`. Never
    an argument or an environment variable, so it stays out of shell history and process
    listings.
    """
    if from_stdin:
        if sys.stdin.isatty():
            raise auth.PasswordRuleError(
                "--from-stdin reads piped input only. At a terminal, leave it off to be prompted."
            )
        return sys.stdin.readline().removesuffix("\n").removesuffix("\r")
    if not sys.stdin.isatty():
        raise auth.PasswordRuleError(
            "Run this at a terminal, or pipe the password with --from-stdin."
        )
    first = getpass.getpass(prompt)
    check(first)
    if getpass.getpass("Again: ") != first:
        raise auth.PasswordRuleError("The two passwords differ.")
    return first


def set_password(settings: Settings, *, from_stdin: bool) -> int:
    """Sets the login password and ends every session."""
    engine = create_db_engine(settings)
    try:
        password = _read_new_password(from_stdin, auth.check_password_rules, "New password: ")
        with Session(engine) as session:
            result = auth.set_password(
                session, password, utc_now(), via="stdin" if from_stdin else "terminal"
            )
    except auth.PasswordRuleError as refused:
        print(f"Password not set. {refused}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"Password set. Ended {result.sessions_ended} session(s); log in again in the browser.")
    return 0


def set_portfolio_lock(settings: Settings, *, from_stdin: bool) -> int:
    """Sets the portfolio password and ends every unlock."""
    engine = create_db_engine(settings)
    try:
        password = _read_new_password(
            from_stdin, auth.check_portfolio_password_rules, "New portfolio password: "
        )
        with Session(engine) as session:
            result = auth.set_portfolio_lock(
                session, password, utc_now(), via="stdin" if from_stdin else "terminal"
            )
    except auth.PasswordRuleError as refused:
        print(f"Portfolio lock not set. {refused}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(
        f"Portfolio lock set. Ended {result.unlocks_ended} unlock(s); the portfolio screens "
        "now ask for this password."
    )
    return 0


def clear_portfolio_lock(settings: Settings) -> int:
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            cleared = auth.clear_portfolio_lock(session)
    finally:
        engine.dispose()
    if cleared:
        print("Portfolio lock cleared. Anyone who logs in sees the portfolio.")
    else:
        print("No portfolio lock was set; nothing changed.")
    return 0


def auth_status(settings: Settings) -> int:
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            now = utc_now()
            found = auth.status(session, now)
    finally:
        engine.dispose()
    if found.password_set_at is None:
        print(f"No password is set, so every protected route answers 503. {auth.NO_PASSWORD}")
        return 0
    print(f"Password set {found.password_set_at.astimezone(IST):%d %b %Y %H:%M} IST.")
    print(f"Live sessions: {found.live_sessions}.")
    for source, until in found.logins_refused.items():
        print(f"Logins from {source} refused until {until.astimezone(IST):%H:%M} IST.")
    if found.portfolio_lock_set_at is None:
        print(f"{auth.NO_PORTFOLIO_LOCK} Until then anyone who logs in sees the portfolio.")
        return 0
    print(f"Portfolio lock set {found.portfolio_lock_set_at.astimezone(IST):%d %b %Y %H:%M} IST.")
    print(f"Live unlocks: {found.live_unlocks}.")
    for source, until in found.unlocks_refused.items():
        print(f"Unlocks from {source} refused until {until.astimezone(IST):%H:%M} IST.")
    return 0


def seed_tax_rules(settings: Settings, clock: Clock = utc_now) -> int:
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            changed = tax_rules.sync_tax_rules(session, now=clock())
            session.commit()
    finally:
        engine.dispose()
    total = len(tax_rules.SEEDED_RULES)
    print(
        f"{changed} of {total} tax rules written" if changed else f"all {total} tax rules unchanged"
    )
    return 0


def classify_schemes(settings: Settings, clock: Clock = utc_now) -> int:
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            changed = tax_schemes.classify_schemes(session, now=clock())
            session.commit()
    finally:
        engine.dispose()
    print(f"{changed} scheme tax classes written")
    return 0


def track_etf(
    settings: Settings, isin: str, asset_class: AssetClass, clock: Clock = utc_now
) -> int:
    """Track a listed fund unit as a gold or silver ETF, audited, so the daily bars job fetches
    it from its next run.
    """
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            try:
                changed = tracking.track(session, isin, asset_class, now=clock())
            except (tracking.TrackRefusedError, tracking.NotListedError) as refused:
                print(f"Not tracked. {refused}", file=sys.stderr)
                return 1
            session.commit()
    finally:
        engine.dispose()
    if changed:
        print(f"{isin} tracked as a {asset_class.value} ETF; the next daily bars run fetches it.")
    else:
        print(f"{isin} was already tracked as a {asset_class.value} ETF; nothing changed.")
    return 0


def untrack_etf(settings: Settings, isin: str, clock: Clock = utc_now) -> int:
    """Stop tracking an ETF. Its asset class and stored bars stay."""
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            try:
                tracking.untrack(session, isin, now=clock())
            except tracking.NotTrackedError as refused:
                print(f"Nothing changed. {refused}", file=sys.stderr)
                return 1
            session.commit()
    finally:
        engine.dispose()
    print(f"{isin} untracked; its stored bars stay.")
    return 0
