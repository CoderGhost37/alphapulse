"""The funnel's seven sector factors, built or not, and how each built one is read.

`FACTORS` is the one list. Building a later factor is giving its entry a reader: the tables,
the API and the screen already carry all seven. A reader gives every sector in `SECTORS` a
reading as of a moment, with the inputs that made it. A research run stores those inputs as
they stood, so a run still explains its numbers after a theme or a series changes.
"""

import decimal
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models.enums import Factor, MacroFrequency, ScaleRule, StatementBasis, ZKind
from alphapulse.scoring import activity, earnings, sector_index, valuation, zscore
from alphapulse.scoring.activity import ActivityStatus
from alphapulse.themes import register
from alphapulse.universe.sectors import SECTORS


class RawUnit(StrEnum):
    """How a factor's raw value reads, which the screen formats it by."""

    STRENGTH = "strength"
    PERCENT = "percent"
    PERCENTAGE_POINTS = "percentage_points"


@dataclass(frozen=True)
class TailwindTerm:
    theme_id: int
    title: str
    counted_strength: Decimal
    exposure: int
    contribution: Decimal


@dataclass(frozen=True)
class TailwindInputs:
    # Largest effect first.
    terms: tuple[TailwindTerm, ...]
    kind: Literal[Factor.MACRO_TAILWIND] = Factor.MACRO_TAILWIND


@dataclass(frozen=True)
class SnapshotSeries:
    id: int
    code: str
    name: str
    unit: str
    frequency: MacroFrequency
    year_start_month: int


@dataclass(frozen=True)
class GrowthTerm:
    period: date
    value: Decimal
    year_ago: date
    year_ago_value: Decimal
    growth: Decimal


@dataclass(frozen=True)
class ActivityInputs:
    activity_status: ActivityStatus
    series: SnapshotSeries | None
    latest_period: date | None
    recent_periods: int
    recent_growth: Decimal | None
    trailing_growth: Decimal | None
    # Newest first.
    terms: tuple[GrowthTerm, ...]
    kind: Literal[Factor.ACTIVITY_ACCELERATION] = Factor.ACTIVITY_ACCELERATION


@dataclass(frozen=True)
class RelativeWindow:
    months: int
    # The days asked, and the Nifty 500 sessions whose closes stood for them.
    start: date
    end: date
    benchmark_start: date | None
    benchmark_end: date | None
    # Percent, 4 places.
    sector_return: Decimal | None
    benchmark_return: Decimal | None
    # Percentage points, 4 places.
    excess: Decimal | None
    members_used: int


@dataclass(frozen=True)
class RelativeStrengthInputs:
    # The last day of the six months whose average caps weighted the members.
    cap_list_period_end: date | None
    # 6 months, then 12.
    windows: tuple[RelativeWindow, ...]
    members: int
    # Not on the list in use, or without a bar in its six months.
    members_without_units: int
    # With units, but no close for at least one of the days asked.
    members_without_closes: int
    kind: Literal[Factor.RELATIVE_STRENGTH] = Factor.RELATIVE_STRENGTH


@dataclass(frozen=True)
class BreadthInputs:
    # The run's IST date, then a month before.
    day: date
    prior_day: date
    members: int
    # With a close and 200 daily closes up to it on both days.
    members_counted: int
    members_without_history: int
    above_now: int
    above_then: int
    # Percent of the members counted, 4 places.
    level: Decimal | None
    prior: Decimal | None
    # Percentage points, 4 places.
    change: Decimal | None
    kind: Literal[Factor.BREADTH] = Factor.BREADTH


@dataclass(frozen=True)
class YearEnd:
    # The first day of the month a latest year ends in.
    month: date
    companies: int


@dataclass(frozen=True)
class EarningsInputs:
    # `annual/1` reads yearly statements; the TTM reader will name its own.
    method: str
    members: int
    # With revenue and net profit on one basis for a latest year that is not stale and the
    # year before it.
    members_counted: int
    members_stale: int
    members_without_statements: int
    standalone_used: int
    # The counted members' latest years by the month they end, newest first.
    latest_years: tuple[YearEnd, ...]
    # Crore, summed over the counted members.
    revenue_now: Decimal
    revenue_prior: Decimal
    net_profit_now: Decimal
    net_profit_prior: Decimal
    # Percent, 4 places.
    revenue_growth: Decimal | None
    profit_growth: Decimal | None
    kind: Literal[Factor.EARNINGS_MOMENTUM] = Factor.EARNINGS_MOMENTUM


@dataclass(frozen=True)
class MonthlyYield:
    # The month end asked; each member's close is its latest bar up to 7 days before it.
    month_end: date
    # Percent, 4 places.
    earnings_yield: Decimal


@dataclass(frozen=True)
class ValuationInputs:
    # `ey-own-history/1` reads the history the stored statements reach; a 10-year reader will
    # name its own.
    method: str
    members: int
    members_with_units: int
    # With units, but not in the set.
    members_excluded: int
    # Members with a close and a known net profit at every month end of the window.
    set_size: int
    months: int
    first_month: date | None
    last_month: date | None
    # Crore, over the set at the last month end; the cap to 2 places.
    net_profit_now: Decimal | None
    market_cap_now: Decimal | None
    # Percent, 4 places.
    earnings_yield_now: Decimal | None
    # From the months before the last, to 12 places.
    center: Decimal | None
    scale: Decimal | None
    scale_rule: ScaleRule | None
    # Newest first.
    series: tuple[MonthlyYield, ...]
    kind: Literal[Factor.VALUATION] = Factor.VALUATION


Inputs = (
    TailwindInputs
    | ActivityInputs
    | RelativeStrengthInputs
    | BreadthInputs
    | EarningsInputs
    | ValuationInputs
)


@dataclass(frozen=True)
class Reading:
    """One sector's value of one factor. No raw value means missing; a raw value that is not
    scorable is shown but skipped. `detail` says why for either.
    """

    raw: Decimal | None
    scorable: bool
    detail: str | None
    inputs: Inputs
    # The center and scale of the sector's own history, for a factor scored against it.
    history: zscore.Spread | None = None


Reader = Callable[[Session, sector_index.Moment], Mapping[str, Reading]]


@dataclass(frozen=True)
class FactorDef:
    factor: Factor
    name: str
    raw_unit: RawUnit
    z_kind: ZKind
    read: Reader | None


def _tailwind(session: Session, moment: sector_index.Moment) -> dict[str, Reading]:
    found = register.tailwind(session, today=moment.market.astimezone(IST).date())
    return {
        sector.sector_code: Reading(
            sector.tailwind,
            True,
            None,
            TailwindInputs(
                tuple(
                    TailwindTerm(
                        term.theme_id,
                        term.title,
                        term.counted_strength,
                        term.exposure,
                        term.contribution,
                    )
                    for term in sector.contributions
                )
            ),
        )
        for sector in found
    }


def _activity(session: Session, moment: sector_index.Moment) -> dict[str, Reading]:
    readings = {}
    for sector in activity.activity(session, as_of=moment.market):
        measured = sector.measure
        series = None if sector.choice is None else sector.choice.series
        inputs = ActivityInputs(
            activity_status=measured.status,
            series=None
            if series is None
            else SnapshotSeries(
                series.id,
                series.code,
                series.name,
                series.unit,
                series.frequency,
                series.year_start_month,
            ),
            latest_period=measured.latest_period,
            recent_periods=measured.recent_periods,
            recent_growth=measured.recent_growth,
            trailing_growth=measured.trailing_growth,
            terms=tuple(
                GrowthTerm(
                    term.period,
                    term.value,
                    term.year_ago,
                    term.year_ago_value,
                    activity.rounded(term.growth),
                )
                for term in measured.terms
            ),
        )
        readings[sector.sector_code] = Reading(
            measured.acceleration,
            measured.status == ActivityStatus.MEASURED,
            measured.detail,
            inputs,
        )
    return readings


RS_WINDOW_MONTHS = (6, 12)
RS_SKIP_MONTHS = 1


def _relative_strength(session: Session, moment: sector_index.Moment) -> dict[str, Reading]:
    """Each sector's 6- and 12-month return less the Nifty 500's, skipping the latest month, as
    the mean of the two in percentage points.
    """
    today = moment.market.astimezone(IST).date()
    end = sector_index.months_before(today, RS_SKIP_MONTHS)
    starts = [sector_index.months_before(today, months) for months in RS_WINDOW_MONTHS]
    days = [end, *starts]
    basket = sector_index.basket(session, at=moment.stored)
    weighted = [member.instrument_id for member in basket.members if member.units is not None]
    closes = sector_index.member_closes(session, weighted, days)
    benchmark = {day: sector_index.index_close(session, day) for day in days}
    benchmark_returns = [
        sector_index.index_return(benchmark[start], benchmark[end]) for start in starts
    ]
    without_benchmark = next((day for day in sorted(days) if benchmark[day] is None), None)

    readings = {}
    for sector in SECTORS:
        members = basket.in_sector(sector.code)
        with_units = [member for member in members if member.units is not None]
        windows = []
        excesses = []
        for months, start, benchmark_return in zip(
            RS_WINDOW_MONTHS, starts, benchmark_returns, strict=True
        ):
            found = sector_index.sector_return(with_units, closes[start], closes[end])
            excess = (
                None
                if found is None or benchmark_return is None
                else found.percent - benchmark_return
            )
            excesses.append(excess)
            windows.append(
                RelativeWindow(
                    months=months,
                    start=start,
                    end=end,
                    benchmark_start=_session_day(benchmark[start]),
                    benchmark_end=_session_day(benchmark[end]),
                    sector_return=_rounded(None if found is None else found.percent),
                    benchmark_return=_rounded(benchmark_return),
                    excess=_rounded(excess),
                    members_used=0 if found is None else found.members,
                )
            )
        inputs = RelativeStrengthInputs(
            cap_list_period_end=None if basket.cap_list is None else basket.cap_list.period_end,
            windows=tuple(windows),
            members=len(members),
            members_without_units=len(members) - len(with_units),
            members_without_closes=sum(
                1
                for member in with_units
                if any(member.instrument_id not in closes[day] for day in days)
            ),
        )
        detail = None
        if basket.cap_list is None:
            detail = "No AMFI market-cap list was in use, so no member has a weight."
        elif without_benchmark is not None:
            detail = (
                f"The Nifty 500 has no close in the {sector_index.STALE_DAYS} days up to "
                f"{without_benchmark:%d %b %Y}."
            )
        elif not members:
            detail = "No Nifty 500 member is in this sector."
        else:
            empty = [window.months for window in windows if window.members_used == 0]
            if empty:
                detail = (
                    f"No member had a weight and a close at both ends of the {empty[0]}-month "
                    "window."
                )
        # With no detail, every window has a sector and a benchmark return.
        known = [excess for excess in excesses if excess is not None]
        raw = None
        if detail is None:
            with decimal.localcontext(prec=sector_index.PRECISION):
                raw = activity.rounded(sum(known, Decimal(0)) / len(known))
        readings[sector.code] = Reading(raw, raw is not None, detail, inputs)
    return readings


BREADTH_SESSIONS = 200
BREADTH_CHANGE_MONTHS = 1


def _breadth(session: Session, moment: sector_index.Moment) -> dict[str, Reading]:
    """Each sector's percent of members above their 200-day average and its change over a
    month, as the mean of the two in percentage points. Only members measurable on both days
    count, so a member gaining enough history does not move the change.
    """
    day = moment.market.astimezone(IST).date()
    prior_day = sector_index.months_before(day, BREADTH_CHANGE_MONTHS)
    basket = sector_index.basket(session, at=moment.stored)
    ids = [member.instrument_id for member in basket.members]
    closes = sector_index.member_closes(session, ids, (day, prior_day))
    now, then = (
        sector_index.above_average(session, closes[asked], BREADTH_SESSIONS)
        for asked in (day, prior_day)
    )

    readings = {}
    for sector in SECTORS:
        members = basket.in_sector(sector.code)
        counted = [
            member.instrument_id
            for member in members
            if member.instrument_id in now and member.instrument_id in then
        ]
        above_now = sum(now[instrument_id] for instrument_id in counted)
        above_then = sum(then[instrument_id] for instrument_id in counted)
        level = prior = change = raw = None
        detail = None
        if not members:
            detail = "No Nifty 500 member is in this sector."
        elif not counted:
            detail = (
                f"No member had a close within {sector_index.STALE_DAYS} days up to both "
                f"{day:%d %b %Y} and {prior_day:%d %b %Y} with {BREADTH_SESSIONS} daily closes "
                "up to it."
            )
        else:
            with decimal.localcontext(prec=sector_index.PRECISION):
                level = Decimal(100 * above_now) / len(counted)
                prior = Decimal(100 * above_then) / len(counted)
                change = level - prior
                raw = activity.rounded((level + change) / 2)
        inputs = BreadthInputs(
            day=day,
            prior_day=prior_day,
            members=len(members),
            members_counted=len(counted),
            members_without_history=len(members) - len(counted),
            above_now=above_now,
            above_then=above_then,
            level=_rounded(level),
            prior=_rounded(prior),
            change=_rounded(change),
        )
        readings[sector.code] = Reading(raw, raw is not None, detail, inputs)
    return readings


def _earnings_momentum(session: Session, moment: sector_index.Moment) -> dict[str, Reading]:
    """Each sector's growth in summed revenue and summed net profit over its members' latest
    two years, as the mean of the two in percent. Summing first weights a company by its size,
    and a small company's swing from a tiny base cannot dominate.
    """
    basket = sector_index.basket(session, at=moment.stored)
    ids = [member.instrument_id for member in basket.members]
    pairs = earnings.year_pairs(session, ids, moment)

    readings = {}
    for sector in SECTORS:
        members = basket.in_sector(sector.code)
        found = [pairs[member.instrument_id] for member in members if member.instrument_id in pairs]
        counted = [pair for pair in found if not earnings.is_stale(pair.year, moment.market)]
        years: dict[date, int] = {}
        for pair in counted:
            years[pair.year] = years.get(pair.year, 0) + 1
        with decimal.localcontext(prec=sector_index.PRECISION):
            revenue_now = sum((pair.revenue for pair in counted), Decimal(0))
            revenue_prior = sum((pair.prior_revenue for pair in counted), Decimal(0))
            profit_now = sum((pair.net_profit for pair in counted), Decimal(0))
            profit_prior = sum((pair.prior_net_profit for pair in counted), Decimal(0))
            revenue_growth = (revenue_now / revenue_prior - 1) * 100 if revenue_prior > 0 else None
            profit_growth = (profit_now / profit_prior - 1) * 100 if profit_prior > 0 else None
            raw = None
            detail = None
            if not members:
                detail = "No Nifty 500 member is in this sector."
            elif not counted:
                detail = (
                    "No member had revenue and net profit on one basis for a year ending within "
                    f"{earnings.STALE_MONTHS} months and the year before it."
                )
            elif revenue_growth is None:
                detail = (
                    f"The counted members' revenue for the year before sums to "
                    f"{revenue_prior.normalize():f} crore, so it has no growth."
                )
            elif profit_growth is None:
                detail = (
                    f"The counted members' net profit for the year before sums to "
                    f"{profit_prior.normalize():f} crore, so it has no growth."
                )
            else:
                raw = activity.rounded((revenue_growth + profit_growth) / 2)
        inputs = EarningsInputs(
            method=earnings.METHOD,
            members=len(members),
            members_counted=len(counted),
            members_stale=len(found) - len(counted),
            members_without_statements=len(members) - len(found),
            standalone_used=sum(1 for pair in counted if pair.basis == StatementBasis.STANDALONE),
            latest_years=tuple(
                YearEnd(month, years[month]) for month in sorted(years, reverse=True)
            ),
            revenue_now=revenue_now,
            revenue_prior=revenue_prior,
            net_profit_now=profit_now,
            net_profit_prior=profit_prior,
            revenue_growth=_rounded(revenue_growth),
            profit_growth=_rounded(profit_growth),
        )
        readings[sector.code] = Reading(raw, raw is not None, detail, inputs)
    return readings


VALUATION_MIN_MONTHS = zscore.MIN_HISTORY + 1


def _valuation(session: Session, moment: sector_index.Moment) -> dict[str, Reading]:
    """Each sector's earnings yield, summed net profit over summed market cap, at the last
    month end, against its own monthly yields before it. The same members count at every month
    end, so a listing or a missing statement cannot move the yield; the window is as long as
    80% of the members with units allow.
    """
    ends = valuation.month_ends(moment.market.astimezone(IST).date())
    basket = sector_index.basket(session, at=moment.stored)
    tracked = {
        track.instrument_id: track
        for track in valuation.tracks(session, basket.members, ends, moment.stored)
    }

    readings = {}
    for sector in SECTORS:
        members = basket.in_sector(sector.code)
        weighted = [tracked[m.instrument_id] for m in members if m.instrument_id in tracked]
        months = valuation.window_months([len(track.profits) for track in weighted])
        in_set = []
        if months >= VALUATION_MIN_MONTHS:
            in_set = [track for track in weighted if len(track.profits) >= months]
        found = valuation.yields(in_set, ends[:months]) if in_set else []
        series = tuple(MonthlyYield(y.month_end, activity.rounded(y.percent)) for y in found)
        spread = zscore.own_history([month.earnings_yield for month in series[1:]])
        detail = None
        if not members:
            detail = "No Nifty 500 member is in this sector."
        elif basket.cap_list is None:
            detail = "No AMFI market-cap list was in use, so no member has a weight."
        elif not weighted:
            detail = "No member has a weight on the AMFI list in use."
        elif not in_set:
            reaching = sum(1 for track in weighted if len(track.profits) >= VALUATION_MIN_MONTHS)
            detail = (
                f"Not enough history: {reaching} of the {len(weighted)} members with a weight "
                "had a close and a known net profit at each of the last "
                f"{VALUATION_MIN_MONTHS} month ends, and {valuation.SET_PERCENT}% must."
            )
        now = found[0] if found else None
        inputs = ValuationInputs(
            method=valuation.METHOD,
            members=len(members),
            members_with_units=len(weighted),
            members_excluded=len(weighted) - len(in_set),
            set_size=len(in_set),
            months=len(series),
            first_month=series[-1].month_end if series else None,
            last_month=series[0].month_end if series else None,
            net_profit_now=None if now is None else now.net_profit,
            market_cap_now=None if now is None else _crore(now.market_cap),
            earnings_yield_now=series[0].earnings_yield if series else None,
            center=spread.center,
            scale=spread.scale,
            scale_rule=spread.scale_rule,
            series=series,
        )
        raw = series[0].earnings_yield if series else None
        readings[sector.code] = Reading(raw, raw is not None, detail, inputs, spread)
    return readings


def _crore(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=decimal.ROUND_HALF_EVEN)


def _session_day(close: sector_index.Close | None) -> date | None:
    return None if close is None else close.day


def _rounded(value: Decimal | None) -> Decimal | None:
    return None if value is None else activity.rounded(value)


FACTORS: tuple[FactorDef, ...] = (
    FactorDef(
        Factor.MACRO_TAILWIND,
        "Macro tailwind",
        RawUnit.STRENGTH,
        ZKind.ACROSS_SECTORS,
        _tailwind,
    ),
    FactorDef(
        Factor.ACTIVITY_ACCELERATION,
        "Activity acceleration",
        RawUnit.PERCENTAGE_POINTS,
        ZKind.ACROSS_SECTORS,
        _activity,
    ),
    FactorDef(
        Factor.EARNINGS_MOMENTUM,
        "Earnings momentum",
        RawUnit.PERCENT,
        ZKind.ACROSS_SECTORS,
        _earnings_momentum,
    ),
    FactorDef(
        Factor.RELATIVE_STRENGTH,
        "Relative strength",
        RawUnit.PERCENTAGE_POINTS,
        ZKind.ACROSS_SECTORS,
        _relative_strength,
    ),
    FactorDef(
        Factor.VALUATION,
        "Valuation",
        RawUnit.PERCENT,
        ZKind.OWN_HISTORY,
        _valuation,
    ),
    FactorDef(
        Factor.BREADTH,
        "Breadth",
        RawUnit.PERCENTAGE_POINTS,
        ZKind.ACROSS_SECTORS,
        _breadth,
    ),
    FactorDef(Factor.FOREIGN_FLOWS, "Foreign flows", RawUnit.PERCENT, ZKind.ACROSS_SECTORS, None),
)
BY_FACTOR: Mapping[Factor, FactorDef] = {definition.factor: definition for definition in FACTORS}


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:f}"


def _decimal(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _day(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _iso(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def inputs_json(inputs: Inputs) -> dict[str, Any]:
    match inputs:
        case TailwindInputs():
            return {
                "kind": inputs.kind.value,
                "terms": [
                    {
                        "theme_id": term.theme_id,
                        "title": term.title,
                        "counted_strength": _text(term.counted_strength),
                        "exposure": term.exposure,
                        "contribution": _text(term.contribution),
                    }
                    for term in inputs.terms
                ],
            }
        case ActivityInputs():
            series = inputs.series
            return {
                "kind": inputs.kind.value,
                "activity_status": inputs.activity_status.value,
                "series": None
                if series is None
                else {
                    "id": series.id,
                    "code": series.code,
                    "name": series.name,
                    "unit": series.unit,
                    "frequency": series.frequency.value,
                    "year_start_month": series.year_start_month,
                },
                "latest_period": _iso(inputs.latest_period),
                "recent_periods": inputs.recent_periods,
                "recent_growth": _text(inputs.recent_growth),
                "trailing_growth": _text(inputs.trailing_growth),
                "terms": [
                    {
                        "period": term.period.isoformat(),
                        "value": _text(term.value),
                        "year_ago": term.year_ago.isoformat(),
                        "year_ago_value": _text(term.year_ago_value),
                        "growth": _text(term.growth),
                    }
                    for term in inputs.terms
                ],
            }
        case RelativeStrengthInputs():
            return {
                "kind": inputs.kind.value,
                "cap_list_period_end": _iso(inputs.cap_list_period_end),
                "windows": [
                    {
                        "months": window.months,
                        "start": window.start.isoformat(),
                        "end": window.end.isoformat(),
                        "benchmark_start": _iso(window.benchmark_start),
                        "benchmark_end": _iso(window.benchmark_end),
                        "sector_return": _text(window.sector_return),
                        "benchmark_return": _text(window.benchmark_return),
                        "excess": _text(window.excess),
                        "members_used": window.members_used,
                    }
                    for window in inputs.windows
                ],
                "members": inputs.members,
                "members_without_units": inputs.members_without_units,
                "members_without_closes": inputs.members_without_closes,
            }
        case BreadthInputs():
            return {
                "kind": inputs.kind.value,
                "day": inputs.day.isoformat(),
                "prior_day": inputs.prior_day.isoformat(),
                "members": inputs.members,
                "members_counted": inputs.members_counted,
                "members_without_history": inputs.members_without_history,
                "above_now": inputs.above_now,
                "above_then": inputs.above_then,
                "level": _text(inputs.level),
                "prior": _text(inputs.prior),
                "change": _text(inputs.change),
            }
        case EarningsInputs():
            return {
                "kind": inputs.kind.value,
                "method": inputs.method,
                "members": inputs.members,
                "members_counted": inputs.members_counted,
                "members_stale": inputs.members_stale,
                "members_without_statements": inputs.members_without_statements,
                "standalone_used": inputs.standalone_used,
                "latest_years": [
                    {"month": year.month.isoformat(), "companies": year.companies}
                    for year in inputs.latest_years
                ],
                "revenue_now": _text(inputs.revenue_now),
                "revenue_prior": _text(inputs.revenue_prior),
                "net_profit_now": _text(inputs.net_profit_now),
                "net_profit_prior": _text(inputs.net_profit_prior),
                "revenue_growth": _text(inputs.revenue_growth),
                "profit_growth": _text(inputs.profit_growth),
            }
        case ValuationInputs():
            return {
                "kind": inputs.kind.value,
                "method": inputs.method,
                "members": inputs.members,
                "members_with_units": inputs.members_with_units,
                "members_excluded": inputs.members_excluded,
                "set_size": inputs.set_size,
                "months": inputs.months,
                "first_month": _iso(inputs.first_month),
                "last_month": _iso(inputs.last_month),
                "net_profit_now": _text(inputs.net_profit_now),
                "market_cap_now": _text(inputs.market_cap_now),
                "earnings_yield_now": _text(inputs.earnings_yield_now),
                "center": _text(inputs.center),
                "scale": _text(inputs.scale),
                "scale_rule": None if inputs.scale_rule is None else inputs.scale_rule.value,
                "series": [
                    [month.month_end.isoformat(), _text(month.earnings_yield)]
                    for month in inputs.series
                ],
            }


def parse_inputs(stored: Mapping[str, Any]) -> Inputs:
    match Factor(stored["kind"]):
        case Factor.MACRO_TAILWIND:
            return TailwindInputs(
                tuple(
                    TailwindTerm(
                        term["theme_id"],
                        term["title"],
                        Decimal(term["counted_strength"]),
                        term["exposure"],
                        Decimal(term["contribution"]),
                    )
                    for term in stored["terms"]
                )
            )
        case Factor.ACTIVITY_ACCELERATION:
            series = stored["series"]
            return ActivityInputs(
                activity_status=ActivityStatus(stored["activity_status"]),
                series=None
                if series is None
                else SnapshotSeries(
                    series["id"],
                    series["code"],
                    series["name"],
                    series["unit"],
                    MacroFrequency(series["frequency"]),
                    series["year_start_month"],
                ),
                latest_period=_day(stored["latest_period"]),
                recent_periods=stored["recent_periods"],
                recent_growth=_decimal(stored["recent_growth"]),
                trailing_growth=_decimal(stored["trailing_growth"]),
                terms=tuple(
                    GrowthTerm(
                        date.fromisoformat(term["period"]),
                        Decimal(term["value"]),
                        date.fromisoformat(term["year_ago"]),
                        Decimal(term["year_ago_value"]),
                        Decimal(term["growth"]),
                    )
                    for term in stored["terms"]
                ),
            )
        case Factor.RELATIVE_STRENGTH:
            return RelativeStrengthInputs(
                cap_list_period_end=_day(stored["cap_list_period_end"]),
                windows=tuple(
                    RelativeWindow(
                        months=window["months"],
                        start=date.fromisoformat(window["start"]),
                        end=date.fromisoformat(window["end"]),
                        benchmark_start=_day(window["benchmark_start"]),
                        benchmark_end=_day(window["benchmark_end"]),
                        sector_return=_decimal(window["sector_return"]),
                        benchmark_return=_decimal(window["benchmark_return"]),
                        excess=_decimal(window["excess"]),
                        members_used=window["members_used"],
                    )
                    for window in stored["windows"]
                ),
                members=stored["members"],
                members_without_units=stored["members_without_units"],
                members_without_closes=stored["members_without_closes"],
            )
        case Factor.BREADTH:
            return BreadthInputs(
                day=date.fromisoformat(stored["day"]),
                prior_day=date.fromisoformat(stored["prior_day"]),
                members=stored["members"],
                members_counted=stored["members_counted"],
                members_without_history=stored["members_without_history"],
                above_now=stored["above_now"],
                above_then=stored["above_then"],
                level=_decimal(stored["level"]),
                prior=_decimal(stored["prior"]),
                change=_decimal(stored["change"]),
            )
        case Factor.EARNINGS_MOMENTUM:
            return EarningsInputs(
                method=stored["method"],
                members=stored["members"],
                members_counted=stored["members_counted"],
                members_stale=stored["members_stale"],
                members_without_statements=stored["members_without_statements"],
                standalone_used=stored["standalone_used"],
                latest_years=tuple(
                    YearEnd(date.fromisoformat(year["month"]), year["companies"])
                    for year in stored["latest_years"]
                ),
                revenue_now=Decimal(stored["revenue_now"]),
                revenue_prior=Decimal(stored["revenue_prior"]),
                net_profit_now=Decimal(stored["net_profit_now"]),
                net_profit_prior=Decimal(stored["net_profit_prior"]),
                revenue_growth=_decimal(stored["revenue_growth"]),
                profit_growth=_decimal(stored["profit_growth"]),
            )
        case Factor.VALUATION:
            rule = stored["scale_rule"]
            return ValuationInputs(
                method=stored["method"],
                members=stored["members"],
                members_with_units=stored["members_with_units"],
                members_excluded=stored["members_excluded"],
                set_size=stored["set_size"],
                months=stored["months"],
                first_month=_day(stored["first_month"]),
                last_month=_day(stored["last_month"]),
                net_profit_now=_decimal(stored["net_profit_now"]),
                market_cap_now=_decimal(stored["market_cap_now"]),
                earnings_yield_now=_decimal(stored["earnings_yield_now"]),
                center=_decimal(stored["center"]),
                scale=_decimal(stored["scale"]),
                scale_rule=None if rule is None else ScaleRule(rule),
                series=tuple(
                    MonthlyYield(date.fromisoformat(month), Decimal(value))
                    for month, value in stored["series"]
                ),
            )
        case unbuilt:
            raise ValueError(f"no stored inputs shape for {unbuilt}")
