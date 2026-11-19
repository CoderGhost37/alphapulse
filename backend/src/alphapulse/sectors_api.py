"""What Research → Sectors reads and changes for scoring: the official series that measures each
sector's real activity, and the activity acceleration it gives (funnel factor 2).
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints

from alphapulse.http_body import problems
from alphapulse.models.enums import MacroFrequency
from alphapulse.scoring import activity
from alphapulse.scoring.activity import (
    ActivityError,
    ActivityStatus,
    InvalidChangeError,
    NotFoundError,
)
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
