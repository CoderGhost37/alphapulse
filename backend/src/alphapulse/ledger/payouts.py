"""Dividends Kushagra enters by hand: an IDCW payout on a scheme in a folio, or a share
dividend in a demat, stored in `cash_flow` with `source = manual`.

Amount and TDS. The amount is the gross payout declared on the units or shares held, as the
statement or the AMC's or company's advice shows it; the TDS is the tax deducted at source
from it, so the money received is the amount less the TDS. XIRR takes the gross amount, since
TDS is tax paid on Kushagra's behalf and claimed against his tax, and every other flow is
before tax too.

A payout belongs to a holding with at least one transaction on or before its date, so it shows
on Holdings and in that holding's XIRR. Payouts move no units, so they never touch the lots.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.instruments import listings
from alphapulse.ledger.accounts import get_account
from alphapulse.ledger.audit import audit
from alphapulse.ledger.errors import InvalidEntryError, LedgerRefusedError, NotFoundError
from alphapulse.ledger.rebuild import day_text
from alphapulse.ledger.transactions import (
    MONEY_LIMIT,
    MONEY_PLACES,
    InstrumentRef,
    SchemeRef,
    TargetRef,
    checked_number,
    resolve_scheme,
)
from alphapulse.models import Account, CashFlow, Instrument, Scheme, Transaction
from alphapulse.models.enums import AccountKind, CashFlowKind, Source


@dataclass(frozen=True)
class PayoutEntry:
    paid_on: date
    amount: Decimal
    tds: Decimal


def _target(session: Session, target: TargetRef) -> Instrument | Scheme:
    match target:
        case InstrumentRef(isin):
            found = listings.by_isin(session, isin)
            if found is None:
                raise NotFoundError(f"No instrument has the ISIN {isin}.")
            return found
        case SchemeRef(amfi_code):
            return resolve_scheme(session, amfi_code)


def target_of(session: Session, row: CashFlow) -> Instrument | Scheme:
    if row.instrument_id is not None:
        return session.get_one(Instrument, row.instrument_id)
    return session.get_one(Scheme, row.scheme_id)


def _label(target: Instrument | Scheme) -> str:
    return (target.symbol or target.name) if isinstance(target, Instrument) else target.name


def _first_trade(session: Session, account: Account, target: Instrument | Scheme) -> date | None:
    held = (
        Transaction.instrument_id == target.id
        if isinstance(target, Instrument)
        else Transaction.scheme_id == target.id
    )
    return session.scalar(
        select(func.min(Transaction.trade_date)).where(Transaction.account_id == account.id, held)
    )


def _validate(
    session: Session,
    entry: PayoutEntry,
    account: Account,
    target: Instrument | Scheme,
    now: datetime,
) -> PayoutEntry:
    is_share = isinstance(target, Instrument)
    if is_share and account.kind is not AccountKind.DEMAT:
        raise InvalidEntryError("A share or ETF dividend is paid on a demat holding, not a folio.")
    if not is_share and account.kind is not AccountKind.FOLIO:
        raise InvalidEntryError("An IDCW payout is paid on a folio's units, not a demat.")
    today = now.astimezone(IST).date()
    if entry.paid_on > today:
        raise InvalidEntryError(
            f"The payment date {day_text(entry.paid_on)} is after today, {day_text(today)}."
        )
    amount = checked_number(entry.amount, "amount", MONEY_PLACES, MONEY_LIMIT, positive=True)
    tds = checked_number(entry.tds, "TDS", MONEY_PLACES, MONEY_LIMIT, positive=False)
    if tds > amount:
        raise InvalidEntryError(
            f"The TDS {tds:f} is more than the payout {amount:f}. Enter the gross payout as the "
            "amount and the tax deducted from it as the TDS."
        )
    first = _first_trade(session, account, target)
    if first is None:
        raise LedgerRefusedError(
            f"Account {account.id} has no transaction in {_label(target)}. Enter the purchase "
            "first, so the payout belongs to a holding."
        )
    if entry.paid_on < first:
        raise LedgerRefusedError(
            f"The payment date {day_text(entry.paid_on)} is before the first transaction in "
            f"{_label(target)} in this account, on {day_text(first)}."
        )
    return PayoutEntry(entry.paid_on, amount, tds)


def _plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _state(session: Session, row: CashFlow) -> dict[str, Any]:
    found = target_of(session, row)
    target: dict[str, Any] = (
        {"isin": found.isin} if isinstance(found, Instrument) else {"amfi_code": found.amfi_code}
    )
    return {
        "account_id": row.account_id,
        **target,
        "kind": row.kind.value,
        "paid_on": row.paid_on.isoformat(),
        "amount": _plain(row.amount),
        "tds": _plain(row.tds),
        "source_ref": row.source_ref,
    }


def add_payout(
    session: Session, account_id: int, target: TargetRef, entry: PayoutEntry, *, now: datetime
) -> CashFlow:
    account = get_account(session, account_id)
    found = _target(session, target)
    entry = _validate(session, entry, account, found, now)
    row = CashFlow(
        account_id=account.id,
        instrument_id=found.id if isinstance(found, Instrument) else None,
        scheme_id=found.id if isinstance(found, Scheme) else None,
        kind=CashFlowKind.DIVIDEND,
        paid_on=entry.paid_on,
        amount=entry.amount,
        tds=entry.tds,
        source=Source.MANUAL,
        source_ref=f"manual:{uuid.uuid4()}",
    )
    session.add(row)
    session.flush()
    audit(
        session,
        action="payout_add",
        entity_type="cash_flow",
        entity_id=row.id,
        before=None,
        after=_state(session, row),
        now=now,
    )
    return row


def get_manual(session: Session, payout_id: int) -> CashFlow:
    row = session.get(CashFlow, payout_id)
    if row is None or row.kind is not CashFlowKind.DIVIDEND:
        raise NotFoundError(f"No payout has the id {payout_id}.")
    if row.source is not Source.MANUAL:
        raise LedgerRefusedError(
            f"Payout {payout_id} came from {row.source.value}, so only a new statement or import "
            "changes it."
        )
    return row


def edit_payout(session: Session, payout_id: int, entry: PayoutEntry, *, now: datetime) -> CashFlow:
    """Replace a manual payout's date, amount and TDS. Its account and holding stay."""
    row = get_manual(session, payout_id)
    account = session.get_one(Account, row.account_id)
    entry = _validate(session, entry, account, target_of(session, row), now)
    before = _state(session, row)
    row.paid_on, row.amount, row.tds = entry.paid_on, entry.amount, entry.tds
    session.flush()
    after = _state(session, row)
    if after != before:
        audit(
            session,
            action="payout_edit",
            entity_type="cash_flow",
            entity_id=row.id,
            before=before,
            after=after,
            now=now,
        )
    return row


def delete_payout(session: Session, payout_id: int, *, now: datetime) -> None:
    row = get_manual(session, payout_id)
    before = _state(session, row)
    session.delete(row)
    session.flush()
    audit(
        session,
        action="payout_delete",
        entity_type="cash_flow",
        entity_id=payout_id,
        before=before,
        after=None,
        now=now,
    )


def payouts(session: Session, account_id: int | None = None) -> list[CashFlow]:
    """Every dividend, or one account's, newest payment first."""
    query = (
        select(CashFlow)
        .where(CashFlow.kind == CashFlowKind.DIVIDEND)
        .order_by(CashFlow.paid_on.desc(), CashFlow.id.desc())
    )
    if account_id is not None:
        query = query.where(CashFlow.account_id == account_id)
    return list(session.scalars(query))
