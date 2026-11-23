"""Transactions Kushagra enters by hand, with `source = manual`.

Amount. A transaction's amount is its quantity times its price, rounded half to even to 4
places, the schema's money scale. For shares the product is exact. For fund units it can differ
from the rupees invested by a few paise, since a fund rounds units to 3 or 4 places.

Fees. Fees are kept apart from the amount: brokerage, exchange and SEBI charges, stamp duty and
the GST on them, as on the contract note or statement. On a buy they add to the cost of the
lot, and on a sell they come off the proceeds. Securities transaction tax is not a fee here:
the Act allows no deduction for it, so it is left out and only `stt_paid` records it.

Scales. Quantities take at most 6 places, prices 8 and fees 4, the schema's scales, and more
places are refused rather than rounded. A share or ETF in a demat is a whole number of units.
The one exception is the part of a share a bonus or demerger allots: the company pays cash for
it, which is entered as a sell of that fraction, and only a sell that leaves the holding at a
whole number is taken.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.instruments import listings
from alphapulse.ledger.accounts import get_account
from alphapulse.ledger.audit import audit
from alphapulse.ledger.errors import InvalidEntryError, LedgerRefusedError, NotFoundError
from alphapulse.ledger.rebuild import book_of, day_text, guarded, holding_of
from alphapulse.lots.store import InstrumentHolding, SchemeHolding, clear_lots
from alphapulse.models import Account, CashFlow, Instrument, Scheme, Transaction
from alphapulse.models.enums import AccountKind, AssetClass, Source, TransactionType

NOTE_LENGTH = 500
QUANTITY_PLACES, PRICE_PLACES, MONEY_PLACES = 6, 8, 4
# The digits before the point that each column holds: Numeric(20, 6), (20, 8) and (18, 4).
QUANTITY_LIMIT, PRICE_LIMIT, MONEY_LIMIT = Decimal(10) ** 14, Decimal(10) ** 12, Decimal(10) ** 14
SHARE_TYPES = frozenset({TransactionType.BUY, TransactionType.SELL})
TYPE_NAMES = {
    TransactionType.BUY: "buy",
    TransactionType.SELL: "sell",
    TransactionType.SWITCH_IN: "switch in",
    TransactionType.SWITCH_OUT: "switch out",
    TransactionType.DIVIDEND_REINVESTMENT: "dividend reinvestment",
}


@dataclass(frozen=True)
class Entry:
    type: TransactionType
    trade_date: date
    quantity: Decimal
    price: Decimal
    fees: Decimal
    stt_paid: bool
    note: str | None


@dataclass(frozen=True)
class InstrumentRef:
    isin: str


@dataclass(frozen=True)
class SchemeRef:
    amfi_code: int


type TargetRef = InstrumentRef | SchemeRef


def amount_of(quantity: Decimal, price: Decimal) -> Decimal:
    with localcontext() as context:
        # Wide enough for any quantity times any price the columns hold, so nothing rounds
        # before the one rounding to money places.
        context.prec = 60
        return (quantity * price).quantize(Decimal(1).scaleb(-MONEY_PLACES), ROUND_HALF_EVEN)


def _places(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def checked_number(
    value: Decimal, name: str, places: int, limit: Decimal, *, positive: bool
) -> Decimal:
    if not value.is_finite():
        raise InvalidEntryError(f"The {name} {value} is not a number.")
    if positive and value <= 0:
        raise InvalidEntryError(f"The {name} must be above 0, not {value:f}.")
    if value < 0:
        raise InvalidEntryError(f"The {name} cannot be negative: {value:f}.")
    if _places(value) > places:
        raise InvalidEntryError(
            f"The {name} {value:f} has {_places(value)} decimal places. It takes at most {places}."
        )
    if value >= limit:
        raise InvalidEntryError(f"The {name} {value:f} is too large.")
    return value


def parse_note(text: str | None) -> str | None:
    note = (text or "").strip()
    if len(note) > NOTE_LENGTH:
        raise InvalidEntryError(f"The note is {len(note):,} characters. Keep it to {NOTE_LENGTH}.")
    return note or None


def _validate(entry: Entry, account: Account, target: Instrument | Scheme, today: date) -> Entry:
    is_share = isinstance(target, Instrument)
    if is_share and account.kind is not AccountKind.DEMAT:
        raise InvalidEntryError("A share or ETF is held in a demat account, not a folio.")
    if not is_share and account.kind is not AccountKind.FOLIO:
        raise InvalidEntryError("A mutual fund scheme is held in a folio, not a demat account.")
    if is_share and entry.type not in SHARE_TYPES:
        raise InvalidEntryError(
            f"A {TYPE_NAMES[entry.type]} is for fund units. A share or ETF is bought or sold."
        )
    if entry.trade_date > today:
        raise InvalidEntryError(
            f"The trade date {day_text(entry.trade_date)} is after today, {day_text(today)}."
        )
    quantity = checked_number(
        entry.quantity, "quantity", QUANTITY_PLACES, QUANTITY_LIMIT, positive=True
    )
    if is_share and entry.type is not TransactionType.SELL and not _whole(quantity):
        raise InvalidEntryError(
            f"A demat holds whole shares and ETF units, so the quantity {quantity:f} must be a "
            "whole number."
        )
    price = checked_number(entry.price, "price", PRICE_PLACES, PRICE_LIMIT, positive=True)
    fees = checked_number(entry.fees, "fees", MONEY_PLACES, MONEY_LIMIT, positive=False)
    amount = amount_of(quantity, price)
    if amount == 0:
        raise InvalidEntryError(
            f"{quantity:f} at {price:f} comes to less than half of ₹0.0001, which rounds to 0."
        )
    if amount >= MONEY_LIMIT:
        raise InvalidEntryError(f"{quantity:f} at {price:f} comes to more than the ledger holds.")
    return Entry(
        type=entry.type,
        trade_date=entry.trade_date,
        quantity=quantity,
        price=price,
        fees=fees,
        stt_paid=entry.stt_paid,
        note=parse_note(entry.note),
    )


def _whole(quantity: Decimal) -> bool:
    return quantity == quantity.to_integral_value()


def _keep_whole(session: Session, row: Transaction) -> None:
    """Refuse a sell of part of a share unless it leaves the holding at whole shares."""
    if row.instrument_id is None or _whole(row.quantity):
        return
    book = book_of(session, holding_of(row))
    held = sum((lot.remaining_quantity for lot in book.lots), Decimal(0))
    if not _whole(held):
        raise InvalidEntryError(
            f"A demat holds whole shares and ETF units. Part of a share is sold only as the "
            f"cash a company pays for the fraction a bonus or demerger allotted, and this sell "
            f"of {_plain(row.quantity)} would leave {_plain(held)}."
        )


def resolve_instrument(session: Session, isin: str) -> Instrument:
    """An instrument by ISIN, or a new equity instrument for a share Upstox lists. A fund unit
    is held only once tracked as a gold or silver ETF, which gives it an instrument.
    """
    found = listings.by_isin(session, isin)
    if found is not None:
        return found
    listing = listings.listed(session, isin)
    if listing is None:
        raise NotFoundError(
            f"No instrument has the ISIN {isin}, and Upstox's latest instruments file does not "
            "list it."
        )
    if not listings.is_share(listing):
        hint = (
            " Track it in Settings as a gold or silver ETF first."
            if listings.is_fund_unit(isin)
            else ""
        )
        raise InvalidEntryError(
            f"{listing.trading_symbol} is not a listed share, REIT or InvIT.{hint}"
        )
    return listings.from_listing(session, isin, listing, AssetClass.EQUITY)


def resolve_scheme(session: Session, amfi_code: int) -> Scheme:
    found = session.scalars(select(Scheme).where(Scheme.amfi_code == amfi_code)).one_or_none()
    if found is None:
        raise NotFoundError(f"No scheme has the AMFI code {amfi_code}.")
    return found


def _resolve(session: Session, target: TargetRef) -> Instrument | Scheme:
    match target:
        case InstrumentRef(isin):
            return resolve_instrument(session, isin)
        case SchemeRef(amfi_code):
            return resolve_scheme(session, amfi_code)


def target_of(session: Session, row: Transaction) -> Instrument | Scheme:
    match holding_of(row):
        case InstrumentHolding(_, instrument_id):
            return session.get_one(Instrument, instrument_id)
        case SchemeHolding(_, scheme_id):
            return session.get_one(Scheme, scheme_id)


def _plain(value: Decimal) -> str:
    """The same number always in the same words, as entered or as read back padded."""
    return f"{value.normalize():f}"


def state_of(session: Session, row: Transaction) -> dict[str, Any]:
    found = target_of(session, row)
    target: dict[str, Any] = (
        {"isin": found.isin} if isinstance(found, Instrument) else {"amfi_code": found.amfi_code}
    )
    return {
        "account_id": row.account_id,
        **target,
        "type": row.type.value,
        "trade_date": row.trade_date.isoformat(),
        "quantity": _plain(row.quantity),
        "price": _plain(row.price),
        "amount": _plain(row.amount),
        "fees": _plain(row.fees),
        "stt_paid": row.stt_paid,
        "note": row.note,
        "source_ref": row.source_ref,
    }


def _today(now: datetime) -> date:
    return now.astimezone(IST).date()


def _fill(row: Transaction, entry: Entry) -> None:
    row.type = entry.type
    row.trade_date = entry.trade_date
    row.quantity = entry.quantity
    row.price = entry.price
    row.amount = amount_of(entry.quantity, entry.price)
    row.fees = entry.fees
    row.stt_paid = entry.stt_paid
    row.note = entry.note


def add_transaction(
    session: Session, account_id: int, target: TargetRef, entry: Entry, *, now: datetime
) -> Transaction:
    account = get_account(session, account_id)
    found = _resolve(session, target)
    entry = _validate(entry, account, found, _today(now))
    row = Transaction(
        account_id=account.id,
        instrument_id=found.id if isinstance(found, Instrument) else None,
        scheme_id=found.id if isinstance(found, Scheme) else None,
        source=Source.MANUAL,
        source_ref=f"manual:{uuid.uuid4()}",
        executed_at=None,
    )
    _fill(row, entry)
    guarded(session, [holding_of(row)], lambda: session.add(row), adding=row)
    _keep_whole(session, row)
    audit(
        session,
        action="transaction_add",
        entity_type="transaction",
        entity_id=row.id,
        before=None,
        after=state_of(session, row),
        now=now,
    )
    return row


def get_manual(session: Session, transaction_id: int) -> Transaction:
    row = session.get(Transaction, transaction_id)
    if row is None:
        raise NotFoundError(f"No transaction has the id {transaction_id}.")
    if row.source is not Source.MANUAL:
        raise LedgerRefusedError(
            f"Transaction {transaction_id} came from {row.source.value}, so only a new "
            "statement or import changes it."
        )
    return row


def edit_transaction(
    session: Session, transaction_id: int, entry: Entry, *, now: datetime
) -> Transaction:
    """Replace a manual transaction's type, date, quantity, price, fees, flag and note. Its
    account and what it holds stay; to move it, delete it and add it again.
    """
    row = get_manual(session, transaction_id)
    account = session.get_one(Account, row.account_id)
    entry = _validate(entry, account, target_of(session, row), _today(now))
    before = state_of(session, row)
    guarded(session, [holding_of(row)], lambda: _fill(row, entry))
    _keep_whole(session, row)
    after = state_of(session, row)
    if after == before:
        return row
    audit(
        session,
        action="transaction_edit",
        entity_type="transaction",
        entity_id=row.id,
        before=before,
        after=after,
        now=now,
    )
    return row


def _keep_payouts_held(session: Session, row: Transaction) -> None:
    """A payout belongs to a holding with a transaction, so the last one cannot go first."""
    same = (
        (CashFlow.account_id == row.account_id)
        & CashFlow.instrument_id.is_not_distinct_from(row.instrument_id)
        & CashFlow.scheme_id.is_not_distinct_from(row.scheme_id)
    )
    payouts = session.scalar(select(func.count()).select_from(CashFlow).where(same))
    if not payouts:
        return
    others = session.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(
            Transaction.account_id == row.account_id,
            Transaction.instrument_id.is_not_distinct_from(row.instrument_id),
            Transaction.scheme_id.is_not_distinct_from(row.scheme_id),
            Transaction.id != row.id,
        )
    )
    if not others:
        raise LedgerRefusedError(
            f"Transaction {row.id} is the holding's last, and {payouts} "
            f"{'payout belongs' if payouts == 1 else 'payouts belong'} to the holding. Delete "
            "the payouts first."
        )


def delete_transaction(session: Session, transaction_id: int, *, now: datetime) -> None:
    row = get_manual(session, transaction_id)
    holding = holding_of(row)
    before = state_of(session, row)
    _keep_payouts_held(session, row)

    def remove() -> None:
        # The holding's lots point at the transaction, so they go first, with the lots a
        # demerger allotted on them; the rebuild that follows makes them again from what is left.
        clear_lots(session, [holding])
        session.delete(row)

    guarded(session, [holding], remove)
    audit(
        session,
        action="transaction_delete",
        entity_type="transaction",
        entity_id=transaction_id,
        before=before,
        after=None,
        now=now,
    )
