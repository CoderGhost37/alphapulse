"""Brent crude in rupees against a year earlier, as a pure function. A note on the Trend 20
page: no rule reads it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

# FRED's series of monthly averages, as `alphapulse.macro.catalogue.FRED_SERIES` names them.
BRENT = "DCOILBRENTEU"
RUPEES_PER_DOLLAR = "DEXINUS"


@dataclass(frozen=True)
class Oil:
    # Each the first day of its month.
    month: date
    year_before: date
    # A barrel of Brent in rupees in `month`, over the same in `year_before`.
    ratio: float


def reading(brent: Mapping[date, Decimal], rupees: Mapping[date, Decimal]) -> Oil | None:
    """The ratio for the latest month that both series have, with the month a year before it.
    Each maps a month's first day to its average. None when no month has all four values.
    """

    def barrel(month: date) -> Decimal | None:
        dollars, rate = brent.get(month), rupees.get(month)
        return None if dollars is None or rate is None else dollars * rate

    for month in sorted(brent.keys() & rupees.keys(), reverse=True):
        before = month.replace(year=month.year - 1)
        now, then = barrel(month), barrel(before)
        if now is not None and then is not None and then > 0:
            return Oil(month, before, float(now / then))
    return None
