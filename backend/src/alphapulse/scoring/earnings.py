"""Each company's latest two years of revenue and net profit, from the yearly income statements
stored in `fundamental_snapshot` as they were known at a moment.

This is the interim reader for funnel factor 3. Its aim is growth over trailing twelve months,
but Upstox sends only 4 quarters, and TTM growth on a year earlier needs 8 stored ones, which
AlphaPulse holds after the Sep 2027 results. Until then the yearly statements stand in, and a
run names the method it used, so the TTM reader can replace this one without a migration.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import FundamentalSnapshot
from alphapulse.models.enums import IncomeLine, PeriodKind, StatementBasis

METHOD = "annual/1"
# A latest year ending more than this many months before the month asked is stale, so a year
# ending Mar 2026 counts until Sep 2027, when the next one should long be out.
STALE_MONTHS = 18
LINES = (IncomeLine.REVENUE, IncomeLine.NET_PROFIT)
# Consolidated accounts when they cover both years, else standalone; never a mix.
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
    asked = at.astimezone(IST).date()
    return (asked.year - year.year) * 12 + asked.month - year.month > STALE_MONTHS


def year_pairs(
    session: Session, instrument_ids: Collection[int], at: datetime
) -> dict[int, YearPair]:
    """Each company's pair at its newest year known at `at`, on any basis. A company whose
    newest year and the year before lack revenue or net profit on both bases has none.
    """
    if not instrument_ids:
        return {}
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
            FundamentalSnapshot.known_from <= at,
        )
        .order_by(FundamentalSnapshot.known_from)
    ).all()
    # Ordered by when each value became known, so a restatement replaces what it restated.
    known: dict[int, dict[tuple[StatementBasis, date, IncomeLine], Decimal]] = {}
    for instrument_id, basis, month, line, value in rows:
        known.setdefault(instrument_id, {})[basis, month, line] = value

    pairs = {}
    for instrument_id, values in known.items():
        year = max(month for _, month, _ in values)
        prior = year_before(year)
        for basis in PREFERENCE:
            wanted = [(basis, month, line) for month in (year, prior) for line in LINES]
            if all(key in values for key in wanted):
                revenue, net_profit, prior_revenue, prior_net_profit = (
                    values[key] for key in wanted
                )
                pairs[instrument_id] = YearPair(
                    basis, year, revenue, prior_revenue, net_profit, prior_net_profit
                )
                break
    return pairs
