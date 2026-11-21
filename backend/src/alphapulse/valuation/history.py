"""Where an index's latest P/E, P/B and dividend yield sit in their own stored history.

For each figure and window the percentile is the share of the window's days with a lower value,
ties counting half: (below + equal / 2) / days * 100, the latest day included. So the window's
lowest value on its own scores 50 / days and a value above every other scores 100 less that.
The median is the middle value, or the mean of the two middle values when the count is even.

The whole stored history is always a window. A 5 or 10 year window ends on the latest day and
starts on the same date that many years before. It is read only when the stored history
reaches back to within 7 days of its start, since a start can fall on a weekend or a holiday;
gaps inside a window are not filled or guessed.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.models import IndexValuation

HUNDRED = Decimal(100)
TWO = Decimal(2)
CENT = Decimal("0.01")
# How far the oldest stored day may sit after a window's start, and how old the latest day may
# be before it is stale.
REACH_DAYS = 7
STALE_DAYS = 7


class ValuationFigure(StrEnum):
    """Which of the three stored figures."""

    PE = "pe"
    PB = "pb"
    DIV_YIELD = "div_yield"


@dataclass(frozen=True)
class Window:
    key: str
    years: int | None


WINDOWS = (Window("all", None), Window("10y", 10), Window("5y", 5))


@dataclass(frozen=True)
class Reading:
    window: Window
    start: date
    first: date
    last: date
    days: int
    below: int
    equal: int
    percentile: Decimal
    median: Decimal
    # The one or two middle values the median comes from.
    middle: tuple[Decimal, ...]
    low: Decimal
    high: Decimal


@dataclass(frozen=True)
class Missing:
    window: Window
    start: date
    reason: str


@dataclass(frozen=True)
class FigureHistory:
    figure: ValuationFigure
    day: date | None
    value: Decimal | None
    windows: list[Reading | Missing]


def years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def percentile(value: Decimal, values: Sequence[Decimal]) -> tuple[int, int, Decimal]:
    """Below, equal and the mid-rank percentile of `value` among `values`, which hold it, to
    2 places, half to even.
    """
    below = sum(1 for other in values if other < value)
    equal = sum(1 for other in values if other == value)
    rank = (Decimal(below) + Decimal(equal) / TWO) / Decimal(len(values)) * HUNDRED
    return below, equal, rank.quantize(CENT)


def median(values: Sequence[Decimal]) -> tuple[Decimal, tuple[Decimal, ...]]:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle], (ordered[middle],)
    pair = (ordered[middle - 1], ordered[middle])
    return (pair[0] + pair[1]) / TWO, pair


def read_window(
    window: Window, latest: date, value: Decimal, series: Sequence[tuple[date, Decimal]]
) -> Reading | Missing:
    """`series` is one figure's stored days, oldest first, ending with `latest`."""
    first_stored = series[0][0]
    start = first_stored if window.years is None else years_before(latest, window.years)
    if first_stored > start + timedelta(days=REACH_DAYS):
        return Missing(
            window,
            start,
            f"The stored history starts on {first_stored:%d %b %Y}, so it does not reach "
            f"{window.years} years back to {start:%d %b %Y}.",
        )
    inside = [(day, figure) for day, figure in series if day >= start]
    values = [figure for _day, figure in inside]
    below, equal, rank = percentile(value, values)
    middle_value, middle = median(values)
    return Reading(
        window=window,
        start=start,
        first=inside[0][0],
        last=inside[-1][0],
        days=len(values),
        below=below,
        equal=equal,
        percentile=rank,
        median=middle_value,
        middle=middle,
        low=min(values),
        high=max(values),
    )


_PICK: dict[ValuationFigure, Callable[[IndexValuation], Decimal | None]] = {
    ValuationFigure.PE: lambda row: row.pe,
    ValuationFigure.PB: lambda row: row.pb,
    ValuationFigure.DIV_YIELD: lambda row: row.div_yield,
}


def figure_history(figure: ValuationFigure, rows: Sequence[IndexValuation]) -> FigureHistory:
    """`rows` are the index's stored days, oldest first. The figure is read on the latest day
    only: a P/B missing on that day is not taken from an earlier one.
    """
    if not rows:
        return FigureHistory(figure, None, None, [])
    latest = rows[-1]
    value = _PICK[figure](latest)
    if value is None:
        return FigureHistory(figure, latest.day, None, [])
    series = [(row.day, found) for row in rows if (found := _PICK[figure](row)) is not None]
    return FigureHistory(
        figure,
        latest.day,
        value,
        [read_window(window, latest.day, value, series) for window in WINDOWS],
    )


def stored_rows(session: Session, index_code: str) -> list[IndexValuation]:
    return list(
        session.scalars(
            select(IndexValuation)
            .where(IndexValuation.index_code == index_code)
            .order_by(IndexValuation.day)
        )
    )
