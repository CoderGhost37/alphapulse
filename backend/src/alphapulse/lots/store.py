"""Rebuild one holding's `lot` and `lot_match` rows from its ledger.

A rebuild replays every transaction of the holding and every confirmed corporate action
after it first held anything, then makes the rows agree with the result. Lots are upserted on
their origin, so a rerun keeps their ids, and `fair_value_2018_01_31`, which the engine does
not own, keeps its value. A lot from a transaction takes the transaction's `stt_paid`, a
split's successor and both lots a demerger makes take their parent's, and a bonus lot has
none, since no tax was paid on an allotment. Lots whose origin is gone are deleted and every
match is rewritten. It runs in the caller's transaction, so commit once afterwards.

Demergers. The shares a holding was allotted in a demerger are not stored: they are read from
a replay of the holding that demerged, in the same account, each time (`_allotments`). So a
book is always a function of the ledger alone, however long the chain of demergers, and a
holding can have a ledger with no transaction of its own (`holdings`). Only the stored rows
need an order: an allotted lot's row points at its parent lot's row in the other holding, so
that holding is rebuilt first. `with_dependents` gives the order, and every change to a
holding rebuilds the holdings allotted shares from it too.

The schema has no allotment date, so a bonus lot is dated on the ex-date and allotted shares
are available from it. It has no reversal rows either, so nothing here produces a `Reversal`
event.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from alphapulse.lots.engine import (
    NOT_BLOCKING,
    Acquisition,
    ActionId,
    Allotment,
    Allotted,
    Bonus,
    Demerger,
    Disposal,
    Event,
    FromAction,
    FromTransaction,
    Kept,
    LotBook,
    Origin,
    Reversal,
    Split,
    TransactionId,
    replay,
)
from alphapulse.models import Account, CorporateAction, Lot, LotMatch, Transaction
from alphapulse.models.enums import CorporateActionType, TransactionType


@dataclass(frozen=True)
class InstrumentHolding:
    account_id: int
    instrument_id: int


@dataclass(frozen=True)
class SchemeHolding:
    account_id: int
    scheme_id: int


type Holding = InstrumentHolding | SchemeHolding
type _RowKey = tuple[int | None, int | None, int | None]


def _demergers(session: Session) -> list[CorporateAction]:
    return list(
        session.scalars(
            select(CorporateAction)
            .where(
                CorporateAction.child_instrument_id.is_not(None),
                CorporateAction.confirmed_at.is_not(None),
            )
            .order_by(CorporateAction.id)
        )
    )


def holdings(session: Session) -> list[Holding]:
    """Every holding with a ledger, in a stable order: one with a transaction, or one
    allotted shares in a demerger of a holding that has a ledger.
    """
    rows = session.execute(
        select(Transaction.account_id, Transaction.instrument_id, Transaction.scheme_id).distinct()
    )
    found: set[Holding] = set()
    for account_id, instrument_id, scheme_id in rows:
        if instrument_id is not None:
            found.add(InstrumentHolding(account_id, instrument_id))
        elif scheme_id is not None:
            found.add(SchemeHolding(account_id, scheme_id))
    demergers = _demergers(session)
    grew = bool(demergers)
    while grew:
        grew = False
        for row in demergers:
            if row.child_instrument_id is None:
                continue
            for parent in [h for h in found if _instrument_of(h) == row.instrument_id]:
                child = InstrumentHolding(parent.account_id, row.child_instrument_id)
                if child in found:
                    continue
                if any(e.action == row.id for e in read_book(session, parent).entitlements):
                    found.add(child)
                    grew = True
    return sorted(found, key=_holding_order)


def _instrument_of(holding: Holding) -> int | None:
    return holding.instrument_id if isinstance(holding, InstrumentHolding) else None


def _holding_order(holding: Holding) -> tuple[int, int, int]:
    match holding:
        case InstrumentHolding(account_id, instrument_id):
            return (account_id, 0, instrument_id)
        case SchemeHolding(account_id, scheme_id):
            return (account_id, 1, scheme_id)


def with_dependents(session: Session, roots: Iterable[Holding]) -> list[Holding]:
    """The holdings and every holding a demerger allots shares to from one of them, however
    far down the chain, each after every holding its allotted shares come from. Rebuild them
    in this order.
    """
    children: dict[int, list[int]] = {}
    for row in _demergers(session):
        if row.child_instrument_id is not None:
            children.setdefault(row.instrument_id, []).append(row.child_instrument_id)
    seen: set[Holding] = set()
    finished: list[Holding] = []

    def visit(holding: Holding) -> None:
        if holding in seen:
            return
        seen.add(holding)
        if isinstance(holding, InstrumentHolding):
            for child in children.get(holding.instrument_id, ()):
                visit(InstrumentHolding(holding.account_id, child))
        finished.append(holding)

    for root in roots:
        visit(root)
    return finished[::-1]


def first_held(session: Session, holding: Holding) -> date | None:
    """The first date the holding had a ledger: its first trade, or the ex-date of the first
    demerger that allotted it shares.
    """
    instrument_id, scheme_id = _target(holding)
    first_trade: date | None = session.scalar(
        select(Transaction.trade_date)
        .where(
            Transaction.account_id == holding.account_id,
            Transaction.instrument_id.is_not_distinct_from(instrument_id),
            Transaction.scheme_id.is_not_distinct_from(scheme_id),
        )
        .order_by(Transaction.trade_date)
        .limit(1)
    )
    starts = [] if first_trade is None else [first_trade]
    if isinstance(holding, InstrumentHolding):
        starts += [allotment.ex_date for allotment in _allotments(session, holding)]
    return min(starts, default=None)


def held_at_start_of(session: Session, holding: InstrumentHolding, day: date) -> bool:
    """Whether the holding held a share at the start of `day`, where a split or bonus with
    that ex-date finds it: after every trade and every demerger allotment before the day. A
    sale on the day itself comes after. Shares a demerger allots on the day do not count, as
    the ledger refuses a company's own action on that day. A ledger that does not add up by
    then, its own or one that allotted it shares, cannot say what was held, so it counts as held.
    """
    book = replay(_events(session, holding, before=day))
    if any(issue.kind not in NOT_BLOCKING for issue in book.issues):
        return True
    return any(lot.remaining_quantity > 0 for lot in book.lots)


def _before_actions_on(event: Event, day: date) -> bool:
    match event:
        case Acquisition() | Disposal() | Reversal():
            return event.on < day
        case Split() | Bonus() | Demerger() | Allotment():
            return event.ex_date < day


def clear_lots(session: Session, holdings: Iterable[Holding]) -> None:
    """Delete the holdings' lots and matches, and with them every lot of another holding that
    descends from one, before a row they point at is deleted. A rebuild makes them again.
    """
    seeds: list[int] = []
    for holding in holdings:
        instrument_id, scheme_id = _target(holding)
        seeds += session.scalars(
            select(Lot.id).where(
                Lot.account_id == holding.account_id,
                Lot.instrument_id.is_not_distinct_from(instrument_id),
                Lot.scheme_id.is_not_distinct_from(scheme_id),
            )
        )
    _delete_with_descendants(session, seeds)


def _delete_with_descendants(session: Session, lot_ids: list[int]) -> None:
    if not lot_ids:
        return
    gone = select(Lot.id).where(Lot.id.in_(lot_ids)).cte("gone", recursive=True)
    gone = gone.union(select(Lot.id).where(Lot.parent_lot_id == gone.c.id))
    ids = select(gone.c.id)
    session.execute(delete(LotMatch).where(LotMatch.lot_id.in_(ids)))
    session.execute(delete(Lot).where(Lot.id.in_(ids)))


def read_book(
    session: Session,
    holding: Holding,
    *,
    lock_months: int | None = None,
    extra: Iterable[Event] = (),
) -> LotBook:
    """The holding's lots, matches and issues from its ledger as stored, without writing.
    `extra` adds events that are not stored, such as a sale being previewed.
    """
    return replay([*_events(session, holding), *extra], lock_months=lock_months)


def rebuild_lots(session: Session, holding: Holding, *, lock_months: int | None = None) -> LotBook:
    """Make this one holding's rows agree with its ledger. A holding allotted shares in a
    demerger needs the holding that demerged rebuilt first, and the holdings allotted shares
    from this one need rebuilding after it: `with_dependents` lists them in order.
    """
    session.execute(select(Account.id).where(Account.id == holding.account_id).with_for_update())
    book = read_book(session, holding, lock_months=lock_months)
    stt_paid = _stt_paid(session, holding)
    sources = _source_lots(session, holding, book)
    action_ids = {lot.origin.action for lot in book.lots if isinstance(lot.origin, FromAction)}
    action_types = {
        id_: type_
        for id_, type_ in session.execute(
            select(CorporateAction.id, CorporateAction.type).where(
                CorporateAction.id.in_(action_ids)
            )
        )
    }

    instrument_id, scheme_id = _target(holding)
    owned = select(Lot).where(
        Lot.account_id == holding.account_id,
        Lot.instrument_id.is_not_distinct_from(instrument_id),
        Lot.scheme_id.is_not_distinct_from(scheme_id),
    )
    existing = {_row_key(row): row for row in session.scalars(owned)}
    session.execute(
        delete(LotMatch).where(LotMatch.lot_id.in_([row.id for row in existing.values()]))
    )

    lot_ids: dict[Origin, int] = {}
    paid: dict[Origin, bool] = {}
    for lot in book.lots:
        match lot.origin:
            case FromTransaction(transaction):
                key: _RowKey = (transaction, None, None)
                paid[lot.origin] = stt_paid[transaction]
            case FromAction(action, parent):
                key = (None, action, lot_ids[parent])
                is_split = action_types[action] is CorporateActionType.SPLIT
                paid[lot.origin] = paid[parent] and is_split
            case Kept(action, parent):
                key = (None, action, lot_ids[parent])
                paid[lot.origin] = paid[parent]
            case Allotted(action, parent):
                source = sources[action].get(parent)
                if source is None:
                    raise LookupError(
                        f"corporate action {action} allots shares on a lot with no stored row: "
                        "rebuild the holding that demerged first"
                    )
                key = (None, action, source.id)
                paid[lot.origin] = source.stt_paid
        row = existing.pop(key, None) or Lot(
            account_id=holding.account_id,
            instrument_id=instrument_id,
            scheme_id=scheme_id,
            transaction_id=key[0],
            corporate_action_id=key[1],
            parent_lot_id=key[2],
        )
        row.acquired_on = lot.acquired_on
        row.available_from = None if lot.available_from == lot.acquired_on else lot.available_from
        row.original_quantity = lot.original_quantity
        row.remaining_quantity = lot.remaining_quantity
        row.unit_cost = lot.unit_cost
        row.fees = lot.fees
        row.locked_until = lot.locked_until
        row.stt_paid = paid[lot.origin]
        session.add(row)
        session.flush()
        lot_ids[lot.origin] = row.id

    # A lot that is gone can have lots allotted on it in another holding, rebuilt after this one.
    _delete_with_descendants(session, [row.id for row in existing.values()])
    session.add_all(
        LotMatch(sell_transaction_id=match.sale, lot_id=lot_ids[match.lot], quantity=match.quantity)
        for match in book.matches
    )
    session.flush()
    return book


def _stt_paid(session: Session, holding: Holding) -> dict[int, bool]:
    instrument_id, scheme_id = _target(holding)
    rows = session.execute(
        select(Transaction.id, Transaction.stt_paid).where(
            Transaction.account_id == holding.account_id,
            Transaction.instrument_id.is_not_distinct_from(instrument_id),
            Transaction.scheme_id.is_not_distinct_from(scheme_id),
        )
    )
    return {id_: paid for id_, paid in rows}


def _target(holding: Holding) -> tuple[int | None, int | None]:
    match holding:
        case InstrumentHolding():
            return holding.instrument_id, None
        case SchemeHolding():
            return None, holding.scheme_id


def _row_key(row: Lot) -> _RowKey:
    return (row.transaction_id, row.corporate_action_id, row.parent_lot_id)


def _events(session: Session, holding: Holding, before: date | None = None) -> list[Event]:
    """The holding's ledger events, or with `before` only those that come before a split or
    bonus with that ex-date, read from the ledgers that allotted it shares cut off the same way.
    """
    instrument_id, scheme_id = _target(holding)
    rows = session.scalars(
        select(Transaction).where(
            Transaction.account_id == holding.account_id,
            Transaction.instrument_id.is_not_distinct_from(instrument_id),
            Transaction.scheme_id.is_not_distinct_from(scheme_id),
        )
    ).all()
    events: list[Event] = [_transaction_event(row) for row in rows]
    if not isinstance(holding, InstrumentHolding):
        return events
    allotments = _allotments(session, holding, before)
    events.extend(allotments)
    starts = [row.trade_date for row in rows] + [allotment.ex_date for allotment in allotments]
    if starts:
        actions = session.scalars(
            select(CorporateAction).where(
                CorporateAction.instrument_id == holding.instrument_id,
                CorporateAction.confirmed_at.is_not(None),
                CorporateAction.ex_date > min(starts),
            )
        )
        events.extend(_action_event(action) for action in actions)
    if before is None:
        return events
    return [event for event in events if _before_actions_on(event, before)]


def _allotments(
    session: Session, holding: InstrumentHolding, before: date | None = None
) -> list[Allotment]:
    """What each demerger into the holding's instrument allotted it, from a replay of the
    holding that demerged, cut off `before` as `_events` is. A demerger that found nothing
    held there allots nothing.
    """
    rows = session.scalars(
        select(CorporateAction)
        .where(
            CorporateAction.child_instrument_id == holding.instrument_id,
            CorporateAction.confirmed_at.is_not(None),
        )
        .order_by(CorporateAction.id)
    )
    found = []
    for row in rows:
        book = replay(
            _events(session, InstrumentHolding(holding.account_id, row.instrument_id), before)
        )
        entitlements = tuple(item for item in book.entitlements if item.action == row.id)
        if not entitlements:
            continue
        blocking = [issue for issue in book.issues if issue.kind not in NOT_BLOCKING]
        unsettled = None
        if blocking:
            unsettled = (
                f"the holding it was demerged from has {len(blocking)} "
                f"{'issue' if len(blocking) == 1 else 'issues'} of its own, the first: "
                f"{blocking[0].message}"
            )
        found.append(Allotment(ActionId(row.id), row.ex_date, entitlements, unsettled))
    return found


def _source_lots(
    session: Session, holding: Holding, book: LotBook
) -> dict[ActionId, dict[Origin, Lot]]:
    """For each demerger that allotted the book a lot, the stored lots of the holding that
    demerged, by origin.
    """
    actions = {lot.origin.action for lot in book.lots if isinstance(lot.origin, Allotted)}
    if not actions:
        return {}
    rows = session.execute(
        select(CorporateAction.id, CorporateAction.instrument_id).where(
            CorporateAction.id.in_(actions)
        )
    )
    found = {}
    for action_id, instrument_id in rows:
        source = InstrumentHolding(holding.account_id, instrument_id)
        found[ActionId(action_id)] = stored_lots(session, source, read_book(session, source))
    return found


def _transaction_event(row: Transaction) -> Acquisition | Disposal:
    id = TransactionId(row.id)
    match row.type:
        case (
            TransactionType.BUY | TransactionType.SWITCH_IN | TransactionType.DIVIDEND_REINVESTMENT
        ):
            return Acquisition(
                id, row.trade_date, row.quantity, row.amount, row.fees, row.executed_at
            )
        case TransactionType.SELL | TransactionType.SWITCH_OUT:
            return Disposal(id, row.trade_date, row.quantity, row.amount, row.fees, row.executed_at)


def _action_event(row: CorporateAction) -> Split | Bonus | Demerger:
    id = ActionId(row.id)
    match row.type:
        case CorporateActionType.SPLIT:
            return Split(id, row.ex_date, row.ratio_from, row.ratio_to)
        case CorporateActionType.BONUS:
            return Bonus(id, row.ex_date, row.ex_date, row.ratio_from, row.ratio_to)
        case CorporateActionType.DEMERGER:
            if row.cost_share_percent is None:
                raise ValueError(f"demerger {row.id} has no cost share")
            return Demerger(id, row.ex_date, row.ratio_from, row.ratio_to, row.cost_share_percent)


def stored_lots(session: Session, holding: Holding, book: LotBook) -> dict[Origin, Lot]:
    """The stored row of each of the book's lots, by origin, as the last rebuild left them."""
    instrument_id, scheme_id = _target(holding)
    rows = {
        _row_key(row): row
        for row in session.scalars(
            select(Lot).where(
                Lot.account_id == holding.account_id,
                Lot.instrument_id.is_not_distinct_from(instrument_id),
                Lot.scheme_id.is_not_distinct_from(scheme_id),
            )
        )
    }
    sources = _source_lots(session, holding, book)
    found: dict[Origin, Lot] = {}
    for lot in book.lots:
        match lot.origin:
            case FromTransaction(transaction):
                key: _RowKey = (transaction, None, None)
            case FromAction(action, parent) | Kept(action, parent):
                parent_row = found.get(parent)
                key = (None, action, None if parent_row is None else parent_row.id)
            case Allotted(action, parent):
                parent_row = sources[action].get(parent)
                key = (None, action, None if parent_row is None else parent_row.id)
        if (row := rows.get(key)) is not None:
            found[lot.origin] = row
    return found
