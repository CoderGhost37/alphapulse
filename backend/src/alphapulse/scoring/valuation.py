"""Each sector's aggregate earnings yield at month ends, from yearly net profit in
`fundamental_snapshot` and market caps rebuilt from implied units and adjusted closes.

This is the interim reader for funnel factor 5. The plan compares a sector's earnings yield
with its own 10 years, but Upstox sends only 4 years of statements, so a sector's history here
starts when its members' oldest stored year became known, about 3.5 years back. A run names the
method it used, so a 10-year reader can replace this one without a migration.

Past results are taken as public 2 months after the year they cover ended, the deadline for
annual results, and as stored now: a later restatement is read back into earlier months.
"""

import calendar
import decimal
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.models import FundamentalSnapshot
from alphapulse.models.enums import FundamentalLine, PeriodKind, StatementBasis
from alphapulse.scoring import earnings, sector_index

METHOD = "ey-own-history/1"
MAX_MONTHS = 120
# A year's results are known this many months after the month it ends in.
REPORTING_LAG_MONTHS = 2
# The percent of a sector's members with units that must have a close and a known profit at
# every month end of the window.
SET_PERCENT = 80


@dataclass(frozen=True)
class Profit:
    basis: StatementBasis
    # The first day of the month the year ends in, as stored.
    year: date
    # Crore.
    net_profit: Decimal


def _index(day: date) -> int:
    return day.year * 12 + day.month - 1


def month_ends(today: date, count: int = MAX_MONTHS) -> list[date]:
    """The last days of the `count` complete months before `today`, newest first."""
    ends = []
    for back in range(1, count + 1):
        year, month = divmod(_index(today) - back, 12)
        ends.append(date(year, month + 1, calendar.monthrange(year, month + 1)[1]))
    return ends


def known_profit(years: Mapping[StatementBasis, Mapping[date, Decimal]], at: date) -> Profit | None:
    """The newest yearly net profit public at month end `at`: each basis offers its newest year
    ended at least `REPORTING_LAG_MONTHS` before, the newer wins, consolidated on a tie, and
    none when that year ended more than `earnings.STALE_MONTHS` before.
    """
    found = []
    for basis in earnings.PREFERENCE:
        public = [
            year
            for year in years.get(basis, {})
            if _index(at) - _index(year) >= REPORTING_LAG_MONTHS
        ]
        if public:
            year = max(public)
            found.append(Profit(basis, year, years[basis][year]))
    if not found:
        return None
    # max keeps the first of equal years, which is consolidated.
    newest = max(found, key=lambda profit: profit.year)
    if _index(at) - _index(newest.year) > earnings.STALE_MONTHS:
        return None
    return newest


def net_profits(
    session: Session, instrument_ids: Collection[int], at: datetime
) -> dict[int, dict[StatementBasis, dict[date, Decimal]]]:
    """Each company's yearly net profit by basis and year, as known at `at`."""
    if not instrument_ids:
        return {}
    rows = session.execute(
        select(
            FundamentalSnapshot.instrument_id,
            FundamentalSnapshot.basis,
            FundamentalSnapshot.period_month,
            FundamentalSnapshot.value,
        )
        .where(
            FundamentalSnapshot.instrument_id.in_(instrument_ids),
            FundamentalSnapshot.period_kind == PeriodKind.YEARLY,
            FundamentalSnapshot.line == FundamentalLine.NET_PROFIT,
            FundamentalSnapshot.known_from <= at,
        )
        .order_by(FundamentalSnapshot.known_from)
    ).all()
    # Ordered by when each value became known, so a restatement replaces what it restated.
    found: dict[int, dict[StatementBasis, dict[date, Decimal]]] = {}
    for instrument_id, basis, month, value in rows:
        found.setdefault(instrument_id, {}).setdefault(basis, {})[month] = value
    return found


@dataclass(frozen=True)
class Track:
    """A member's profit and close at each month end, newest first, up to the first month end
    where either is missing.
    """

    instrument_id: int
    units: Decimal
    profits: tuple[Profit, ...]
    closes: tuple[Decimal, ...]


def tracks(
    session: Session, members: Sequence[sector_index.Member], ends: Sequence[date], at: datetime
) -> list[Track]:
    """Every member with units, with its unbroken run back from the newest of `ends`, with
    profits as known at `at`.
    """
    weighted = {
        member.instrument_id: member.units for member in members if member.units is not None
    }
    closes = sector_index.member_closes(session, weighted, ends)
    profits = net_profits(session, weighted, at)
    found = []
    for instrument_id, units in weighted.items():
        run_profits: list[Profit] = []
        run_closes: list[Decimal] = []
        for end in ends:
            close = closes[end].get(instrument_id)
            profit = known_profit(profits.get(instrument_id, {}), end)
            if close is None or profit is None:
                break
            run_profits.append(profit)
            run_closes.append(close.close)
        found.append(Track(instrument_id, units, tuple(run_profits), tuple(run_closes)))
    return found


def window_months(runs: Sequence[int]) -> int:
    """The most month ends, up to `MAX_MONTHS`, that at least `SET_PERCENT` of the members
    have unbroken. 0 when there is no member.
    """
    if not runs:
        return 0
    needed = -(-len(runs) * SET_PERCENT // 100)
    return min(MAX_MONTHS, sorted(runs, reverse=True)[needed - 1])


@dataclass(frozen=True)
class Yield:
    month_end: date
    # Crore, over the set.
    net_profit: Decimal
    market_cap: Decimal
    # Percent, unrounded.
    percent: Decimal


def yields(tracked: Sequence[Track], ends: Sequence[date]) -> list[Yield]:
    """The set's summed net profit over its summed market cap at each of `ends`, newest first.
    Every track must run at least as far back as `ends`.
    """
    found = []
    with decimal.localcontext(prec=sector_index.PRECISION):
        for at, end in enumerate(ends):
            profit = sum((track.profits[at].net_profit for track in tracked), Decimal(0))
            cap = sum((track.units * track.closes[at] for track in tracked), Decimal(0))
            found.append(Yield(end, profit, cap, profit / cap * 100))
    return found
