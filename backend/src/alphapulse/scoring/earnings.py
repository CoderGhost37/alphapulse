"""Each company's latest two years of revenue and net profit, from the yearly income statements
stored in `fundamental_snapshot` as they were known at a moment.

This is the interim reader for funnel factor 3. Its aim is growth over trailing twelve months,
but Upstox sends only 4 quarters, and TTM growth on a year earlier needs 8 stored ones, which
AlphaPulse holds after the Sep 2027 results. Until then the yearly statements stand in, and a
run names the method it used, so the TTM reader can replace this one without a migration.

A statement stored after the market moment asked, as every one is for a backtest's past
month, counts once the year it covers ended `REPORTING_LAG_MONTHS` before that month: the
deadline for annual results, and an assumption, since AlphaPulse does not know when past
results were published.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import FundamentalSnapshot
from alphapulse.models.enums import FundamentalLine, PeriodKind, StatementBasis
from alphapulse.scoring.sector_index import Moment, months_before
from alphapulse.upstox import fundamentals

METHOD = "annual/1"
STALE_MONTHS = fundamentals.STALE_MONTHS[PeriodKind.YEARLY]
# A year's results are known this many months after the month it ends in.
REPORTING_LAG_MONTHS = 2
LINES = (FundamentalLine.REVENUE, FundamentalLine.NET_PROFIT)
# The basis with the newer pair; consolidated on a tie. Bases are never mixed in a pair.
PREFERENCE = (StatementBasis.CONSOLIDATED, StatementBasis.STANDALONE)


@dataclass(frozen=True)
class YearPair:
    """A company's latest year and the one 12 months before it, both on one basis, in crore."""

    basis: StatementBasis
    # The first day of the month the latest year ends in, as stored.
    year: date
    revenue: Decimal
    prior_revenue: Decimal
    net_profit: Decimal
    prior_net_profit: Decimal


def year_before(month: date) -> date:
    return date(month.year - 1, month.month, 1)


def is_stale(year: date, at: datetime) -> bool:
    return fundamentals.is_stale(year, PeriodKind.YEARLY, at)


Known = dict[tuple[StatementBasis, date, FundamentalLine], Decimal]


def latest_pair(values: Known, basis: StatementBasis) -> YearPair | None:
    """The newest year on `basis` with revenue and net profit for it and the year before."""
    for year in sorted({month for b, month, _ in values if b == basis}, reverse=True):
        wanted = [(basis, month, line) for month in (year, year_before(year)) for line in LINES]
        if all(key in values for key in wanted):
            revenue, net_profit, prior_revenue, prior_net_profit = (values[key] for key in wanted)
            return YearPair(basis, year, revenue, prior_revenue, net_profit, prior_net_profit)
    return None


def newest_pair(values: Known) -> YearPair | None:
    """Each basis offers its newest year with both lines for it and the year before; the newer
    year wins, so a company whose consolidated accounts stopped in 2010 is read standalone.
    """
    found = [pair for basis in PREFERENCE if (pair := latest_pair(values, basis)) is not None]
    # max keeps the first of equal years, which is consolidated.
    return max(found, key=lambda pair: pair.year) if found else None


def year_pairs(
    session: Session, instrument_ids: Collection[int], moment: Moment
) -> dict[int, YearPair]:
    """Each company's newest pair known at `moment`, as `newest_pair` chooses. A company with
    no such year has none.
    """
    if not instrument_ids:
        return {}
    public_by = months_before(
        moment.market.astimezone(IST).date().replace(day=1), REPORTING_LAG_MONTHS
    )
    rows = session.execute(
        select(
            FundamentalSnapshot.instrument_id,
            FundamentalSnapshot.basis,
            FundamentalSnapshot.period_month,
            FundamentalSnapshot.line,
            FundamentalSnapshot.value,
        )
        .where(
            FundamentalSnapshot.instrument_id.in_(instrument_ids),
            FundamentalSnapshot.period_kind == PeriodKind.YEARLY,
            FundamentalSnapshot.line.in_(LINES),
            FundamentalSnapshot.known_from <= moment.stored,
            or_(
                FundamentalSnapshot.known_from <= moment.market,
                FundamentalSnapshot.period_month <= public_by,
            ),
        )
        .order_by(FundamentalSnapshot.known_from)
    ).all()
    # Ordered by when each value became known, so a restatement replaces what it restated.
    known: dict[int, Known] = {}
    for instrument_id, basis, month, line, value in rows:
        known.setdefault(instrument_id, {})[basis, month, line] = value

    return {
        instrument_id: pair
        for instrument_id, values in known.items()
        if (pair := newest_pair(values)) is not None
    }
