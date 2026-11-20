"""Rolling CAGR from a scheme's stored NAVs, in Decimal throughout.

A window ends at a calendar month end and starts the same day `horizon` years before. Each end
reads the NAV on or before its date, never interpolated, and a NAV more than `MAX_GAP` older
than the date it stands for is no NAV, so a window over a gap is left out rather than guessed.
Month ends, not every day: windows ending a day apart share all but a day of their returns, so
daily ends add rows without adding information, and every scheme in a category gets the same
ends, which the category median needs.
"""

import bisect
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Context, Decimal

HORIZONS = (1, 3, 5)
# Window ends reach back this many years from the latest NAV.
LOOKBACK_YEARS = 5
# Fewer windows than this give no median or percentiles.
MIN_WINDOWS = 12
# A window's category median needs at least this many schemes with that window.
MIN_PEERS = 3
# Diwali and long weekends leave up to four days without a NAV.
MAX_GAP = timedelta(days=7)
# Stored returns keep 12 places.
PLACES = Decimal("1E-12")
_CONTEXT = Context(prec=34)


@dataclass(frozen=True)
class Navs:
    """A scheme's NAVs, oldest first, with no two on one date."""

    days: Sequence[date]
    values: Sequence[Decimal]

    def on_or_before(self, day: date) -> tuple[date, Decimal] | None:
        """The NAV on `day`, or the latest before it within `MAX_GAP`."""
        index = bisect.bisect_right(self.days, day) - 1
        if index < 0 or day - self.days[index] > MAX_GAP:
            return None
        return self.days[index], self.values[index]


@dataclass(frozen=True)
class Window:
    # The date the window stands for: a month end, or the as-of date for the point return.
    end_for: date
    start: date
    start_nav: Decimal
    end: date
    end_nav: Decimal
    cagr: Decimal


def years_before(day: date, years: int) -> date:
    """The same calendar day `years` earlier, 28 Feb for a 29 Feb with no match."""
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def month_end(day: date) -> date:
    following = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return following - timedelta(days=1)


def month_ends(as_of: date, lookback_years: int = LOOKBACK_YEARS) -> list[date]:
    """Calendar month ends on or before `as_of` and after the same day `lookback_years`
    earlier, oldest first.
    """
    earliest = years_before(as_of, lookback_years)
    ends: list[date] = []
    end = month_end(as_of)
    if end > as_of:
        end = as_of.replace(day=1) - timedelta(days=1)
    while end > earliest:
        ends.append(end)
        end = end.replace(day=1) - timedelta(days=1)
    return ends[::-1]


def cagr(start_nav: Decimal, end_nav: Decimal, years: int) -> Decimal:
    """(end / start) ^ (1 / years) - 1, to 12 places."""
    growth = _CONTEXT.divide(end_nav, start_nav)
    if years != 1:
        growth = _CONTEXT.power(growth, _CONTEXT.divide(Decimal(1), Decimal(years)))
    return _CONTEXT.subtract(growth, Decimal(1)).quantize(PLACES)


def window(navs: Navs, end_for: date, years: int) -> Window | None:
    end = navs.on_or_before(end_for)
    start = navs.on_or_before(years_before(end_for, years))
    if end is None or start is None or start[0] >= end[0]:
        return None
    return Window(end_for, start[0], start[1], end[0], end[1], cagr(start[1], end[1], years))


def rolling_windows(navs: Navs, as_of: date, years: int) -> list[Window]:
    found = (window(navs, end, years) for end in month_ends(as_of))
    return [w for w in found if w is not None]


def percentile(ordered: Sequence[Decimal], fraction: Decimal) -> Decimal:
    """The `fraction` quantile of sorted values, interpolating between the two nearest ranks
    (Hyndman and Fan's type 7, the spreadsheet PERCENTILE.INC), to 12 places.
    """
    if not ordered:
        raise ValueError("no values")
    position = fraction * (len(ordered) - 1)
    lower = int(position)
    weight = position - lower
    value = ordered[lower]
    if weight:
        value += (ordered[lower + 1] - value) * weight
    return value.quantize(PLACES)


@dataclass(frozen=True)
class Distribution:
    median: Decimal
    p10: Decimal
    p90: Decimal


def distribution(returns: Sequence[Decimal]) -> Distribution | None:
    if len(returns) < MIN_WINDOWS:
        return None
    ordered = sorted(returns)
    return Distribution(
        median=percentile(ordered, Decimal("0.5")),
        p10=percentile(ordered, Decimal("0.1")),
        p90=percentile(ordered, Decimal("0.9")),
    )


def median(values: Sequence[Decimal]) -> Decimal:
    return percentile(sorted(values), Decimal("0.5"))


_PAYOUT_WORDS = ("idcw", "dividend", "income distribution", "bonus", "payout", "reinvest")


def pays_out(option: str | None) -> bool:
    """True for an option whose NAV drops at each payout (IDCW, dividend, bonus), read from
    AMFI's option text. Its NAV return is not the fund's return.
    """
    text = (option or "").casefold()
    return any(word in text for word in _PAYOUT_WORDS)
