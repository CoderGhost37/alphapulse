"""Month files as the mutual fund consensus build writes them, for tests of the fund picks."""

import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import Account, HoldingSnapshot, Instrument, PriceBar, ProviderStatus
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    LoginStatus,
    Provider,
    Source,
    Timeframe,
)
from alphapulse.picks.ingest import ingest_file


def isin(i: int) -> str:
    return f"INE{i:04d}A0101"


def row(
    i: int,
    total: str,
    *,
    previous: str | None = "100",
    schemes: int = 10,
    foreign: bool = False,
    changes: tuple[int, int, int, int] = (1, 2, 1, 0),
) -> dict[str, Any]:
    added, increased, reduced, removed = changes
    return {
        "isin": f"US{i:09d}0" if foreign else isin(i),
        "name": f"Stock {i} Limited",
        "industry": "Banks",
        "foreign": foreign,
        "total_weight_pct": total,
        "schemes": schemes,
        "amcs": min(schemes, 5),
        "value_crore": "1234.56",
        "share_pct": "0.5000",
        "added": added,
        "increased": increased,
        "reduced": reduced,
        "removed": removed,
        "previous_total_weight_pct": previous,
        "previous_schemes": None if previous is None else (10 if previous != "0.0000" else 0),
    }


def month(
    month: str,
    rows: list[dict[str, Any]],
    *,
    previous: str | None = None,
    read: int = 330,
    expected: int = 333,
) -> dict[str, Any]:
    if previous is None:
        rows = [{**r, "previous_total_weight_pct": None, "previous_schemes": None} for r in rows]
    return {
        "format": 1,
        "month": month,
        "previous_month": previous,
        "schemes_read": read,
        "schemes_expected": expected,
        "schemes_compared": 0 if previous is None else read - 3,
        "stocks": rows,
    }


def standard_rows(count: int = 40) -> list[dict[str, Any]]:
    """Stock 1 is the most held, stock `count` the least, all Indian."""
    return [row(i, f"{1000 - i * 10}.0000") for i in range(1, count + 1)]


def write(store: Path, document: dict[str, Any], name: str | None = None) -> Path:
    path = store / "out" / (name or f"fund-consensus-{document['month']}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document))
    return path


def ingest(engine: Engine, store: Path, document: dict[str, Any], at: datetime) -> None:
    path = write(store, document)
    with Session(engine) as session:
        ingest_file(session, path, at, None)
        session.commit()


def instrument(
    session: Session, i: int, asset_class: AssetClass = AssetClass.EQUITY, name: str | None = None
) -> Instrument:
    found = Instrument(
        isin=isin(i) if asset_class is AssetClass.EQUITY else f"INF{i:04d}A0101",
        symbol=f"S{i}",
        name=name or f"Stock {i} Limited",
        asset_class=asset_class,
    )
    session.add(found)
    session.flush()
    return found


def bar(session: Session, instrument_id: int, day: date, close: str, low: str, high: str) -> None:
    session.add(
        PriceBar(
            instrument_id=instrument_id,
            timeframe=Timeframe.DAY,
            starts_at=datetime.combine(day, time(), IST),
            open=Decimal(close),
            high=Decimal(high),
            low=Decimal(low),
            close=Decimal(close),
            volume=1000,
        )
    )
    session.flush()


def groww(session: Session, synced_on: date, holdings: list[tuple[int, str, str | None]]) -> None:
    """Groww's sync on `synced_on` lists each `(instrument id, quantity, average price)`."""
    account = session.scalar(select(Account).where(Account.institution == "Groww"))
    if account is None:
        account = Account(kind=AccountKind.DEMAT, institution="Groww", number="1")
        session.add(account)
        session.flush()
    synced_at = datetime.combine(synced_on, time(16, 30), IST)
    status = session.get(ProviderStatus, Provider.GROWW) or ProviderStatus(provider=Provider.GROWW)
    status.status = LoginStatus.OK
    status.checked_at = synced_at
    status.expires_at = synced_at + timedelta(hours=21)
    status.http_status = 200
    status.synced_at = synced_at
    status.holdings = len(holdings)
    session.add(status)
    for instrument_id, quantity, average in holdings:
        session.add(
            HoldingSnapshot(
                source=Source.GROWW,
                account_id=account.id,
                instrument_id=instrument_id,
                as_of=synced_on,
                quantity=Decimal(quantity),
                average_price=None if average is None else Decimal(average),
            )
        )
    session.flush()
