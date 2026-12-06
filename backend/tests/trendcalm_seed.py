"""A small made-up market for the Trend 20 job: today's Nifty 500 members with steady
random walks, the Nifty 50's sessions, and a sector for some of them. And FRED's monthly
series, for the oil note."""

import math
import random
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import (
    IndexBar,
    IndexImport,
    IndexMembership,
    Instrument,
    InstrumentSector,
    MacroObservation,
    MacroSeries,
    PriceBar,
    RawArtifact,
    Sector,
)
from alphapulse.models.enums import AssetClass, MacroFrequency, SectorBasis, Source, Timeframe
from alphapulse.trendcalm import rule

START = date(2023, 10, 2)
# The last session of May 2025: a review's signal session.
SIGNAL = date(2025, 5, 30)
STOCKS = 40


def weekdays(first: date, last: date) -> list[date]:
    out, day = [], first
    while day <= last:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def isin(k: int) -> str:
    return f"INE{k:05d}A01{k % 10}"


def symbol(k: int) -> str:
    return f"STOCK{k}"


def closes(k: int, days: Sequence[date]) -> list[Decimal]:
    """Stock k's walk: a steady drift and a volatility of its own, the same on every call."""
    draw = random.Random(k)  # noqa: S311 - a repeatable made-up walk, not a secret
    drift = (k % 7 - 3) * 0.08
    vol = 0.1 + (k % 5) * 0.06
    price, out = 100.0 + k, []
    for _ in days:
        price *= math.exp(drift / 252 + vol / math.sqrt(252) * draw.gauss(0, 1))
        out.append(Decimal(f"{price:.2f}"))
    return out


def artifact(session: Session) -> int:
    found = RawArtifact(
        source=Source.UPSTOX, name="bars", sha256=uuid4().hex * 2, content_type="x", size_bytes=0
    )
    session.add(found)
    session.flush()
    return found.id


def market(session: Session, last: date = SIGNAL, stocks: int = STOCKS) -> dict[int, int]:
    """The members, their sectors and every session to `last`. Returns instrument ids by k."""
    raw = artifact(session)
    listing = IndexImport(
        index_code=rule.UNIVERSE_INDEX,
        as_of=START,
        raw_artifact_id=raw,
        members=stocks,
        added=stocks,
        removed=0,
        skipped=0,
    )
    session.add(listing)
    session.add(Sector(code="banks", name="Banks", nse_industry="Financial Services", sort_order=1))
    session.flush()
    ids = {}
    for k in range(1, stocks + 1):
        found = Instrument(
            isin=isin(k), symbol=symbol(k), name=f"Stock {k} Limited", asset_class=AssetClass.EQUITY
        )
        session.add(found)
        session.flush()
        ids[k] = found.id
        session.add(
            IndexMembership(
                index_code=rule.UNIVERSE_INDEX,
                instrument_id=found.id,
                valid_from=START,
                added_by_import_id=listing.id,
            )
        )
        if k % 4 == 0:
            session.add(
                InstrumentSector(
                    instrument_id=found.id,
                    sector_code="banks",
                    basis=SectorBasis.INDUSTRY,
                    reason="made up",
                    nse_industry="Financial Services",
                    updated_at=datetime(2025, 1, 1, tzinfo=IST),
                )
            )
    session.flush()
    sessions(session, weekdays(START, last), ids, raw)
    return ids


def sessions(
    session: Session,
    days: Sequence[date],
    ids: dict[int, int],
    raw: int | None = None,
    only: Sequence[int] | None = None,
    index: bool = True,
) -> None:
    """The Nifty 50's bar and the closes of every stock, or of `only`, on each of `days`."""
    all_days = weekdays(START, days[-1])
    position = {day: n for n, day in enumerate(all_days)}
    if index:
        raw = raw if raw is not None else artifact(session)
        session.execute(
            insert(IndexBar),
            [
                {
                    "index_code": rule.SESSION_INDEX,
                    "day": day,
                    "open": Decimal(20000 + position[day]),
                    "high": Decimal(20000 + position[day]),
                    "low": Decimal(20000 + position[day]),
                    "close": Decimal(20000 + position[day]),
                    "volume": 0,
                    "raw_artifact_id": raw,
                }
                for day in days
            ],
        )
    rows = []
    for k, instrument_id in ids.items():
        if only is not None and k not in only:
            continue
        prices = closes(k, all_days)
        for day in days:
            close = prices[position[day]]
            rows.append(
                {
                    "instrument_id": instrument_id,
                    "timeframe": Timeframe.DAY,
                    "starts_at": datetime.combine(day, time(), IST),
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "volume": 1000 * k,
                }
            )
    if rows:
        session.execute(insert(PriceBar), rows)
    session.flush()


def fred(session: Session, code: str, values: Sequence[tuple[date, str, datetime]]) -> None:
    """A FRED series with a value for each (month, value, when it was known)."""
    series = MacroSeries(
        source=Source.FRED,
        code=code,
        name=code,
        unit="monthly average",
        frequency=MacroFrequency.MONTHLY,
        geography="WLD",
        year_start_month=1,
    )
    session.add(series)
    session.flush()
    raw = artifact(session)
    session.add_all(
        MacroObservation(
            series_id=series.id,
            period_start=period,
            known_from=known_from,
            value=Decimal(value),
            raw_artifact_id=raw,
        )
        for period, value, known_from in values
    )
    session.flush()
