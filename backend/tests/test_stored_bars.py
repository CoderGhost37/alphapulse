from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.maths import atr
from alphapulse.models import IndexBar, Instrument, PriceBar, RawArtifact
from alphapulse.models.enums import AssetClass, Source, Timeframe
from alphapulse.stored_bars import DailyBar, index_daily_bars, instrument_daily_bars

D = Decimal
MON, TUE, WED, THU, FRI = (date(2026, 11, 16) + timedelta(days=n) for n in range(5))


def ohlc(close: int) -> dict[str, Decimal]:
    return {"open": D(close), "high": D(close + 2), "low": D(close - 2), "close": D(close)}


def add_instrument(session: Session, isin: str, symbol: str) -> int:
    instrument = Instrument(isin=isin, symbol=symbol, name=symbol, asset_class=AssetClass.EQUITY)
    session.add(instrument)
    session.flush()
    return instrument.id


def add_bar(
    session: Session, instrument_id: int, starts_at: datetime, close: int, timeframe: Timeframe
) -> None:
    session.add(
        PriceBar(
            instrument_id=instrument_id,
            timeframe=timeframe,
            starts_at=starts_at,
            volume=close * 10,
            **ohlc(close),
        )
    )


def day_start(day: date) -> datetime:
    return datetime.combine(day, time(0), IST)


@pytest.fixture
def reliance(session: Session) -> int:
    reliance = add_instrument(session, "INE002A01018", "RELIANCE")
    other = add_instrument(session, "INE040A01034", "HDFCBANK")
    # No Wednesday bar: a gap the loader must leave as it is.
    for day, close in ((MON, 100), (TUE, 103), (THU, 99), (FRI, 101)):
        add_bar(session, reliance, day_start(day), close, Timeframe.DAY)
        add_bar(session, other, day_start(day), close + 500, Timeframe.DAY)
    add_bar(session, reliance, datetime.combine(THU, time(9, 15), IST), 98, Timeframe.MINUTE_15)
    session.flush()
    return reliance


def test_stock_bars_run_oldest_first_to_the_ist_day_inclusive(
    session: Session, reliance: int
) -> None:
    assert instrument_daily_bars(session, reliance, THU) == [
        DailyBar(MON, D(100), D(102), D(98), D(100), 1000),
        DailyBar(TUE, D(103), D(105), D(101), D(103), 1030),
        DailyBar(THU, D(99), D(101), D(97), D(99), 990),
    ]


def test_a_missing_session_is_not_filled(session: Session, reliance: int) -> None:
    days = [b.day for b in instrument_daily_bars(session, reliance, FRI)]
    assert days == [MON, TUE, THU, FRI]
    assert instrument_daily_bars(session, reliance, WED)[-1].day == TUE


def test_sessions_keeps_the_latest_bars(session: Session, reliance: int) -> None:
    assert [b.day for b in instrument_daily_bars(session, reliance, FRI, sessions=2)] == [THU, FRI]
    assert len(instrument_daily_bars(session, reliance, FRI, sessions=50)) == 4
    with pytest.raises(ValueError, match="sessions"):
        instrument_daily_bars(session, reliance, FRI, sessions=0)


def test_a_day_before_any_bar_gives_no_bars(session: Session, reliance: int) -> None:
    assert instrument_daily_bars(session, reliance, MON - timedelta(days=1)) == []


def test_loaded_bars_feed_the_atr(session: Session, reliance: int) -> None:
    bars = [b.bar() for b in instrument_daily_bars(session, reliance, FRI)]
    # True ranges from Tuesday: max(105 - 101, |105 - 100|, |101 - 100|) = 5,
    # then max(101 - 97, |101 - 103|, |97 - 103|) = 6. ATR(2) seeds at (5 + 6) / 2.
    assert atr(bars, 2)[2].value == D("5.5")


def test_index_bars_run_oldest_first_to_the_day_inclusive(session: Session) -> None:
    artifact = RawArtifact(
        source=Source.UPSTOX,
        name="bars",
        sha256="0" * 64,
        content_type="application/json",
        size_bytes=0,
    )
    session.add(artifact)
    session.flush()
    for code, offset in (("NIFTY 500", 0), ("NIFTY 50", 1000)):
        for day, close in ((MON, 23000), (TUE, 23100), (THU, 23050), (FRI, 22990)):
            session.add(
                IndexBar(
                    index_code=code,
                    day=day,
                    volume=0,
                    raw_artifact_id=artifact.id,
                    **ohlc(close + offset),
                )
            )
    session.flush()

    bars = index_daily_bars(session, "NIFTY 500", THU)
    assert [(b.day, b.close) for b in bars] == [(MON, D(23000)), (TUE, D(23100)), (THU, D(23050))]
    assert [b.day for b in index_daily_bars(session, "NIFTY 500", FRI, sessions=1)] == [FRI]
    assert index_daily_bars(session, "NIFTY 100", FRI) == []
