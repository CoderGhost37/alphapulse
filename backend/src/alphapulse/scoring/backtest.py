"""The sector model's backtest. Factors 3 to 6 depend only on prices and statements, so each is
read again at the last Nifty 500 session of every past month, scored by the research run's
rules and weights, and the sectors ranked by composite. Each sector's own index return over the
next 3 and 6 months then says whether the top third beat the bottom third.

Factors 1 and 2 (themes and activity) can only be judged going forward, from stored runs, and
factor 7 is not built, so none is read. A factor weighted 0 cannot move a composite and is not
read either.

The result flatters the past and is a sanity check, not evidence of an edge. Every month reads
today's Nifty 500 members in their current sectors (`Moment`), so a company that left the
index or failed is missing from every past sector. Units come from today's AMFI list. A year's
statement counts 2 months after it ended. No transaction cost is taken.
"""

import decimal
import hashlib
import json
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import IndexBar, SectorBacktest, SectorBacktestMonth
from alphapulse.models.enums import Factor, FactorRunStatus
from alphapulse.scoring import activity, runs, sector_index, zscore
from alphapulse.scoring.factors import BY_FACTOR, Reading, inputs_json
from alphapulse.scoring.runs import TakeOutcome, TakeResult
from alphapulse.scoring.sector_index import Close, Moment
from alphapulse.universe.importer import NIFTY_500
from alphapulse.universe.sectors import SECTORS

# The rules here. A change to them after it ships needs a new string.
METHOD = "sector-backtest/1"
PAST_FACTORS = (
    Factor.EARNINGS_MOMENTUM,
    Factor.RELATIVE_STRENGTH,
    Factor.VALUATION,
    Factor.BREADTH,
)
PRICE_FACTORS = (Factor.RELATIVE_STRENGTH, Factor.BREADTH)
HORIZONS = (3, 6)
# As a Z across sectors needs. Fewer sectors with a return, as in a gap in the stored bars,
# would test one sector against one.
MIN_SECTORS = zscore.MIN_VALUES
THIRDS = (
    "Sectors with a composite and a return, ranked by composite, ties in funnel order. Each "
    f"third is the whole part of a third of them; with fewer than {MIN_SECTORS}, the month is "
    "not tested."
)
_FUNNEL_ORDER = {sector.code: index for index, sector in enumerate(SECTORS)}
_LOCK = int.from_bytes(
    hashlib.blake2b(b"alphapulse.sector_backtest", digest_size=8).digest(), "big", signed=True
)


@dataclass(frozen=True)
class SectorMonth:
    sector_code: str
    composite: Decimal | None
    # 1 for the highest composite, ties in funnel order. None without a composite.
    rank: int | None
    zs: Mapping[Factor, Decimal]
    # Percent over each horizon, 4 places. None without units and closes at both ends.
    returns: Mapping[int, Decimal | None]


@dataclass(frozen=True)
class Window:
    """The thirds over one horizon from one month. A third of 0 means the month is not tested
    over it: fewer than `MIN_SECTORS` sectors had a composite and a return.
    """

    months: int
    end: date
    sectors: int
    third: int
    top: tuple[str, ...]
    bottom: tuple[str, ...]
    # Equal-weighted means of the stored returns, in percent, 4 places.
    top_return: Decimal | None
    bottom_return: Decimal | None
    spread: Decimal | None
    nifty_return: Decimal | None
    top_less_nifty: Decimal | None


@dataclass(frozen=True)
class Month:
    month_end: date
    # The factors weighed this month: read, weighted above 0 and scored.
    factors: tuple[Factor, ...]
    sectors: tuple[SectorMonth, ...]
    # Only the horizons whose last session is stored.
    windows: Mapping[int, Window]


@dataclass(frozen=True)
class Stats:
    months: int
    hits: int
    # Percent, 2 places. None with no month.
    hit_rate: Decimal | None
    mean_spread: Decimal | None
    median_spread: Decimal | None
    mean_top_less_nifty: Decimal | None


def _month_index(day: date) -> int:
    return day.year * 12 + day.month - 1


def month_ends(session: Session, before: date) -> list[Close]:
    """The Nifty 500's close at the last session of each month, oldest first, for the months
    before `before`'s and before the newest bar's, whose last bar may not be its last session.
    """
    newest = session.scalar(select(func.max(IndexBar.day)).where(IndexBar.index_code == NIFTY_500))
    if newest is None:
        return []
    cutoff = min(newest, before).replace(day=1)
    last = (
        select(func.max(IndexBar.day).label("day"))
        .where(IndexBar.index_code == NIFTY_500, IndexBar.day < cutoff)
        .group_by(func.date_trunc("month", IndexBar.day))
        .subquery()
    )
    rows = session.execute(
        select(IndexBar.day, IndexBar.close)
        .join(last, last.c.day == IndexBar.day)
        .where(IndexBar.index_code == NIFTY_500)
        .order_by(IndexBar.day)
    ).all()
    return [Close(day, close) for day, close in rows]


def _market(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=IST)


def _mean(values: Sequence[Decimal]) -> Decimal:
    with decimal.localcontext(prec=sector_index.PRECISION):
        return activity.rounded(sum(values, Decimal(0)) / len(values))


def rank_by_composite(composites: Mapping[str, Decimal | None]) -> list[str]:
    """Sector codes with a composite, highest first, ties in funnel order."""
    found = [(code, value) for code, value in composites.items() if value is not None]
    found.sort(key=lambda item: (-item[1], _FUNNEL_ORDER[item[0]]))
    return [code for code, _ in found]


def window(
    months: int,
    end: date,
    ranked: Sequence[str],
    returns: Mapping[str, Decimal | None],
    nifty_return: Decimal | None,
) -> Window:
    """The top and bottom thirds of `ranked` among the sectors with a return."""
    eligible = [(code, found) for code in ranked if (found := returns.get(code)) is not None]
    if len(eligible) < MIN_SECTORS:
        return Window(months, end, len(eligible), 0, (), (), None, None, None, nifty_return, None)
    third = len(eligible) // 3
    top, bottom = eligible[:third], eligible[-third:]
    top_return = _mean([found for _, found in top])
    bottom_return = _mean([found for _, found in bottom])
    return Window(
        months,
        end,
        len(eligible),
        third,
        tuple(code for code, _ in top),
        tuple(code for code, _ in bottom),
        top_return,
        bottom_return,
        top_return - bottom_return,
        nifty_return,
        None if nifty_return is None else top_return - nifty_return,
    )


def stats(windows: Sequence[Window]) -> Stats:
    """Over the tested windows only."""
    tested = [found for found in windows if found.spread is not None]
    spreads = [found.spread for found in tested if found.spread is not None]
    against = [found.top_less_nifty for found in tested if found.top_less_nifty is not None]
    hits = sum(1 for spread in spreads if spread > 0)
    with decimal.localcontext(prec=sector_index.PRECISION):
        return Stats(
            len(spreads),
            hits,
            (Decimal(100 * hits) / len(spreads)).quantize(Decimal("0.01")) if spreads else None,
            _mean(spreads) if spreads else None,
            activity.rounded(statistics.median(spreads)) if spreads else None,
            _mean(against) if against else None,
        )


def summary(months: Sequence[Month]) -> dict[int, tuple[Stats, dict[int, Stats]]]:
    """For each horizon, over every month and by the year each window starts in."""
    found = {}
    for horizon in HORIZONS:
        windows = [(m.month_end.year, m.windows[horizon]) for m in months if horizon in m.windows]
        years = sorted({year for year, _ in windows})
        by_year = {year: stats([found for at, found in windows if at == year]) for year in years}
        found[horizon] = (stats([found for _, found in windows]), by_year)
    return found


@dataclass(frozen=True)
class Backtest:
    settings: Mapping[str, Any]
    months: tuple[Month, ...]


def _read(
    session: Session, factors: Sequence[Factor], moment: Moment
) -> dict[Factor, Mapping[str, Reading]]:
    readings = {}
    for factor in factors:
        reader = BY_FACTOR[factor].read
        if reader is None:
            raise ValueError(f"{factor} has no reader")
        readings[factor] = reader(session, moment)
    return readings


def compute(session: Session, *, now: datetime) -> Backtest:
    """Every month from the first whose weighed price factors all score, to the last with a
    3-month window, reading what is stored at `now`.
    """
    weights = runs.factor_weights(session)
    weighed = [f for f in PAST_FACTORS if weights.by_factor[f] > 0]
    gates = [f for f in PRICE_FACTORS if f in weighed]
    ends = month_ends(session, now.astimezone(IST).date())
    by_index = {_month_index(close.day): close for close in ends}
    basket = sector_index.basket(session, at=now)
    weighted = [member.instrument_id for member in basket.members if member.units is not None]
    closes = sector_index.member_closes(session, weighted, [close.day for close in ends])
    members = {sector.code: basket.in_sector(sector.code) for sector in SECTORS}

    months: list[Month] = []
    reader_methods: set[str] = set()
    for start in ends:
        index = _month_index(start.day)
        if index + HORIZONS[0] not in by_index:
            continue
        moment = Moment(_market(start.day), now)
        readings = _read(session, gates, moment)
        scored = runs.score(readings, weights)
        if not months and any(scored.scorings[f].status != FactorRunStatus.SCORED for f in gates):
            continue
        readings |= _read(session, [f for f in weighed if f not in gates], moment)
        scored = runs.score(readings, weights)
        for by_sector in readings.values():
            for reading in by_sector.values():
                method = inputs_json(reading.inputs).get("method")
                if method is not None:
                    reader_methods.add(method)

        composites = {code: scored.weighted[code].composite for code in members}
        ranked = rank_by_composite(composites)
        returns: dict[int, dict[str, Decimal | None]] = {}
        windows: dict[int, Window] = {}
        for horizon in HORIZONS:
            end = by_index.get(index + horizon)
            if end is None:
                continue
            returns[horizon] = {}
            for code, in_sector in members.items():
                found = sector_index.sector_return(in_sector, closes[start.day], closes[end.day])
                returns[horizon][code] = None if found is None else activity.rounded(found.percent)
            nifty = sector_index.index_return(start, end)
            windows[horizon] = window(
                horizon,
                end.day,
                ranked,
                returns[horizon],
                None if nifty is None else activity.rounded(nifty),
            )
        months.append(
            Month(
                start.day,
                tuple(
                    f
                    for f in PAST_FACTORS
                    if f in scored.scorings and scored.scorings[f].status == FactorRunStatus.SCORED
                ),
                tuple(
                    SectorMonth(
                        code,
                        composites[code],
                        ranked.index(code) + 1 if code in ranked else None,
                        scored.zs[code],
                        {horizon: returns[horizon][code] for horizon in returns},
                    )
                    for code in members
                ),
                windows,
            )
        )

    settings = {
        "method": METHOD,
        "scoring_method": runs.METHOD,
        "weights": weights.as_json(),
        "factors_read": [f.value for f in weighed],
        "factors_unweighed": [f.value for f in PAST_FACTORS if f not in weighed],
        "price_factors": [f.value for f in gates],
        "reader_methods": sorted(reader_methods),
        "horizons": list(HORIZONS),
        "thirds": THIRDS,
        "first_month": months[0].month_end.isoformat() if months else None,
        "last_month": months[-1].month_end.isoformat() if months else None,
        "cap_list_period_end": None
        if basket.cap_list is None
        else basket.cap_list.period_end.isoformat(),
        "members": len(basket.members),
        "members_with_units": len(weighted),
    }
    return Backtest(settings, tuple(months))


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:f}"


def _window_json(found: Window) -> dict[str, Any]:
    return {
        "end": found.end.isoformat(),
        "sectors": found.sectors,
        "third": found.third,
        "top": list(found.top),
        "bottom": list(found.bottom),
        "top_return": _text(found.top_return),
        "bottom_return": _text(found.bottom_return),
        "spread": _text(found.spread),
        "nifty_return": _text(found.nifty_return),
        "top_less_nifty": _text(found.top_less_nifty),
    }


def _sectors_json(month: Month) -> dict[str, Any]:
    return {
        sector.sector_code: {
            "composite": _text(sector.composite),
            "rank": sector.rank,
            "zs": {factor.value: _text(z) for factor, z in sector.zs.items()},
            "returns": {str(h): _text(found) for h, found in sector.returns.items()},
        }
        for sector in month.sectors
    }


def _stats_json(found: Stats) -> dict[str, Any]:
    return {
        "months": found.months,
        "hits": found.hits,
        "hit_rate": _text(found.hit_rate),
        "mean_spread": _text(found.mean_spread),
        "median_spread": _text(found.median_spread),
        "mean_top_less_nifty": _text(found.mean_top_less_nifty),
    }


def summary_json(months: Sequence[Month]) -> dict[str, Any]:
    return {
        str(horizon): {
            "overall": _stats_json(overall),
            "by_year": {str(year): _stats_json(found) for year, found in by_year.items()},
        }
        for horizon, (overall, by_year) in summary(months).items()
    }


def _month_json(month: Month) -> dict[str, Any]:
    return {
        "factors": [factor.value for factor in month.factors],
        "sectors": _sectors_json(month),
        "windows": {str(h): _window_json(found) for h, found in month.windows.items()},
    }


def take_backtest(session: Session, *, now: datetime, job_run_id: int | None = None) -> TakeResult:
    """Run the backtest as of `now` in the caller's transaction. When it comes out the same as
    the latest one, that one is the answer and nothing is written.
    """
    session.execute(select(func.pg_advisory_xact_lock(_LOCK)))
    found = compute(session, now=now)
    months = {month.month_end.isoformat(): _month_json(month) for month in found.months}
    totals = summary_json(found.months)
    text = json.dumps(
        {"settings": found.settings, "months": months, "summary": totals},
        sort_keys=True,
        separators=(",", ":"),
    )
    fingerprint = hashlib.sha256(text.encode()).hexdigest()
    latest = session.scalars(
        select(SectorBacktest)
        .order_by(SectorBacktest.taken_at.desc(), SectorBacktest.id.desc())
        .limit(1)
    ).first()
    if latest is not None and latest.fingerprint == fingerprint:
        return TakeResult(TakeOutcome.UNCHANGED, latest.id, 0)
    run = SectorBacktest(
        taken_at=now,
        job_run_id=job_run_id,
        method=METHOD,
        fingerprint=fingerprint,
        settings=dict(found.settings),
        summary=totals,
    )
    session.add(run)
    session.flush()
    session.add_all(
        SectorBacktestMonth(
            run_id=run.id,
            month_end=month.month_end,
            factors=[factor.value for factor in month.factors],
            sectors=months[month.month_end.isoformat()]["sectors"],
            windows=months[month.month_end.isoformat()]["windows"],
        )
        for month in found.months
    )
    session.flush()
    return TakeResult(TakeOutcome.TAKEN, run.id, 1 + len(found.months))


def backtest_sectors(context: JobContext) -> int:
    """The monthly backtest. Writes nothing once one exists in this IST month, so the first
    weekend's run after the research run is the month's.
    """
    first = context.started_at.astimezone(IST).date().replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    taken = context.session.scalar(
        select(SectorBacktest.id)
        .where(
            SectorBacktest.taken_at >= datetime(first.year, first.month, 1, tzinfo=IST),
            SectorBacktest.taken_at < datetime(following.year, following.month, 1, tzinfo=IST),
        )
        .limit(1)
    )
    if taken is not None:
        return 0
    return take_backtest(
        context.session, now=context.started_at, job_run_id=context.run_id
    ).rows_written
