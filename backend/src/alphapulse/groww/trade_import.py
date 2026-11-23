"""Import Groww's stocks trade export into the ledger, an instrument at a time and only when
its trades account for the whole holding.

An export covers a period, and shares can be older than it, so a file alone is partial
history. A trade becomes a transaction only as part of an instrument whose ledger, once every
trade on file is added, replays from nothing with no sell beyond what was bought and ends at
exactly the quantity in Groww's latest holdings sync, 0 for a name Groww no longer lists. That
is the check Holdings makes: the holding's lots are rebuilt as any ledger change rebuilds
them, stored splits, bonuses and demergers included, and reconciled against the sync. An
instrument that fails is left as it was, with nothing of it written, and is named with the
reason.

Shares allotted in a demerger are in no export. Once the demerger is confirmed they are lots
without any trade, so a company held only that way is not in a file and reconciles on its own,
and one also bought on the market imports when its trades and the allotted shares together
reach Groww's quantity. A company that left another is settled after it, since its allotted
shares come from that one's lots, and the lots of such a company are rebuilt whenever the
other's trades are imported.

The trades on file are those of this file and of every trade export kept before it, joined on
the exchange, the exchange's id and the IST date. So the earlier years, exported later,
complete an instrument the first file could not, and a file loaded twice adds nothing. Each
import checks every instrument on file again, since a new holdings sync can settle one too.

A trade's transaction has `source = groww`. Its amount is the row's value as stated and its
price is that value over the quantity, rounded half to even to the price column's 8 places
when the division does not end there. Lots cost from the amount, so the rounding reaches no
figure. The export states no charges, so fees are 0. A share bought or sold on an exchange
paid securities transaction tax, so a share's trades carry the flag; a gold or silver ETF's do
not need it.
"""

import hashlib
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from alphapulse.clock import IST
from alphapulse.groww.trade_file import FileTrade, TradeFile, TradeFileError, parse_trade_file
from alphapulse.holdings.broker import BrokerBook, Check, Reconciliation, broker_book, check
from alphapulse.ledger.audit import audit
from alphapulse.ledger.errors import InvalidEntryError, NotFoundError
from alphapulse.ledger.rebuild import book_of, day_text, describe, rebuild_with_dependents
from alphapulse.ledger.transactions import (
    PRICE_LIMIT,
    PRICE_PLACES,
    resolve_instrument,
    state_of,
)
from alphapulse.lots.engine import Disposal, IssueKind, LotBook
from alphapulse.lots.store import InstrumentHolding
from alphapulse.models import Account, CorporateAction, Instrument, RawArtifact, Transaction
from alphapulse.models.enums import AssetClass, Source
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore

log = logging.getLogger(__name__)

# Every kept export has this name, so the files to join are found by it and the same bytes
# are kept once whatever the upload was called.
ARTIFACT_NAME = "stocks trade export"
NO_SYNC = (
    "Groww's holdings have not been read yet, so no trade can be checked against them. Run "
    "the Groww sync on Connections, then import the file again."
)


class TradeImportRefusedError(ValueError):
    """Nothing can be imported now, whatever the file holds."""


class Verdict(StrEnum):
    IMPORTED = "imported"
    ALREADY_IMPORTED = "already_imported"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class Outcome:
    isin: str
    symbol: str
    name: str
    verdict: Verdict
    # Executed trades of the instrument across the files read.
    trades: int
    # Transactions this import wrote, or would write when only checking.
    added: int
    # What the lots hold on the sync's date. None for a skipped instrument.
    held: Decimal | None
    # Why it was skipped, or why an imported one no longer matches Groww.
    reason: str | None


@dataclass(frozen=True)
class TradeImport:
    checked_only: bool
    # The kept file. None when only checking.
    raw_artifact_id: int | None
    period_start: date
    period_end: date
    rows: int
    executed: int
    not_executed: dict[str, int]
    # Exports kept by earlier imports and read again, and those whose file could not be.
    earlier_files: int
    earlier_unreadable: int
    # The Groww sync the quantities were checked against.
    holdings_as_of: date
    synced_at: datetime
    outcomes: tuple[Outcome, ...]

    def count(self, verdict: Verdict) -> int:
        return sum(1 for outcome in self.outcomes if outcome.verdict is verdict)

    @property
    def added(self) -> int:
        return sum(outcome.added for outcome in self.outcomes)


@dataclass(frozen=True)
class _Candidate:
    trade: FileTrade
    # The kept file the trade was first read from. None when only checking a new file.
    raw_artifact_id: int | None


@dataclass
class _OnFile:
    """One instrument across the files read."""

    symbol: str
    name: str
    candidates: dict[str, _Candidate]
    # Why nothing of it can be trusted: an unreadable row, or two rows that clash.
    faults: list[str]


def unit_price(value: Decimal, quantity: Decimal) -> Decimal:
    with localcontext() as context:
        context.prec = 60
        return (value / quantity).quantize(Decimal(1).scaleb(-PRICE_PLACES), ROUND_HALF_EVEN)


def _plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _same(a: FileTrade, b: FileTrade) -> bool:
    return (a.isin, a.side, a.quantity, a.value, a.executed_at) == (
        b.isin,
        b.side,
        b.quantity,
        b.value,
        b.executed_at,
    )


def _where(trade: FileTrade) -> str:
    return f"{trade.exchange} id {trade.exchange_ref} on {day_text(trade.trade_date)}"


def _gather(files: list[tuple[int | None, TradeFile]], now: datetime) -> dict[str, _OnFile]:
    """Every instrument the files name, with its trades joined on their key. The last file is
    the one being imported, so its symbol and name are the ones shown.
    """
    found: dict[str, _OnFile] = {}
    owner: dict[str, FileTrade] = {}

    def of(isin: str, symbol: str, name: str) -> _OnFile:
        entry = found.setdefault(isin, _OnFile(symbol, name, {}, []))
        entry.symbol, entry.name = symbol, name
        return entry

    for raw_artifact_id, file in files:
        for problem in file.problems:
            entry = of(problem.isin, problem.symbol, problem.name)
            entry.faults.append(f"Row {problem.row} cannot be read: {problem.reason}.")
        seen: set[str] = set()
        for trade in file.trades:
            entry = of(trade.isin, trade.symbol, trade.name)
            earlier = owner.get(trade.key)
            if trade.executed_at > now:
                entry.faults.append(f"Row {trade.row} executes in the future.")
            elif unit_price(trade.value, trade.quantity) >= PRICE_LIMIT:
                entry.faults.append(f"Row {trade.row} has a price larger than the ledger holds.")
            elif earlier is None:
                owner[trade.key] = trade
                entry.candidates[trade.key] = _Candidate(trade, raw_artifact_id)
            elif trade.key in seen:
                fault = (
                    f"Rows {earlier.row} and {trade.row} both carry {_where(trade)}, so they "
                    "cannot be told apart from one trade stated twice."
                )
                entry.faults.append(fault)
                if earlier.isin != trade.isin:
                    found[earlier.isin].faults.append(fault)
            elif not _same(earlier, trade):
                fault = f"Two files state {_where(trade)} differently."
                entry.faults.append(fault)
                if earlier.isin != trade.isin:
                    found[earlier.isin].faults.append(fault)
            seen.add(trade.key)
    return found


def _kept(
    session: Session, store: RawStore, sha256: str
) -> tuple[list[tuple[int | None, TradeFile]], int]:
    """The exports earlier imports kept, oldest first, and how many could not be read again."""
    rows = session.execute(
        select(RawArtifact.id, RawArtifact.sha256)
        .where(
            RawArtifact.source == Source.GROWW,
            RawArtifact.name == ARTIFACT_NAME,
            RawArtifact.sha256 != sha256,
        )
        .order_by(RawArtifact.id)
    )
    files: list[tuple[int | None, TradeFile]] = []
    unreadable = 0
    for raw_artifact_id, kept_sha256 in rows:
        try:
            files.append((raw_artifact_id, parse_trade_file(store.read(kept_sha256))))
        except (OSError, TradeFileError):
            unreadable += 1
    return files, unreadable


def _stored_clash(
    stored: dict[str, Transaction], on_file: _OnFile, holding: InstrumentHolding
) -> str | None:
    for key, row in stored.items():
        trade = on_file.candidates[key].trade
        if (row.account_id, row.instrument_id) != (holding.account_id, holding.instrument_id):
            return f"{_where(trade)} is already imported for another holding."
        if (row.type, row.quantity, row.amount, row.executed_at) != (
            trade.side,
            trade.quantity,
            trade.value,
            trade.executed_at,
        ):
            return f"{_where(trade)} differs from the trade an earlier import stored."
    return None


def _subject(by_hand: int) -> str:
    if not by_hand:
        return "the trades on file"
    entered = "1 transaction" if by_hand == 1 else f"{by_hand} transactions"
    return f"the trades on file and the {entered} entered by hand"


def _shortfall(
    broker: BrokerBook, instrument_id: int, found: Check, book: LotBook, by_hand: int
) -> str:
    """Why the ledger with every trade on file added does not account for the holding."""
    subject = _subject(by_hand)
    oversold = sorted(
        (
            issue.event
            for issue in book.issues
            if issue.kind is IssueKind.OVERSELL and isinstance(issue.event, Disposal)
        ),
        key=lambda event: (event.on, event.id),
    )
    if oversold:
        first = oversold[0]
        covered = sum(
            (match.quantity for match in book.matches if match.sale == first.id), Decimal(0)
        )
        return (
            f"The sell of {_plain(first.quantity)} on {day_text(first.on)} is "
            f"{_plain(first.quantity - covered)} more than {subject} had bought by then, so "
            "earlier buys are missing: export the earlier years too."
        )
    if book.issues:
        return " ".join(describe(issue, book) for issue in book.issues)
    ends = f"{subject[0].upper()}{subject[1:]} end at {_plain(found.held or Decimal(0))}"
    if instrument_id not in broker.snapshots:
        return f"{ends} but Groww no longer lists it, so a sell is missing: export up to today."
    if (found.held or Decimal(0)) < found.reported:
        return (
            f"{ends} but Groww holds {_plain(found.reported)}: export the earlier years too. "
            "Shares from an IPO allotment, a bonus, a split, a demerger or a transfer are in no "
            "export, so they are entered by hand."
        )
    return (
        f"{ends} but Groww holds {_plain(found.reported)}, so a sell is missing: export up to "
        "today."
    )


def _settle(
    session: Session,
    broker: BrokerBook,
    isin: str,
    on_file: _OnFile,
    now: datetime,
) -> Outcome:
    """Import the instrument's trades or leave it untouched. Everything it writes sits in one
    savepoint, rolled back unless the whole holding then reconciles.
    """
    trades = len(on_file.candidates)

    def outcome(
        verdict: Verdict, *, added: int = 0, held: Decimal | None = None, reason: str | None = None
    ) -> Outcome:
        return Outcome(isin, on_file.symbol, on_file.name, verdict, trades, added, held, reason)

    if on_file.faults:
        more = len(on_file.faults) - 1
        also = f" {more} more of its rows have a problem too." if more else ""
        return outcome(Verdict.SKIPPED, reason=f"{on_file.faults[0]}{also}")
    if not trades:
        return outcome(Verdict.SKIPPED, reason="None of its rows is an executed trade.")

    savepoint = session.begin_nested()
    try:
        instrument = resolve_instrument(session, isin)
    except (NotFoundError, InvalidEntryError) as error:
        savepoint.rollback()
        return outcome(Verdict.SKIPPED, reason=str(error))
    holding = InstrumentHolding(broker.account.id, instrument.id)
    stored = {
        row.source_ref: row
        for row in session.scalars(
            select(Transaction).where(
                Transaction.source == Source.GROWW,
                Transaction.source_ref.in_(list(on_file.candidates)),
            )
        )
    }
    clash = _stored_clash(stored, on_file, holding)
    if clash is not None:
        savepoint.rollback()
        return outcome(Verdict.SKIPPED, reason=clash)

    new = sorted(
        (item for key, item in on_file.candidates.items() if key not in stored),
        key=lambda item: (item.trade.executed_at, item.trade.row),
    )
    if not new:
        found = check(broker, instrument.id, book_of(session, holding))
        savepoint.rollback()
        drifted = None
        if found.status is not Reconciliation.RECONCILED:
            drifted = (
                f"Its lots hold {_plain(found.held or Decimal(0))} but Groww holds "
                f"{_plain(found.reported)}: export up to today and import again."
            )
        return outcome(Verdict.ALREADY_IMPORTED, held=found.held, reason=drifted)

    late = [item.trade for item in new if item.trade.executed_at >= broker.synced_at]
    if late:
        savepoint.rollback()
        return outcome(
            Verdict.SKIPPED,
            reason=f"Its trade on {day_text(late[0].trade_date)} is after Groww's holdings were "
            f"last read, on {day_text(broker.as_of)} at "
            f"{broker.synced_at.astimezone(IST):%H:%M} IST: run the Groww sync, then import "
            "again.",
        )

    by_hand = session.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(
            Transaction.account_id == holding.account_id,
            Transaction.instrument_id == holding.instrument_id,
            Transaction.source != Source.GROWW,
        )
    )
    stt_paid = instrument.asset_class is AssetClass.EQUITY
    rows = [
        Transaction(
            account_id=holding.account_id,
            instrument_id=holding.instrument_id,
            type=item.trade.side,
            trade_date=item.trade.trade_date,
            executed_at=item.trade.executed_at,
            quantity=item.trade.quantity,
            price=unit_price(item.trade.value, item.trade.quantity),
            amount=item.trade.value,
            fees=Decimal(0),
            source=Source.GROWW,
            source_ref=item.trade.key,
            raw_artifact_id=item.raw_artifact_id,
            stt_paid=stt_paid,
        )
        for item in new
    ]
    session.add_all(rows)
    session.flush()
    book = rebuild_with_dependents(session, holding)
    found = check(broker, instrument.id, book)
    if found.status is not Reconciliation.RECONCILED:
        reason = _shortfall(broker, instrument.id, found, book, by_hand or 0)
        savepoint.rollback()
        return outcome(Verdict.SKIPPED, reason=reason)
    for row in rows:
        audit(
            session,
            action="transaction_import",
            entity_type="transaction",
            entity_id=row.id,
            before=None,
            after=state_of(session, row)
            | {
                "source": row.source.value,
                "executed_at": row.executed_at.isoformat() if row.executed_at else None,
                "raw_artifact_id": row.raw_artifact_id,
            },
            now=now,
        )
    savepoint.commit()
    return outcome(Verdict.IMPORTED, added=len(rows), held=found.held)


def _demerged_last(session: Session, on_file: dict[str, _OnFile]) -> list[str]:
    """The ISINs on file in the order to settle them: a company that left another in a
    demerger after that one, then by symbol.
    """
    parent, child = aliased(Instrument), aliased(Instrument)
    pairs = session.execute(
        select(parent.isin, child.isin)
        .select_from(CorporateAction)
        .join(parent, parent.id == CorporateAction.instrument_id)
        .join(child, child.id == CorporateAction.child_instrument_id)
    ).all()
    depth: defaultdict[str, int] = defaultdict(int)
    # A chain of demergers is at most as long as there are demergers.
    for _ in pairs:
        for above, below in pairs:
            depth[below] = max(depth[below], depth[above] + 1)
    return sorted(on_file, key=lambda isin: (depth[isin], on_file[isin].symbol, isin))


def import_trades(
    session: Session,
    store: RawStore,
    *,
    content: bytes,
    now: datetime,
    check_only: bool = False,
) -> TradeImport:
    """Import the file in the caller's transaction, or with `check_only` say what an import
    would do and write nothing, the raw file included. Raises `TradeFileError` when the file as
    a whole cannot be read and `TradeImportRefusedError` when Groww has never been synced,
    both before anything is stored.
    """
    parsed = parse_trade_file(content)
    broker = broker_book(session)
    if broker is None:
        raise TradeImportRefusedError(NO_SYNC)
    # One import at a time, so a second one waits and then finds the first one's trades stored.
    session.execute(select(Account.id).where(Account.id == broker.account.id).with_for_update())
    sha256 = hashlib.sha256(content).hexdigest()
    earlier, unreadable = _kept(session, store, sha256)

    whole = session.begin_nested()
    raw_artifact_id = None
    if not check_only:
        raw_artifact_id = store.put(
            session,
            source=Source.GROWW,
            name=ARTIFACT_NAME,
            content=content,
            content_type=XLSX_MEDIA_TYPE,
            fetched_at=now,
        ).id
    on_file = _gather([*earlier, (raw_artifact_id, parsed)], now)
    settled = [
        _settle(session, broker, isin, on_file[isin], now)
        for isin in _demerged_last(session, on_file)
    ]
    outcomes = tuple(sorted(settled, key=lambda outcome: (outcome.symbol, outcome.isin)))
    if check_only:
        whole.rollback()
    else:
        whole.commit()
    result = TradeImport(
        checked_only=check_only,
        raw_artifact_id=raw_artifact_id,
        period_start=parsed.period_start,
        period_end=parsed.period_end,
        rows=parsed.rows,
        executed=len(parsed.trades),
        not_executed=dict(parsed.not_executed),
        earlier_files=len(earlier),
        earlier_unreadable=unreadable,
        holdings_as_of=broker.as_of,
        synced_at=broker.synced_at,
        outcomes=outcomes,
    )
    verdicts = Counter(outcome.verdict for outcome in outcomes)
    log.info(
        "Groww trade export read",
        extra={
            "checked_only": check_only,
            "rows": result.rows,
            "executed": result.executed,
            "earlier_files": result.earlier_files,
            "transactions_added": result.added,
            "imported": [o.symbol for o in outcomes if o.verdict is Verdict.IMPORTED],
            "already_imported": verdicts[Verdict.ALREADY_IMPORTED],
            "skipped": [o.symbol for o in outcomes if o.verdict is Verdict.SKIPPED],
        },
    )
    return result
