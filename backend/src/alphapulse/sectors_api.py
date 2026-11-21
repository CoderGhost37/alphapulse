"""What Research → Sectors reads and changes for scoring: the official series that measures each
sector's real activity, the activity acceleration it gives (funnel factor 2), the factor
weights, the research runs that snapshot every built factor with Z-scores and a composite, the
settings that turn a run's composites into target sector weights, and each sector's companies
compared within it.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictInt,
    StringConstraints,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.companies import scores
from alphapulse.companies.metrics import MetricDirection, MetricUnit
from alphapulse.companies.sets import NOT_AVAILABLE, MetricTier
from alphapulse.http_body import problems
from alphapulse.models import Instrument
from alphapulse.models.enums import (
    Factor,
    FactorRunStatus,
    MacroFrequency,
    ScaleRule,
    SectorStage,
    ValueStatus,
    ZKind,
)
from alphapulse.scoring import activity, allocation, runs
from alphapulse.scoring.activity import (
    ActivityError,
    ActivityStatus,
    InvalidChangeError,
    NotFoundError,
)
from alphapulse.scoring.allocation import (
    AllocationMode,
    Bound,
    InvalidAllocationError,
    Selection,
)
from alphapulse.scoring.factors import (
    FACTORS,
    ActivityInputs,
    BreadthInputs,
    EarningsInputs,
    Inputs,
    RawUnit,
    RelativeStrengthInputs,
    TailwindInputs,
    ValuationInputs,
)
from alphapulse.scoring.runs import InvalidWeightsError, RunNotFoundError, TakeOutcome
from alphapulse.screen import funnel
from alphapulse.screen_api import NoCandidateOut, no_candidate_out
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/sectors", tags=["sectors"])

# Percent or percentage points, sent as text, never a float.
Rate = Annotated[Decimal, PlainSerializer(lambda value: f"{value:f}", return_type=str)]


class ActivitySeriesOut(BaseModel):
    id: int
    code: str
    name: str
    unit: str
    frequency: MacroFrequency
    year_start_month: int = Field(description="The month the series' years start in.")

    @classmethod
    def of(cls, series: activity.SeriesRef) -> "ActivitySeriesOut":
        return cls(
            id=series.id,
            code=series.code,
            name=series.name,
            unit=series.unit,
            frequency=series.frequency,
            year_start_month=series.year_start_month,
        )


class ChoiceOut(BaseModel):
    series: ActivitySeriesOut
    reason: str
    updated_at: IstDatetime


class SuggestionOut(BaseModel):
    series_code: str
    reason: str
    series: ActivitySeriesOut | None = Field(
        description="The suggested series as stored, or null until its job has stored it."
    )


class GrowthTermOut(BaseModel):
    period: date = Field(description="The first day of the period.")
    value: Rate
    year_ago: date = Field(description="The first day of the same period a year earlier.")
    year_ago_value: Rate
    growth: Rate = Field(description="Percent on a year earlier, rounded to 4 places here.")


class SectorActivityOut(BaseModel):
    sector_code: str
    sector_name: str
    choice: ChoiceOut | None = Field(description="The series Kushagra chose, or null for none.")
    suggestion: SuggestionOut | None = Field(
        description="A starting point from the funnel plan. Nothing is set until it is chosen."
    )
    status: ActivityStatus = Field(
        description="measured; no_series: none is chosen; not_enough_data: the series lacks a "
        "value the 12-month window needs; stale: the values are shown, but the newest period "
        "is too old to score, as when MOSPI stops a series."
    )
    detail: str | None = Field(description="Why there is no value, or why it is stale.")
    latest_period: date | None = Field(description="The newest period known, if any.")
    recent_periods: int = Field(description="How many of the terms make the 3-month window.")
    recent_growth: Rate | None = Field(description="Average growth over 3 months, in percent.")
    trailing_growth: Rate | None = Field(description="Average growth over 12 months, in percent.")
    acceleration: Rate | None = Field(
        description="Recent minus trailing growth, in percentage points."
    )
    terms: list[GrowthTermOut] = Field(description="Every growth in the 12 months, newest first.")


class ActivityOut(BaseModel):
    as_of: IstDatetime = Field(description="Values are those known at this moment.")
    sectors: list[SectorActivityOut] = Field(description="Every sector, in the funnel's order.")


class ActivitySeriesList(BaseModel):
    series: list[ActivitySeriesOut] = Field(
        description="Every stored series a sector can measure its activity with, by name."
    )


class ChoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_id: int
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\x00-\x1f\x7f]*$"
        ),
    ]


_STATUS = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidChangeError: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


def _refused(error: ActivityError) -> HTTPException:
    code = next(_STATUS[kind] for kind in type(error).__mro__ if kind in _STATUS)
    return HTTPException(code, str(error))


def _sector_out(found: activity.SectorActivity) -> SectorActivityOut:
    measured = found.measure
    return SectorActivityOut(
        sector_code=found.sector_code,
        sector_name=found.sector_name,
        choice=None
        if found.choice is None
        else ChoiceOut(
            series=ActivitySeriesOut.of(found.choice.series),
            reason=found.choice.reason,
            updated_at=found.choice.updated_at,
        ),
        suggestion=None
        if found.suggestion is None
        else SuggestionOut(
            series_code=found.suggestion.series_code,
            reason=found.suggestion.reason,
            series=None
            if found.suggested_series is None
            else ActivitySeriesOut.of(found.suggested_series),
        ),
        status=measured.status,
        detail=measured.detail,
        latest_period=measured.latest_period,
        recent_periods=measured.recent_periods,
        recent_growth=measured.recent_growth,
        trailing_growth=measured.trailing_growth,
        acceleration=measured.acceleration,
        terms=[
            GrowthTermOut(
                period=term.period,
                value=term.value,
                year_ago=term.year_ago,
                year_ago_value=term.year_ago_value,
                growth=activity.rounded(term.growth),
            )
            for term in measured.terms
        ],
    )


def _activity(db: Db, now: Now) -> ActivityOut:
    return ActivityOut(
        as_of=now, sectors=[_sector_out(found) for found in activity.activity(db, as_of=now)]
    )


@router.get("/activity")
def get_activity(db: Db, now: Now) -> ActivityOut:
    """Activity acceleration per sector: average growth on a year earlier over the latest 3
    months minus that over the latest 12, from the series chosen for the sector.
    """
    return _activity(db, now)


@router.get("/activity/series")
def list_activity_series(db: Db) -> ActivitySeriesList:
    return ActivitySeriesList(
        series=[ActivitySeriesOut.of(series) for series in activity.activity_series(db)]
    )


@router.put("/{sector_code}/activity-series", responses=problems(404, 422))
def set_activity_series(sector_code: str, body: ChoiceIn, db: Db, now: Now) -> ActivityOut:
    """Choose the series that measures this sector's activity, with the reason. The same
    values again change nothing.
    """
    try:
        activity.set_series(db, sector_code, body.series_id, body.reason, now=now)
    except ActivityError as error:
        raise _refused(error) from None
    db.commit()
    return _activity(db, now)


@router.delete("/{sector_code}/activity-series", responses=problems(404))
def remove_activity_series(sector_code: str, db: Db, now: Now) -> ActivityOut:
    """The sector no longer measures its activity, so it skips this factor."""
    try:
        activity.remove_series(db, sector_code, now=now)
    except ActivityError as error:
        raise _refused(error) from None
    db.commit()
    return _activity(db, now)


class FactorWeightOut(BaseModel):
    factor: Factor
    name: str
    built: bool = Field(description="False until the factor is built; its weight applies then.")
    weight: Rate = Field(description="From 0 to 10. A factor weighted 0 is off.")


class FactorWeightsOut(BaseModel):
    factors: list[FactorWeightOut] = Field(description="All seven factors, in plan order.")


class FactorWeightsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weights: dict[Factor, Annotated[str, StringConstraints(max_length=10)]] = Field(
        description="A weight for every factor, from 0 to 10 with at most 2 decimal places, "
        "as text. At least one built factor must weigh more than 0."
    )


class ResearchRunSummaryOut(BaseModel):
    id: int
    taken_at: IstDatetime = Field(description="Every value is as known at this moment.")
    by_schedule: bool = Field(description="True when the monthly job took it.")
    method: str = Field(description="The scoring rules the numbers came from.")
    factors_total: int
    factors_built: int
    factors_scored: int = Field(description="Built factors that had a Z across sectors.")
    factors_weighted: int = Field(
        description="Scored factors with a weight above 0. A sector with a Z for fewer of "
        "them is partial."
    )
    sectors_partial: int


class RunFactorOut(BaseModel):
    factor: Factor
    name: str
    raw_unit: RawUnit = Field(description="How the raw values read.")
    built: bool
    weight: Rate = Field(description="The weight this run used.")
    previous_weight: Rate | None = Field(description="The compared run's weight, if any.")
    status: FactorRunStatus
    z_kind: ZKind
    scale_rule: ScaleRule | None = Field(
        description="mad: 1.4826 x the median absolute deviation; mean_ad: 1.253314 x the mean "
        "absolute deviation, used when the median one is 0; per_sector: each sector's own "
        "history gives its scale, by the rule its inputs name."
    )
    values_count: int = Field(description="Sectors with a usable value.")


class TailwindTermOut(BaseModel):
    theme_id: int
    title: str = Field(description="The theme's title when the run was taken.")
    counted_strength: Rate
    exposure: int
    contribution: Rate


class TailwindInputsOut(BaseModel):
    kind: Literal["macro_tailwind"]
    terms: list[TailwindTermOut] = Field(description="Largest effect first.")


class SnapshotSeriesOut(BaseModel):
    id: int
    code: str
    name: str
    unit: str
    frequency: MacroFrequency
    year_start_month: int = Field(description="The month the series' years start in.")


class ActivityInputsOut(BaseModel):
    kind: Literal["activity_acceleration"]
    activity_status: ActivityStatus
    series: SnapshotSeriesOut | None
    latest_period: date | None
    recent_periods: int
    recent_growth: Rate | None
    trailing_growth: Rate | None
    terms: list[GrowthTermOut] = Field(description="Newest first.")


class RelativeWindowOut(BaseModel):
    months: int
    start: date = Field(description="The day asked for the window's start.")
    end: date = Field(description="The day asked for its end, a month before the run.")
    benchmark_start: date | None = Field(
        description="The Nifty 500 session whose close stood for the start, if any."
    )
    benchmark_end: date | None
    sector_return: Rate | None = Field(description="Percent, 4 places.")
    benchmark_return: Rate | None = Field(description="Percent, 4 places.")
    excess: Rate | None = Field(
        description="Sector minus benchmark, in percentage points, 4 places."
    )
    members_used: int = Field(description="Members with units and a close at both ends.")


class RelativeStrengthInputsOut(BaseModel):
    kind: Literal["relative_strength"]
    cap_list_period_end: date | None = Field(
        description="The last day of the six months whose average caps weighted the members."
    )
    windows: list[RelativeWindowOut] = Field(description="6 months, then 12.")
    members: int
    members_without_units: int = Field(
        description="Not on the AMFI list in use, or without a bar in its six months."
    )
    members_without_closes: int = Field(
        description="With units, but no close within 7 days up to one of the days asked."
    )


class BreadthInputsOut(BaseModel):
    kind: Literal["breadth"]
    day: date = Field(description="The run's IST date.")
    prior_day: date = Field(description="A month before it.")
    members: int
    members_counted: int = Field(
        description="With a close within 7 days up to both days and 200 daily closes up to each."
    )
    members_without_history: int = Field(description="Members not counted.")
    above_now: int = Field(description="Counted members above their 200-day average on day.")
    above_then: int = Field(description="Counted members above it on prior_day.")
    level: Rate | None = Field(description="Percent of the members counted, 4 places.")
    prior: Rate | None = Field(description="Percent, 4 places.")
    change: Rate | None = Field(description="level minus prior, in percentage points, 4 places.")


class YearEndOut(BaseModel):
    month: date = Field(description="The first day of the month the latest years end in.")
    companies: int


class EarningsInputsOut(BaseModel):
    kind: Literal["earnings_momentum"]
    method: str = Field(
        description="`annual/1`: each member's latest yearly statement against the year before."
    )
    members: int
    members_counted: int = Field(
        description=(
            "With revenue and net profit on one basis, consolidated first, for a latest year "
            "ending within 18 months and the year before it."
        )
    )
    members_stale: int = Field(description="With both years, but a latest year ending earlier.")
    members_without_statements: int = Field(
        description="Without revenue and net profit for both years on either basis."
    )
    standalone_used: int = Field(description="Counted members read from standalone accounts.")
    latest_years: list[YearEndOut] = Field(
        description="The counted members' latest years by the month they end, newest first."
    )
    revenue_now: Rate = Field(description="Crore, summed over the counted members.")
    revenue_prior: Rate
    net_profit_now: Rate
    net_profit_prior: Rate
    revenue_growth: Rate | None = Field(description="Percent, 4 places.")
    profit_growth: Rate | None = Field(
        description="Percent, 4 places. None when net profit for the year before sums to 0 or less."
    )


class MonthlyYieldOut(BaseModel):
    month_end: date = Field(
        description="The month end asked; a close is the latest bar up to 7 days before it."
    )
    earnings_yield: Rate = Field(description="Percent, 4 places.")


class ValuationInputsOut(BaseModel):
    kind: Literal["valuation"]
    method: str = Field(
        description="`ey-own-history/1`: monthly earnings yield against the history the stored "
        "yearly statements reach, not yet 10 years."
    )
    members: int
    members_with_units: int = Field(
        description="On the AMFI list in use with a bar in its six months."
    )
    members_excluded: int = Field(
        description="With units, but without a close or a known net profit at some month end "
        "of the window."
    )
    set_size: int = Field(
        description="Members with a close and a known net profit at every month end of the "
        "window, the same at each."
    )
    months: int = Field(description="Month ends in the window, the last included.")
    first_month: date | None
    last_month: date | None
    net_profit_now: Rate | None = Field(
        description="Crore, the set's yearly net profit known at the last month end, summed."
    )
    market_cap_now: Rate | None = Field(
        description="Crore, 2 places: units x close at the last month end, summed."
    )
    earnings_yield_now: Rate | None = Field(description="Percent, 4 places.")
    center: Rate | None = Field(
        description="The median earnings yield of the months before the last."
    )
    scale: Rate | None
    scale_rule: ScaleRule | None = Field(description="How this sector's own scale was found.")
    series: list[MonthlyYieldOut] = Field(description="Newest first.")


InputsOut = (
    TailwindInputsOut
    | ActivityInputsOut
    | RelativeStrengthInputsOut
    | BreadthInputsOut
    | EarningsInputsOut
    | ValuationInputsOut
)
FactorInputsOut = Annotated[InputsOut, Field(discriminator="kind")]


class FactorValueOut(BaseModel):
    factor: Factor
    status: ValueStatus
    detail: str | None = Field(description="Why the value has no Z, when it has none.")
    raw: Rate | None
    center: Rate | None = Field(description="The median the Z was measured from.")
    scale: Rate | None
    z: Rate | None = Field(description="(raw - center) / scale, clipped at ±3, 4 places.")
    clipped_from: Rate | None = Field(description="The Z before the clip, when it was clipped.")
    contribution: Rate | None = Field(
        description="weight x Z / the sector's weight used, 4 places."
    )
    previous_raw: Rate | None
    previous_z: Rate | None
    z_change: Rate | None
    inputs: FactorInputsOut = Field(description="What the raw value was made of, as it stood.")


class TrendOut(BaseModel):
    value: Rate | None = Field(description="This run's composite less the base run's, 4 places.")
    detail: str | None = Field(description="Why there is no value, when there is none.")


class StageOut(BaseModel):
    value: SectorStage | None = Field(
        description="not_started, starting, just_started, underway or fading, or null when the "
        "sector has too few weeks or the run was taken before stages were built."
    )
    detail: str | None = Field(description="Why there is no stage, when there is none.")
    week: date | None = Field(
        description="The Friday the stage is read at: the latest on or before the run's IST "
        "date. Null for a run taken before stages were built."
    )
    rs_trend: Rate | None = Field(
        description="RS (the sector index over the Nifty 500) over its mean across the 26 weeks "
        "ending that week, 4 places. Above 1: outperforming."
    )
    rs_trend_before: Rate | None = Field(description="The RS trend 4 weeks before, 4 places.")
    rs_momentum: Rate | None = Field(
        description="rs_trend minus rs_trend_before. Above 0: improving."
    )
    weeks_above: int | None = Field(
        description="Consecutive weeks ending that week with an RS trend above 1, at most 52."
    )


class SectorScoreOut(BaseModel):
    sector_code: str
    sector_name: str
    composite: Rate | None = Field(description="Exactly the sum of the contributions.")
    weight_used: Rate
    factors_used: int
    partial: bool = Field(description="Lacks a Z for a factor this run weighed for others.")
    previous_composite: Rate | None
    composite_change: Rate | None
    trend_1m: TrendOut = Field(description="The change in composite since the 1-month base.")
    trend_3m: TrendOut = Field(description="The change in composite since the 3-month base.")
    stage: StageOut = Field(description="Whether the sector's move has started, as of the run.")
    early: bool = Field(
        description="Starting or just started, and activity acceleration or earnings momentum "
        "has a Z above 0 in this run."
    )
    values: list[FactorValueOut] = Field(description="One per built factor, in plan order.")


class RunRefOut(BaseModel):
    id: int
    taken_at: IstDatetime


class TrendBaseOut(BaseModel):
    months: int
    run: RunRefOut | None = Field(
        description="The newest run taken by the end of the IST day this many months before "
        "the run, the day clamped to a shorter month's end, if any."
    )
    detail: str | None = Field(
        description="Why no sector has a trend against it: no such run, or the runs differ in "
        "scoring rules, reader methods, factors or weights, so their composites are not like "
        "for like."
    )


class AllocationSettingsOut(BaseModel):
    model_config = ConfigDict(validate_by_name=True)

    mode: AllocationMode = Field(
        description="concentrated: the top N sectors and early ones, each capped; "
        "benchmark_tilt: every sector, its Nifty 500 weight tilted by its composite."
    )
    top_n: int = Field(description="Concentrated: how many sectors by composite, 1 to 24.")
    lam: Rate = Field(
        alias="lambda", description="lambda in exp(lambda * z), 0 to 2 with 2 places."
    )
    sector_cap: int = Field(description="Concentrated: the most any sector holds, percent.")
    tilt_low: Rate = Field(description="Benchmark tilt: the least weight, times the benchmark.")
    tilt_high: Rate = Field(description="Benchmark tilt: the most weight, times the benchmark.")


class AllocationSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: AllocationMode
    top_n: StrictInt = Field(description="A whole number from 1 to 24.")
    lam: Annotated[str, StringConstraints(max_length=10)] = Field(
        alias="lambda", description="From 0 to 2 with at most 2 decimal places, as text."
    )
    sector_cap: StrictInt = Field(description="A whole percent from 5 to 100.")


class AllocationRowOut(BaseModel):
    sector_code: str
    sector_name: str
    composite: Rate | None = Field(description="The run's composite: the z in exp(lambda * z).")
    exp_term: Rate = Field(description="exp(lambda * z), 4 places. z is 0 without a composite.")
    benchmark_weight: Rate | None = Field(
        description="Benchmark tilt: the sector's percent of the Nifty 500's market cap on the "
        "run's date, 4 places. Null in concentrated mode."
    )
    weight: Rate = Field(
        description="Percent, 2 places, rounded by largest remainder so the rows and "
        "unallocated sum to exactly 100.00."
    )
    bound: Bound | None = Field(
        description="high: held at the sector cap or twice the benchmark; low: held at half "
        "the benchmark."
    )
    selected_as: Selection | None = Field(
        description="Concentrated: in the top N, early with a composite above 0, or both."
    )
    detail: str | None = Field(description="A note on the row, such as no composite.")
    no_candidate: NoCandidateOut | None = Field(
        description="Set when the screen shortlists no name in the sector. Concentrated gives "
        "it no weight and the other selected sectors share it; benchmark tilt keeps its weight."
    )


class AllocationOut(BaseModel):
    settings: AllocationSettingsOut = Field(description="The settings in force when read.")
    rows: list[AllocationRowOut] = Field(
        description="Largest weight first, then selected sectors that cannot field a candidate."
    )
    unallocated: Rate = Field(
        description="Percent left as cash when the selected sectors at the cap fall short of 100."
    )
    detail: str | None = Field(description="Why no sector has weight, when none has.")


class ResearchRunOut(BaseModel):
    run: ResearchRunSummaryOut
    against: ResearchRunSummaryOut | None = Field(description="The run compared with, if any.")
    weights_changed: bool = Field(
        description="The compared run used other weights, so composites are not like for like."
    )
    trend_base_1m: TrendBaseOut
    trend_base_3m: TrendBaseOut
    factors: list[RunFactorOut] = Field(description="All seven factors, in plan order.")
    sectors: list[SectorScoreOut] = Field(description="Every sector, in the funnel's order.")
    allocation: AllocationOut = Field(
        description="Target sector weights from these composites under the allocation "
        "settings in force when read. Computed, never stored."
    )


class ResearchRunTakeOut(BaseModel):
    outcome: TakeOutcome = Field(
        description="taken; unchanged: nothing changed since the latest run, which is returned."
    )
    result: ResearchRunOut = Field(description="The run, compared with the one before it.")


class ResearchRunList(BaseModel):
    runs: list[ResearchRunSummaryOut] = Field(description="Newest first.")


def _weights_out(weights: runs.FactorWeights) -> FactorWeightsOut:
    return FactorWeightsOut(
        factors=[
            FactorWeightOut(
                factor=definition.factor,
                name=definition.name,
                built=definition.read is not None,
                weight=weights.by_factor[definition.factor],
            )
            for definition in FACTORS
        ]
    )


def _summary_out(summary: runs.RunSummary) -> ResearchRunSummaryOut:
    return ResearchRunSummaryOut(
        id=summary.id,
        taken_at=summary.taken_at,
        by_schedule=summary.by_schedule,
        method=summary.method,
        factors_total=summary.factors_total,
        factors_built=summary.factors_built,
        factors_scored=summary.factors_scored,
        factors_weighted=summary.factors_weighted,
        sectors_partial=summary.sectors_partial,
    )


def _inputs_out(inputs: Inputs) -> InputsOut:
    match inputs:
        case TailwindInputs():
            return TailwindInputsOut(
                kind="macro_tailwind",
                terms=[
                    TailwindTermOut(
                        theme_id=term.theme_id,
                        title=term.title,
                        counted_strength=term.counted_strength,
                        exposure=term.exposure,
                        contribution=term.contribution,
                    )
                    for term in inputs.terms
                ],
            )
        case ActivityInputs():
            series = inputs.series
            return ActivityInputsOut(
                kind="activity_acceleration",
                activity_status=inputs.activity_status,
                series=None
                if series is None
                else SnapshotSeriesOut(
                    id=series.id,
                    code=series.code,
                    name=series.name,
                    unit=series.unit,
                    frequency=series.frequency,
                    year_start_month=series.year_start_month,
                ),
                latest_period=inputs.latest_period,
                recent_periods=inputs.recent_periods,
                recent_growth=inputs.recent_growth,
                trailing_growth=inputs.trailing_growth,
                terms=[
                    GrowthTermOut(
                        period=term.period,
                        value=term.value,
                        year_ago=term.year_ago,
                        year_ago_value=term.year_ago_value,
                        growth=term.growth,
                    )
                    for term in inputs.terms
                ],
            )
        case RelativeStrengthInputs():
            return RelativeStrengthInputsOut(
                kind="relative_strength",
                cap_list_period_end=inputs.cap_list_period_end,
                windows=[
                    RelativeWindowOut(
                        months=window.months,
                        start=window.start,
                        end=window.end,
                        benchmark_start=window.benchmark_start,
                        benchmark_end=window.benchmark_end,
                        sector_return=window.sector_return,
                        benchmark_return=window.benchmark_return,
                        excess=window.excess,
                        members_used=window.members_used,
                    )
                    for window in inputs.windows
                ],
                members=inputs.members,
                members_without_units=inputs.members_without_units,
                members_without_closes=inputs.members_without_closes,
            )
        case BreadthInputs():
            return BreadthInputsOut(
                kind="breadth",
                day=inputs.day,
                prior_day=inputs.prior_day,
                members=inputs.members,
                members_counted=inputs.members_counted,
                members_without_history=inputs.members_without_history,
                above_now=inputs.above_now,
                above_then=inputs.above_then,
                level=inputs.level,
                prior=inputs.prior,
                change=inputs.change,
            )
        case EarningsInputs():
            return EarningsInputsOut(
                kind="earnings_momentum",
                method=inputs.method,
                members=inputs.members,
                members_counted=inputs.members_counted,
                members_stale=inputs.members_stale,
                members_without_statements=inputs.members_without_statements,
                standalone_used=inputs.standalone_used,
                latest_years=[
                    YearEndOut(month=year.month, companies=year.companies)
                    for year in inputs.latest_years
                ],
                revenue_now=inputs.revenue_now,
                revenue_prior=inputs.revenue_prior,
                net_profit_now=inputs.net_profit_now,
                net_profit_prior=inputs.net_profit_prior,
                revenue_growth=inputs.revenue_growth,
                profit_growth=inputs.profit_growth,
            )
        case ValuationInputs():
            return ValuationInputsOut(
                kind="valuation",
                method=inputs.method,
                members=inputs.members,
                members_with_units=inputs.members_with_units,
                members_excluded=inputs.members_excluded,
                set_size=inputs.set_size,
                months=inputs.months,
                first_month=inputs.first_month,
                last_month=inputs.last_month,
                net_profit_now=inputs.net_profit_now,
                market_cap_now=inputs.market_cap_now,
                earnings_yield_now=inputs.earnings_yield_now,
                center=inputs.center,
                scale=inputs.scale,
                scale_rule=inputs.scale_rule,
                series=[
                    MonthlyYieldOut(month_end=month.month_end, earnings_yield=month.earnings_yield)
                    for month in inputs.series
                ],
            )


def _value_out(found: runs.ValueView) -> FactorValueOut:
    return FactorValueOut(
        factor=found.factor,
        status=found.status,
        detail=found.detail,
        raw=found.raw,
        center=found.center,
        scale=found.scale,
        z=found.z,
        clipped_from=found.clipped_from,
        contribution=found.contribution,
        previous_raw=found.previous_raw,
        previous_z=found.previous_z,
        z_change=found.z_change,
        inputs=_inputs_out(found.inputs),
    )


def _trend_base_out(base: runs.TrendBase) -> TrendBaseOut:
    return TrendBaseOut(
        months=base.months,
        run=None if base.run is None else RunRefOut(id=base.run.id, taken_at=base.run.taken_at),
        detail=base.detail,
    )


def _stage_out(found: runs.StageView) -> StageOut:
    return StageOut(
        value=found.value,
        detail=found.detail,
        week=found.week,
        rs_trend=found.rs_trend,
        rs_trend_before=found.rs_trend_before,
        rs_momentum=found.rs_momentum,
        weeks_above=found.weeks_above,
    )


def _trend_out(trend: runs.Trend) -> TrendOut:
    return TrendOut(value=trend.value, detail=trend.detail)


def _settings_out(settings: allocation.AllocationSettings) -> AllocationSettingsOut:
    return AllocationSettingsOut(
        mode=settings.mode,
        top_n=settings.top_n,
        lam=settings.lam,
        sector_cap=settings.sector_cap,
        tilt_low=allocation.TILT_LOW,
        tilt_high=allocation.TILT_HIGH,
    )


def _allocation_out(found: allocation.Allocation) -> AllocationOut:
    return AllocationOut(
        settings=_settings_out(found.settings),
        rows=[
            AllocationRowOut(
                sector_code=row.sector_code,
                sector_name=row.sector_name,
                composite=row.composite,
                exp_term=row.exp_term,
                benchmark_weight=row.benchmark_weight,
                weight=row.weight,
                bound=row.bound,
                selected_as=row.selected_as,
                detail=row.detail,
                no_candidate=no_candidate_out(row.no_candidate),
            )
            for row in found.rows
        ],
        unallocated=found.unallocated,
        detail=found.detail,
    )


def _run_out(db: Session, view: runs.RunView) -> ResearchRunOut:
    weights = funnel.screen_run(db, view.summary.id).weights
    return ResearchRunOut(
        run=_summary_out(view.summary),
        against=None if view.against is None else _summary_out(view.against),
        weights_changed=view.weights_changed,
        trend_base_1m=_trend_base_out(view.trend_base_1m),
        trend_base_3m=_trend_base_out(view.trend_base_3m),
        factors=[
            RunFactorOut(
                factor=factor.factor,
                name=factor.name,
                raw_unit=factor.raw_unit,
                built=factor.status != FactorRunStatus.NOT_BUILT,
                weight=factor.weight,
                previous_weight=factor.previous_weight,
                status=factor.status,
                z_kind=factor.z_kind,
                scale_rule=factor.scale_rule,
                values_count=factor.values_count,
            )
            for factor in view.factors
        ],
        sectors=[
            SectorScoreOut(
                sector_code=found.sector_code,
                sector_name=found.sector_name,
                composite=found.composite,
                weight_used=found.weight_used,
                factors_used=found.factors_used,
                partial=found.partial,
                previous_composite=found.previous_composite,
                composite_change=found.composite_change,
                trend_1m=_trend_out(found.trend_1m),
                trend_3m=_trend_out(found.trend_3m),
                stage=_stage_out(found.stage),
                early=found.early,
                values=[_value_out(value) for value in found.values],
            )
            for found in view.sectors
        ],
        allocation=_allocation_out(weights),
    )


@router.get("/factor-weights")
def get_factor_weights(db: Db) -> FactorWeightsOut:
    return _weights_out(runs.factor_weights(db))


@router.put("/factor-weights", responses=problems(422))
def set_factor_weights(body: FactorWeightsIn, db: Db, now: Now) -> FactorWeightsOut:
    """Replace the weights the next run uses. Runs already taken keep theirs. The same weights
    again change nothing.
    """
    try:
        weights = runs.FactorWeights.parse({key.value: text for key, text in body.weights.items()})
    except InvalidWeightsError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    runs.set_factor_weights(db, weights, now=now)
    db.commit()
    return _weights_out(weights)


@router.post("/runs", status_code=status.HTTP_201_CREATED)
def take_research_run(db: Db, now: Now, response: Response) -> ResearchRunTakeOut:
    """Snapshot every built factor for every sector now. When nothing changed since the latest
    run, that run is returned with 200 and nothing is written.
    """
    taken = runs.take_run(db, now=now)
    db.commit()
    if taken.outcome == TakeOutcome.UNCHANGED:
        response.status_code = status.HTTP_200_OK
    against = runs.previous_run_id(db, taken.run_id)
    return ResearchRunTakeOut(
        outcome=taken.outcome,
        result=_run_out(db, runs.run_view(db, taken.run_id, against=against)),
    )


@router.get("/runs")
def list_research_runs(db: Db) -> ResearchRunList:
    return ResearchRunList(runs=[_summary_out(summary) for summary in runs.runs(db)])


@router.get("/runs/{run_id}", responses=problems(404))
def get_research_run(
    run_id: int,
    db: Db,
    against: Annotated[int | None, Query(description="A run to compare with.")] = None,
) -> ResearchRunOut:
    """A stored run as it was taken, compared with another run when asked."""
    try:
        view = runs.run_view(db, run_id, against=against)
    except RunNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    return _run_out(db, view)


@router.get("/allocation")
def get_allocation(db: Db) -> AllocationSettingsOut:
    return _settings_out(allocation.allocation_settings(db))


@router.put("/allocation", responses=problems(422))
def set_allocation(body: AllocationSettingsIn, db: Db, now: Now) -> AllocationSettingsOut:
    """Replace the settings that turn a run's composites into sector weights. Every run shows
    weights under the settings in force when it is read. The same settings again change nothing.
    """
    try:
        settings = allocation.AllocationSettings.parse(
            mode=body.mode, top_n=body.top_n, lam=body.lam, sector_cap=body.sector_cap
        )
    except InvalidAllocationError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    allocation.set_allocation_settings(db, settings, now=now)
    db.commit()
    return _settings_out(settings)


class CompanyMetricOut(BaseModel):
    raw: Rate | None = Field(description="In the metric's unit, 4 places; null when missing.")
    z: Rate | None = Field(description="Within the sector, signed so that higher is better.")
    reason: str | None = Field(description="Why the value or its Z is missing.")
    note: str | None = Field(
        description="How the value was adjusted, such as EPS for a bonus issue or split."
    )


class SetMetricOut(BaseModel):
    id: str
    label: str
    tier: MetricTier = Field(description="A: computed from statements. B: needs documents.")
    weight: Rate
    min_years: int = Field(description="Years of yearly statements a company needs.")
    source: str = Field(description="Where the set's choice of this metric comes from.")
    unit: MetricUnit | None = Field(description="Null for a Tier B KPI.")
    direction: MetricDirection | None = Field(description="Null for a Tier B KPI.")
    formula: str | None
    stand_in: str | None = Field(
        description="The usual measure this one stands in for, and why, or null."
    )
    not_available: str | None = Field(description="Why a Tier B KPI has no values yet.")
    with_value: int = Field(description="Companies in the sector with a value.")
    z_status: FactorRunStatus | None = Field(description="Null for a Tier B KPI.")
    center: Rate | None
    scale: Rate | None


class SectorCompanyOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    composite: Rate | None
    partial: bool = Field(
        description="Lacks a Z for a weighed metric that other companies have one for."
    )
    metrics_used: int
    rank: int | None = Field(description="By composite, 1 the highest. Null without one.")
    metrics: dict[str, CompanyMetricOut] = Field(description="By metric id, Tier A only.")


class SectorCompaniesOut(BaseModel):
    sector_code: str
    sector_name: str
    as_of: IstDatetime
    set_file: str = Field(description="The metric set file the sector uses.")
    metrics: list[SetMetricOut]
    companies: list[SectorCompanyOut] = Field(
        description="Ranked first, then those without a composite by symbol."
    )


def _set_metric_out(found: scores.MetricSpread) -> SetMetricOut:
    entry, metric, spread = found.entry, found.entry.metric, found.spread
    return SetMetricOut(
        id=entry.id,
        label=entry.label,
        tier=entry.tier,
        weight=entry.weight,
        min_years=entry.min_years,
        source=entry.source,
        unit=metric.unit if metric else None,
        direction=metric.direction if metric else None,
        formula=metric.formula if metric else None,
        stand_in=metric.stand_in if metric else None,
        not_available=None if metric else NOT_AVAILABLE,
        with_value=found.with_value,
        z_status=spread.status if spread else None,
        center=spread.center if spread else None,
        scale=spread.scale if spread else None,
    )


@router.get("/{sector_code}/companies", responses=problems(404))
def get_sector_companies(
    sector_code: str,
    db: Db,
    now: Now,
    as_of: Annotated[
        AwareDatetime | None, Query(description="The moment to read at; now when left out.")
    ] = None,
) -> SectorCompaniesOut:
    """The sector's Nifty 500 members compared within the sector on its metric set, computed
    when read from the statements known at `as_of`.
    """
    try:
        found = scores.sector_companies(db, sector_code, as_of or now)
    except scores.UnknownSectorError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    isins = {
        instrument_id: isin
        for instrument_id, isin in db.execute(
            select(Instrument.id, Instrument.isin).where(
                Instrument.id.in_([company.instrument_id for company in found.companies])
            )
        )
    }
    return SectorCompaniesOut(
        sector_code=found.sector_code,
        sector_name=found.sector_name,
        as_of=found.at,
        set_file=found.metric_set.file,
        metrics=[_set_metric_out(spread) for spread in found.metrics],
        companies=[
            SectorCompanyOut(
                isin=isins[company.instrument_id],
                symbol=company.symbol,
                name=company.name,
                composite=company.composite,
                partial=company.partial,
                metrics_used=company.metrics_used,
                rank=company.rank,
                metrics={
                    metric_id: CompanyMetricOut(
                        raw=score.raw, z=score.z, reason=score.reason, note=score.note
                    )
                    for metric_id, score in company.scores.items()
                },
            )
            for company in found.companies
        ],
    )
