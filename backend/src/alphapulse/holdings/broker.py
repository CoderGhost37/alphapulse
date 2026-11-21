"""Groww's own view of the demat, and whether the lots agree with it.

The broker book is the latest good sync: the Groww demat account and each holding Groww listed
on the sync's IST date. A sync that found nothing leaves an empty book, not the day before's.

Reconciliation compares a holding's open lots on that date with Groww's quantity. Shares and
ETF units are whole, so they must match exactly. A holding with no transaction in the account
has no lots yet: its trades wait for the Groww trade export.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.ledger.rebuild import book_of
from alphapulse.lots.engine import LotBook
from alphapulse.lots.reconcile import SHARE_TOLERANCE, reconcile
from alphapulse.lots.store import InstrumentHolding
from alphapulse.models import Account, HoldingSnapshot, ProviderStatus, Transaction
from alphapulse.models.enums import AccountKind, Provider, Source

GROWW = "Groww"


class Reconciliation(StrEnum):
    RECONCILED = "reconciled"
    UNRECONCILED = "unreconciled"
    NO_LOTS = "no_lots"


@dataclass(frozen=True)
class BrokerBook:
    account: Account
    as_of: date
    synced_at: datetime
    # Groww's holding of each instrument, by instrument id.
    snapshots: dict[int, HoldingSnapshot]


@dataclass(frozen=True)
class Check:
    status: Reconciliation
    reported: Decimal
    # What the open lots hold on the sync's date. None with no lots.
    held: Decimal | None


def groww_account(session: Session) -> Account | None:
    """The demat whose broker is Groww, the first made if there are several."""
    return session.scalars(
        select(Account)
        .where(Account.kind == AccountKind.DEMAT, func.lower(Account.institution) == "groww")
        .order_by(Account.id)
        .limit(1)
    ).first()


def broker_book(session: Session) -> BrokerBook | None:
    synced_at = session.scalar(
        select(ProviderStatus.synced_at).where(ProviderStatus.provider == Provider.GROWW)
    )
    account = groww_account(session)
    if synced_at is None or account is None:
        return None
    as_of = synced_at.astimezone(IST).date()
    rows = session.scalars(
        select(HoldingSnapshot).where(
            HoldingSnapshot.source == Source.GROWW,
            HoldingSnapshot.account_id == account.id,
            HoldingSnapshot.as_of == as_of,
            HoldingSnapshot.instrument_id.is_not(None),
        )
    )
    return BrokerBook(
        account, as_of, synced_at, {row.instrument_id: row for row in rows if row.instrument_id}
    )


def check(broker: BrokerBook, instrument_id: int, book: LotBook | None) -> Check:
    """Groww's quantity against the lots. A holding Groww no longer lists reports 0."""
    snapshot = broker.snapshots.get(instrument_id)
    reported = snapshot.quantity if snapshot is not None else Decimal(0)
    if book is None:
        return Check(Reconciliation.NO_LOTS, reported, None)
    found = reconcile(book, reported, broker.as_of, SHARE_TOLERANCE)
    status = Reconciliation.RECONCILED if found.reconciled else Reconciliation.UNRECONCILED
    return Check(status, reported, found.held)


def checks(session: Session, broker: BrokerBook | None = None) -> dict[int, Check]:
    """Each instrument Groww lists or the Groww account has a transaction in, by instrument id."""
    broker = broker or broker_book(session)
    if broker is None:
        return {}
    traded = {
        instrument_id
        for instrument_id in session.scalars(
            select(Transaction.instrument_id)
            .where(Transaction.account_id == broker.account.id)
            .distinct()
        )
        if instrument_id is not None
    }
    return {
        instrument_id: check(
            broker,
            instrument_id,
            book_of(session, InstrumentHolding(broker.account.id, instrument_id))
            if instrument_id in traded
            else None,
        )
        for instrument_id in sorted(set(broker.snapshots) | traded)
    }
