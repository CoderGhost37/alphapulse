"""Read stored daily bars for the indicators, so callers do not each write the query.

The bars are returned exactly as `upstox.bars` stored them. Upstox's daily candles are adjusted
for splits and bonuses back through history: across all 19 splits and bonuses with an ex-date
from Nov 2025 to Nov 2026 the stored close moves by 0.88 to 1.02 times from the session before
the ex-date to the ex-date, never by the action's factor, and volume is scaled to match. Nothing
here adjusts them further. Because Upstox restates the whole history after each new action (and
the bars job then replaces it), an indicator computed today over old bars can differ from the same
indicator computed before the action.

Gaps are not filled: a session with no stored bar is simply absent, and the maths sees bars by
position only.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.maths import Bar
from alphapulse.models import IndexBar, PriceBar
from alphapulse.models.enums import Timeframe


@dataclass(frozen=True, slots=True)
class DailyBar:
    """One stored session. `day` is the IST trading day."""

    day: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int

    def bar(self) -> Bar:
        """The high, low and close the ATR reads."""
        return Bar(self.high, self.low, self.close)


def instrument_daily_bars(
    session: Session, instrument_id: int, through: date, *, sessions: int | None = None
) -> list[DailyBar]:
    """A stock's or ETF's daily bars up to and including the IST day `through`, oldest first.

    `sessions` keeps only the latest that many stored bars.
    """
    query = (
        select(PriceBar)
        .where(
            PriceBar.instrument_id == instrument_id,
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at < datetime.combine(through + timedelta(days=1), time(0), IST),
        )
        .order_by(PriceBar.starts_at.desc())
        .limit(_positive(sessions))
    )
    return [
        DailyBar(r.starts_at.astimezone(IST).date(), r.open, r.high, r.low, r.close, r.volume)
        for r in reversed(session.scalars(query).all())
    ]


def index_daily_bars(
    session: Session, index_code: str, through: date, *, sessions: int | None = None
) -> list[DailyBar]:
    """An index's daily bars up to and including `through`, oldest first.

    `sessions` keeps only the latest that many stored bars.
    """
    query = (
        select(IndexBar)
        .where(IndexBar.index_code == index_code, IndexBar.day <= through)
        .order_by(IndexBar.day.desc())
        .limit(_positive(sessions))
    )
    return [
        DailyBar(r.day, r.open, r.high, r.low, r.close, r.volume)
        for r in reversed(session.scalars(query).all())
    ]


def _positive(sessions: int | None) -> int | None:
    if sessions is not None and sessions < 1:
        raise ValueError(f"sessions must be at least 1, got {sessions}")
    return sessions
