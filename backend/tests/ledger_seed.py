"""Instruments, schemes, prices and entries for the ledger and holdings tests."""

from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path

from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.ledger import accounts
from alphapulse.ledger import transactions as ledger
from alphapulse.ledger.transactions import Entry, InstrumentRef, SchemeRef
from alphapulse.models import (
    Account,
    Instrument,
    ListedActionSnapshot,
    NavSnapshot,
    PriceBar,
    Scheme,
    SchemeTaxClassification,
    Transaction,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    ListedAction,
    SchemeTaxClass,
    Source,
    Timeframe,
    TransactionType,
)
from alphapulse.raw_store import RawStore

D = Decimal
NOW = datetime(2026, 11, 20, 16, 0, tzinfo=IST)
TODAY = NOW.date()
BUY, SELL = TransactionType.BUY, TransactionType.SELL
RELIANCE = "INE002A01018"
TCS = "INE467B01029"
GOLDBEES = "INF204KB17I5"
ELSS_CODE = 120503
LIQUID_CODE = 119551


def instrument(
    session: Session, isin: str, symbol: str, asset_class: AssetClass = AssetClass.EQUITY
) -> Instrument:
    row = Instrument(isin=isin, symbol=symbol, name=f"{symbol} Ltd", asset_class=asset_class)
    if asset_class is not AssetClass.EQUITY:
        row.tracked_at = NOW
    session.add(row)
    session.flush()
    return row


def scheme(
    session: Session,
    amfi_code: int,
    name: str,
    tax_class: SchemeTaxClass,
    lock_in: int | None,
    category: str = "Equity Scheme - ELSS",
) -> Scheme:
    row = Scheme(amfi_code=amfi_code, name=name, amc="Test AMC", category=category)
    session.add(row)
    session.flush()
    session.add(
        SchemeTaxClassification(
            scheme_id=row.id,
            derived_class=tax_class,
            basis=row.category or "",
            derived_reason="Seeded for a test.",
            lock_in_months=lock_in,
            classified_at=NOW,
        )
    )
    session.flush()
    return row


def close(session: Session, row: Instrument, day: date, price: str) -> None:
    value = D(price)
    session.add(
        PriceBar(
            instrument_id=row.id,
            timeframe=Timeframe.DAY,
            starts_at=datetime.combine(day, time(), IST),
            open=value,
            high=value,
            low=value,
            close=value,
            volume=1000,
        )
    )
    session.flush()


def nav(session: Session, row: Scheme, day: date, value: str) -> None:
    session.add(NavSnapshot(scheme_id=row.id, nav_date=day, nav=D(value)))
    session.flush()


def listed_action(
    session: Session,
    tmp_path: Path,
    row: Instrument,
    kind: ListedAction,
    ex_date: date,
    ratio: tuple[int, int],
) -> int:
    artifact = RawStore(tmp_path / "raw").put(
        session,
        source=Source.UPSTOX,
        name=f"GET /v2/fundamentals/{row.isin}/corporate-actions",
        content=f"{kind} {ex_date}".encode(),
        content_type="application/json",
        fetched_at=NOW,
    )
    session.add(
        ListedActionSnapshot(
            instrument_id=row.id,
            kind=kind,
            ex_date=ex_date,
            announced_on=date(ex_date.year, 1, 1) if ex_date.month > 1 else ex_date,
            dividend_type="",
            known_from=datetime(2026, 11, 20, tzinfo=UTC),
            record_date=ex_date,
            ratio_from=ratio[0],
            ratio_to=ratio[1],
            rupees=None,
            details=f"{kind.value} {ratio[0]}:{ratio[1]}",
            raw_artifact_id=artifact.id,
        )
    )
    session.flush()
    return artifact.id


def demat(session: Session, label: str = "Main") -> Account:
    return accounts.create_account(session, AccountKind.DEMAT, "Groww", label, now=NOW)


def folio(session: Session, number: str = "1234567/89") -> Account:
    return accounts.create_account(session, AccountKind.FOLIO, "Test AMC", number, now=NOW)


def entry(
    type: TransactionType,
    on: date,
    quantity: str,
    price: str,
    fees: str = "0",
    *,
    stt_paid: bool = True,
    note: str | None = None,
) -> Entry:
    return Entry(type, on, D(quantity), D(price), D(fees), stt_paid, note)


def trade(session: Session, account: Account, isin: str, item: Entry) -> Transaction:
    return ledger.add_transaction(session, account.id, InstrumentRef(isin), item, now=NOW)


def fund(session: Session, account: Account, amfi_code: int, item: Entry) -> Transaction:
    return ledger.add_transaction(session, account.id, SchemeRef(amfi_code), item, now=NOW)
