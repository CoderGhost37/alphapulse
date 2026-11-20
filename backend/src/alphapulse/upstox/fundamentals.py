"""Company statements and shareholding from Upstox for the current Nifty 500 members.

Upstox sends only the latest 4 quarters, 4 years and 4 shareholding quarters, so AlphaPulse keeps
every value it sees, exactly as sent: statement lines in crore, EPS in rupees and holdings in
percent. A value seen before writes nothing; a changed one (a restatement) adds a row known from
this run, and the old row stays.

Every run reads each member's quarterly income statement. Yearly statements (income, balance
sheet and cash flow, each with its line items) change once a year, so they are read only when
due: while any of the three has nothing stored, once the newest quarter ends more than
`YEAR_DUE_MONTHS` after the newest stored year, and in the member's refresh week, one week in
`REFRESH_WEEKS`. Shareholding is read while its newest stored quarter is older than the last
quarter to end. Consolidated statements are read first. Standalone ones are read too when the
consolidated statement has no periods or its newest period is stale, as for a company whose
consolidated accounts stopped years ago, and both are stored as sent. Each member commits on its
own, so a stopped run keeps what it stored and the next run converges.
"""

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Engine, func, insert, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import FundamentalSnapshot, PerShareSnapshot, ShareholdingSnapshot
from alphapulse.models.enums import PeriodKind, Source, Statement, StatementBasis
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox.catalogue import nifty_500_members
from alphapulse.upstox.client import UpstoxClient, open_client
from alphapulse.upstox.errors import UpstoxRefusedError, UpstoxResponseError
from alphapulse.upstox.keys import EquityKey
from alphapulse.upstox.statements import Shareholding, StatementResponse

log = logging.getLogger(__name__)

ARTIFACT_TYPE = "application/json"
# A newest period ending more than this many months before the IST month asked is stale: the
# next one should long be out. A quarter ending Jun 2026 is current until Dec 2026, and a year
# ending Mar 2026 until Sep 2027.
STALE_MONTHS = {PeriodKind.QUARTERLY: 6, PeriodKind.YEARLY: 18}
# A quarter ending more than this many months after the newest stored year closes a later year,
# whose results come out with that quarter's: a year ending Mar 2026 is due again once the
# Mar 2027 quarter is out.
YEAR_DUE_MONTHS = 9
REFRESH_WEEKS = 13


class FundamentalsError(RuntimeError):
    pass


@dataclass(frozen=True)
class Member:
    instrument_id: int
    key: EquityKey


@dataclass(frozen=True)
class Held:
    """What a member had stored before this run: the statements with a stored year, the newest
    stored year and the newest stored shareholding quarter.
    """

    yearly: frozenset[Statement] = frozenset()
    newest_year: date | None = None
    newest_holding: date | None = None


@dataclass(frozen=True)
class Checked:
    """What one member gave: each statement, period kind and basis with periods, whether its
    yearly statements and shareholding were read, how many consolidated statements were stale,
    the rows this run added, `restated` of them changing a value already known, and the names
    Upstox sent that are not kept.
    """

    read: frozenset[tuple[Statement, PeriodKind, StatementBasis]]
    yearly_read: bool
    holdings_read: bool
    stale: int = 0
    rows: int = 0
    restated: int = 0
    skipped: frozenset[str] = frozenset()


def _months(month: date) -> int:
    return month.year * 12 + month.month - 1


def is_stale(month: date, kind: PeriodKind, at: datetime) -> bool:
    asked = at.astimezone(IST).date()
    return _months(asked) - _months(month) > STALE_MONTHS[kind]


def is_current(statement: StatementResponse, at: datetime) -> bool:
    newest = statement.newest
    return newest is not None and not is_stale(newest, statement.period_kind, at)


def last_quarter_end(at: datetime) -> date:
    """The first day of the month the last quarter to end before `at` ended in."""
    months = _months(at.astimezone(IST).date())
    ended = months - months % 3 - 1
    return date(ended // 12, ended % 12 + 1, 1)


def yearly_due(member: Member, held: Held, newest_quarter: date | None, at: datetime) -> bool:
    if held.yearly != set(Statement) or held.newest_year is None:
        return True
    if newest_quarter and _months(newest_quarter) - _months(held.newest_year) > YEAR_DUE_MONTHS:
        return True
    # Weeks run Sunday to Saturday, so a catch-up run keeps the missed Sunday's week.
    week = at.astimezone(IST).date().toordinal() // 7
    return (week + member.instrument_id) % REFRESH_WEEKS == 0


def holdings_due(held: Held, at: datetime) -> bool:
    return held.newest_holding is None or held.newest_holding < last_quarter_end(at)


def read_statements(
    client: UpstoxClient, isin: str, statement: Statement, kind: PeriodKind, at: datetime
) -> list[StatementResponse]:
    """The consolidated statement, and the standalone one unless consolidated is current. Only
    statements with periods are returned.
    """
    consolidated = client.statement(isin, statement, StatementBasis.CONSOLIDATED, kind)
    if is_current(consolidated, at):
        return [consolidated]
    standalone = client.statement(isin, statement, StatementBasis.STANDALONE, kind)
    return [s for s in (consolidated, standalone) if s.values or s.per_share]


def held_before(session: Session, members: Iterable[Member]) -> dict[int, Held]:
    ids = [member.instrument_id for member in members]
    row, share = FundamentalSnapshot, ShareholdingSnapshot
    years = session.execute(
        select(row.instrument_id, row.statement, func.max(row.period_month))
        .where(row.instrument_id.in_(ids), row.period_kind == PeriodKind.YEARLY)
        .group_by(row.instrument_id, row.statement)
    ).all()
    holdings = dict(
        session.execute(
            select(share.instrument_id, func.max(share.quarter_month))
            .where(share.instrument_id.in_(ids))
            .group_by(share.instrument_id)
        ).all()
    )
    stored: dict[int, dict[Statement, date]] = defaultdict(dict)
    for id_, statement, newest in years:
        stored[id_][statement] = newest
    return {
        id_: Held(
            frozenset(stored[id_]), max(stored[id_].values(), default=None), holdings.get(id_)
        )
        for id_ in ids
    }


def _latest[L](rows: Iterable[tuple[date, L, Decimal]]) -> dict[tuple[date, L], Decimal]:
    """Each period and line's value as known now, from rows oldest first, so the latest wins."""
    return {(month, line): value for month, line, value in rows}


def _changed[K](known: Mapping[K, Decimal], sent: Mapping[K, Decimal]) -> dict[K, Decimal]:
    return {key: value for key, value in sent.items() if known.get(key) != value}


def _artifact_id(session: Session, store: RawStore, path: str, body: bytes, now: datetime) -> int:
    artifact = store.put(
        session,
        source=Source.UPSTOX,
        name=f"GET {path}",
        content=body,
        content_type=ARTIFACT_TYPE,
        fetched_at=now,
    )
    return artifact.id


def write_statement(
    session: Session, store: RawStore, member: Member, statement: StatementResponse, now: datetime
) -> tuple[int, int]:
    """Add each new or changed value and return how many rows were added and restated."""
    row, share = FundamentalSnapshot, PerShareSnapshot
    known = _latest(
        session.execute(
            select(row.period_month, row.line, row.value)
            .where(
                row.instrument_id == member.instrument_id,
                row.statement == statement.statement,
                row.basis == statement.basis,
                row.period_kind == statement.period_kind,
            )
            .order_by(row.known_from)
        )
    )
    known_per_share = (
        _latest(
            session.execute(
                select(share.period_month, share.line, share.rupees)
                .where(share.instrument_id == member.instrument_id, share.basis == statement.basis)
                .order_by(share.known_from)
            )
        )
        if statement.per_share
        else {}
    )
    values = _changed(known, statement.values)
    per_share = _changed(known_per_share, statement.per_share)
    if not values and not per_share:
        return 0, 0
    artifact_id = _artifact_id(session, store, statement.path, statement.body, now)
    common = {"instrument_id": member.instrument_id, "basis": statement.basis, "known_from": now}
    if values:
        session.execute(
            insert(row),
            [
                common
                | {
                    "statement": statement.statement,
                    "period_kind": statement.period_kind,
                    "period_month": month,
                    "line": line,
                    "value": value,
                    "raw_artifact_id": artifact_id,
                }
                for (month, line), value in sorted(values.items())
            ],
        )
    if per_share:
        session.execute(
            insert(share),
            [
                common
                | {
                    "period_month": month,
                    "line": line,
                    "rupees": value,
                    "raw_artifact_id": artifact_id,
                }
                for (month, line), value in sorted(per_share.items())
            ],
        )
    restated = sum(1 for key in values if key in known) + sum(
        1 for key in per_share if key in known_per_share
    )
    return len(values) + len(per_share), restated


def write_shareholding(
    session: Session, store: RawStore, member: Member, holding: Shareholding, now: datetime
) -> tuple[int, int]:
    share = ShareholdingSnapshot
    known = _latest(
        session.execute(
            select(share.quarter_month, share.holder, share.percent)
            .where(share.instrument_id == member.instrument_id)
            .order_by(share.known_from)
        )
    )
    changed = _changed(known, holding.percents)
    if not changed:
        return 0, 0
    artifact_id = _artifact_id(session, store, holding.path, holding.body, now)
    session.execute(
        insert(share),
        [
            {
                "instrument_id": member.instrument_id,
                "quarter_month": month,
                "holder": holder,
                "known_from": now,
                "percent": percent,
                "raw_artifact_id": artifact_id,
            }
            for (month, holder), percent in sorted(changed.items())
        ],
    )
    return len(changed), sum(1 for key in changed if key in known)


def refresh(
    engine: Engine,
    client: UpstoxClient,
    store: RawStore,
    member: Member,
    held: Held,
    now: datetime,
) -> Checked:
    isin = member.key.isin
    statements = read_statements(client, isin, Statement.INCOME, PeriodKind.QUARTERLY, now)
    newest_quarter = max((s.newest for s in statements if s.newest), default=None)
    yearly = yearly_due(member, held, newest_quarter, now)
    if yearly:
        statements += [
            response
            for statement in Statement
            for response in read_statements(client, isin, statement, PeriodKind.YEARLY, now)
        ]
    holding = client.share_holdings(isin) if holdings_due(held, now) else None
    with Session(engine) as session, session.begin():
        written = [write_statement(session, store, member, s, now) for s in statements]
        if holding is not None:
            written.append(write_shareholding(session, store, member, holding, now))
    return Checked(
        frozenset((s.statement, s.period_kind, s.basis) for s in statements),
        yearly,
        holding is not None,
        sum(
            1
            for s in statements
            if s.basis == StatementBasis.CONSOLIDATED and not is_current(s, now)
        ),
        sum(rows for rows, _ in written),
        sum(restated for _, restated in written),
        frozenset[str]().union(
            *(s.skipped for s in statements), holding.skipped if holding else ()
        ),
    )


def refresh_all(context: JobContext, client: UpstoxClient, store: RawStore) -> int:
    engine, now = context.engine, context.started_at
    with Session(engine) as session:
        found, not_on_upstox = nifty_500_members(session)
        members = [Member(id_, key) for id_, key in found]
        held = held_before(session, members)
    checked: list[Checked] = []
    failed: list[str] = []
    try:
        for member in members:
            try:
                checked.append(
                    refresh(engine, client, store, member, held[member.instrument_id], now)
                )
            except (UpstoxResponseError, UpstoxRefusedError) as error:
                reason = {"isin": member.key.isin, "reason": str(error)}
                log.warning("fundamentals failed for one member", extra=reason)
                failed.append(member.key.isin)
    finally:
        log.info(
            "fundamentals stored",
            extra={
                "members": len(members),
                "with_data": sum(1 for c in checked if c.read),
                "standalone": sum(
                    1 for c in checked if any(b == StatementBasis.STANDALONE for *_, b in c.read)
                ),
                "stale_consolidated": sum(c.stale for c in checked),
                "empty": sum(1 for c in checked if not c.read),
                "yearly_read": sum(1 for c in checked if c.yearly_read),
                "holdings_read": sum(1 for c in checked if c.holdings_read),
                "failed": len(failed),
                "not_reached": len(members) - len(checked) - len(failed),
                "not_on_upstox": len(not_on_upstox),
                "rows": sum(c.rows for c in checked),
                "restated": sum(c.restated for c in checked),
                "skipped_names": sorted(frozenset[str]().union(*(c.skipped for c in checked))),
                "requests": client.requests_sent,
            },
        )
    if failed:
        raise FundamentalsError(
            f"{len(failed)} of {len(members)} members failed, the rest are stored: "
            + ", ".join(failed)
        )
    return sum(c.rows for c in checked)


def fundamentals(context: JobContext) -> int:
    settings = Settings()
    with open_client(settings) as client:
        return refresh_all(context, client, RawStore(settings.raw_data_dir))
