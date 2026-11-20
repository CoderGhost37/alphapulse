"""A watched name's end-of-day reading from its stored daily bars, computed when read.

Every indicator runs through `alphapulse.maths` over the full stored history (`stored_bars`), so
an EMA or a Wilder average carries its whole seed: over the latest 300 sessions EMA(200) was
0.8% off for RELIANCE (#64). Changes and distances are `maths.distance_from` times 100. A value
that cannot be computed is None with the reason, never 0.

Changes over 1 and 3 months compare the latest close with the close on the same day of the
month that many months before, or the session up to 7 days before it (the 7-day rule of
`sector_index`). The 52-week range is the highest high and lowest low of the sessions after
that day a year before, so it is shorter while the history is.

Reading 6,000 bars and four indicators takes about 0.3 s a name, so readings are kept in this
process keyed by a digest of the stored bars and read again only when a bar is added, changed
or restated.
"""

import bisect
import threading
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.maths import Working, atr_working, distance_from, ema_working, rsi_working
from alphapulse.models import PriceBar
from alphapulse.models.enums import Timeframe
from alphapulse.scoring.sector_index import STALE_DAYS, months_before
from alphapulse.stored_bars import DailyBar, instrument_daily_bars

RSI_PERIOD = 14
ATR_PERIOD = 14
EMA_PERIODS = (50, 200)
HUNDRED = Decimal(100)


@dataclass(frozen=True, slots=True)
class Change:
    """The latest close against the close on `wanted` (or the session up to 7 days before)."""

    wanted: date
    base: DailyBar | None
    percent: Decimal | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class Range52:
    """The highest high and lowest low of the sessions after `since`."""

    since: date
    sessions: int
    high: DailyBar
    low: DailyBar
    from_high: Decimal
    from_low: Decimal
    # The stored history starts after `since`, so the window is shorter than a year.
    partial: bool


@dataclass(frozen=True, slots=True)
class Indicator:
    """An indicator's latest value and the working behind it. `relative` is ATR as a percent
    of the close, or the close against an EMA in percent; None for RSI.
    """

    value: Decimal | None
    relative: Decimal | None
    reason: str | None
    working: Working | None


@dataclass(frozen=True, slots=True)
class Reading:
    """`days` are the IST days of every bar the indicators read, oldest first, so a working
    step's bar position can be named by its day.
    """

    days: Sequence[date]
    latest: DailyBar
    change_1d: Change
    change_1m: Change
    change_3m: Change
    range_52w: Range52
    rsi: Indicator
    atr: Indicator
    ema: dict[int, Indicator]


def _known(value: Decimal | None, what: str) -> Decimal:
    if value is None:
        raise RuntimeError(f"{what} has no value after its warm-up")
    return value


def _percent(price: Decimal, reference: Decimal) -> Decimal:
    return _known(distance_from(price, reference).value, "a distance") * HUNDRED


def _too_few(name: str, needed: int, stored: int) -> str:
    return f"{name} needs {needed} sessions; {stored} {'is' if stored == 1 else 'are'} stored."


def _change_back(bars: Sequence[DailyBar], days: Sequence[date], months: int) -> Change:
    latest = bars[-1]
    wanted = months_before(latest.day, months)
    at = bisect.bisect_right(days, wanted) - 1
    if at < 0 or days[at] < wanted - timedelta(days=STALE_DAYS):
        return Change(
            wanted,
            None,
            None,
            f"No close is stored on {wanted.day} {wanted:%b %Y} or in the {STALE_DAYS} days "
            "before it.",
        )
    base = bars[at]
    return Change(wanted, base, _percent(latest.close, base.close), None)


def _change_1d(bars: Sequence[DailyBar]) -> Change:
    latest = bars[-1]
    if len(bars) < 2:
        return Change(latest.day, None, None, "Only one session is stored, so none before it.")
    base = bars[-2]
    return Change(base.day, base, _percent(latest.close, base.close), None)


def _range_52w(bars: Sequence[DailyBar], days: Sequence[date]) -> Range52:
    latest = bars[-1]
    since = months_before(latest.day, 12)
    window = bars[bisect.bisect_right(days, since) :]
    # The latest session of a tie, since that is the level the price last met.
    high = max(reversed(window), key=lambda bar: bar.high)
    low = min(reversed(window), key=lambda bar: bar.low)
    return Range52(
        since=since,
        sessions=len(window),
        high=high,
        low=low,
        from_high=_percent(latest.close, high.high),
        from_low=_percent(latest.close, low.low),
        partial=days[0] > since,
    )


def _last(working: Working, output: str) -> Decimal | None:
    return working.steps[-1].outputs[output]


def _rsi(closes: Sequence[Decimal]) -> Indicator:
    name = f"RSI({RSI_PERIOD})"
    if len(closes) <= RSI_PERIOD:
        return Indicator(None, None, _too_few(name, RSI_PERIOD + 1, len(closes)), None)
    working = rsi_working(closes, RSI_PERIOD)
    value = _last(working, "rsi")
    reason = None if value is not None else "No gains or losses in the window, so RSI is undefined."
    return Indicator(value, None, reason, working)


def _atr(bars: Sequence[DailyBar]) -> Indicator:
    name = f"ATR({ATR_PERIOD})"
    if len(bars) <= ATR_PERIOD:
        return Indicator(None, None, _too_few(name, ATR_PERIOD + 1, len(bars)), None)
    working = atr_working([bar.bar() for bar in bars], ATR_PERIOD)
    value = _known(_last(working, "atr"), name)
    return Indicator(value, value / bars[-1].close * HUNDRED, None, working)


def _ema(closes: Sequence[Decimal], period: int) -> Indicator:
    if len(closes) < period:
        return Indicator(None, None, _too_few(f"EMA({period})", period, len(closes)), None)
    working = ema_working(closes, period)
    value = _known(_last(working, "ema"), f"EMA({period})")
    return Indicator(value, _percent(closes[-1], value), None, working)


def read(bars: Sequence[DailyBar]) -> Reading:
    """The reading of a name's stored bars, oldest first. There must be at least one."""
    if not bars:
        raise ValueError("a reading needs at least one bar")
    days = [bar.day for bar in bars]
    closes = [bar.close for bar in bars]
    return Reading(
        days=days,
        latest=bars[-1],
        change_1d=_change_1d(bars),
        change_1m=_change_back(bars, days, 1),
        change_3m=_change_back(bars, days, 3),
        range_52w=_range_52w(bars, days),
        rsi=_rsi(closes),
        atr=_atr(bars),
        ema={period: _ema(closes, period) for period in EMA_PERIODS},
    )


type Digest = tuple[object, ...]

_CACHE_SIZE = 128
_cache: OrderedDict[tuple[int, Digest], Reading] = OrderedDict()
_lock = threading.Lock()


def _digests(session: Session, instrument_ids: Sequence[int], through: date) -> dict[int, Digest]:
    """A digest of each instrument's stored daily bars up to `through`. The bars job restates a
    whole history when Upstox changes a close, which moves the sums.
    """
    found = session.execute(
        select(
            PriceBar.instrument_id,
            func.count(),
            func.min(PriceBar.starts_at),
            func.max(PriceBar.starts_at),
            func.sum(PriceBar.open),
            func.sum(PriceBar.high),
            func.sum(PriceBar.low),
            func.sum(PriceBar.close),
            func.sum(PriceBar.volume),
        )
        .where(
            PriceBar.instrument_id.in_(instrument_ids),
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at < datetime.combine(through + timedelta(days=1), time(0), IST),
        )
        .group_by(PriceBar.instrument_id)
    ).all()
    return {row[0]: tuple(row[1:]) for row in found}


def readings(
    session: Session, instrument_ids: Sequence[int], through: date
) -> dict[int, Reading | None]:
    """Each instrument's reading from its bars up to the IST day `through`, None without bars."""
    digests = _digests(session, instrument_ids, through)
    found: dict[int, Reading | None] = {}
    for instrument_id in instrument_ids:
        digest = digests.get(instrument_id)
        if digest is None:
            found[instrument_id] = None
            continue
        key = (instrument_id, digest)
        with _lock:
            cached = _cache.get(key)
            if cached is not None:
                _cache.move_to_end(key)
        if cached is None:
            cached = read(instrument_daily_bars(session, instrument_id, through))
            with _lock:
                _cache[key] = cached
                while len(_cache) > _CACHE_SIZE:
                    _cache.popitem(last=False)
        found[instrument_id] = cached
    return found
