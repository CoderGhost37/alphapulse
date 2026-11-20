"""Rebuild one holding's `lot` and `lot_match` rows from its ledger.

A rebuild replays every transaction of the holding and every confirmed corporate action
after its first trade, then makes the rows agree with the result. Lots are upserted on their
origin, so a rerun keeps their ids, and `fair_value_2018_01_31`, which the engine does not
own, keeps its value. A lot from a transaction takes the transaction's `stt_paid`, a split's
successor takes its parent's and a bonus lot has none, since no tax was paid on an allotment.
Lots whose origin is gone are deleted and every match is rewritten. It runs in the caller's
transaction, so commit once afterwards.

The schema has no allotment date, so a bonus lot is dated on the ex-date. It has no
reversal rows either, so nothing here produces a `Reversal` event.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from alphapulse.lots.engine import (
    Acquisition,
    ActionId,
    Bonus,
    Disposal,
    Event,
    FromAction,
    FromTransaction,
    LotBook,
    Origin,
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
    session.execute(select(Account.id).where(Account.id == holding.account_id).with_for_update())
    book = read_book(session, holding, lock_months=lock_months)
    stt_paid = _stt_paid(session, holding)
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
        row = existing.pop(key, None) or Lot(
            account_id=holding.account_id,
            instrument_id=instrument_id,
            scheme_id=scheme_id,
            transaction_id=key[0],
            corporate_action_id=key[1],
            parent_lot_id=key[2],
        )
        row.acquired_on = lot.acquired_on
        row.original_quantity = lot.original_quantity
        row.remaining_quantity = lot.remaining_quantity
        row.unit_cost = lot.unit_cost
        row.fees = lot.fees
        row.locked_until = lot.locked_until
        row.stt_paid = paid[lot.origin]
        session.add(row)
        session.flush()
        lot_ids[lot.origin] = row.id

    if existing:
        session.execute(delete(Lot).where(Lot.id.in_([row.id for row in existing.values()])))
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


def _events(session: Session, holding: Holding) -> list[Event]:
    instrument_id, scheme_id = _target(holding)
    rows = session.scalars(
        select(Transaction).where(
            Transaction.account_id == holding.account_id,
            Transaction.instrument_id.is_not_distinct_from(instrument_id),
            Transaction.scheme_id.is_not_distinct_from(scheme_id),
        )
    ).all()
    events: list[Event] = [_transaction_event(row) for row in rows]
    if instrument_id is not None and rows:
        first_trade = min(row.trade_date for row in rows)
        actions = session.scalars(
            select(CorporateAction).where(
                CorporateAction.instrument_id == instrument_id,
                CorporateAction.confirmed_at.is_not(None),
                CorporateAction.ex_date > first_trade,
            )
        )
        events.extend(_action_event(action) for action in actions)
    return events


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


def _action_event(row: CorporateAction) -> Split | Bonus:
    id = ActionId(row.id)
    match row.type:
        case CorporateActionType.SPLIT:
            return Split(id, row.ex_date, row.ratio_from, row.ratio_to)
        case CorporateActionType.BONUS:
            return Bonus(id, row.ex_date, row.ex_date, row.ratio_from, row.ratio_to)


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
    found: dict[Origin, Lot] = {}
    for lot in book.lots:
        match lot.origin:
            case FromTransaction(transaction):
                key: _RowKey = (transaction, None, None)
            case FromAction(action, parent):
                parent_row = found.get(parent)
                key = (None, action, None if parent_row is None else parent_row.id)
        if (row := rows.get(key)) is not None:
            found[lot.origin] = row
    return found
