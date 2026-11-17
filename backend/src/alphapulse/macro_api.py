"""What the UI reads about macro series: the catalogue with each series' latest value, and a
series' observations as known at any moment, every value traced to the response it came from.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, PlainSerializer
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from alphapulse.fund_api import ArtifactRef
from alphapulse.models import (
    MacroObservation,
    MacroPublication,
    MacroSeries,
    MacroSeriesEdition,
    RawArtifact,
)
from alphapulse.models.enums import MacroFrequency, Source
from alphapulse.system_api import Db, IstDatetime, Now

# A value leaves the API as a plain decimal string, never a float, without Postgres's padding.
MacroValue = Annotated[
    Decimal, PlainSerializer(lambda value: format(value.normalize(), "f"), return_type=str)
]


class LatestPoint(BaseModel):
    period_start: date = Field(description="The first day of the period the value is for.")
    value: MacroValue
    known_from: IstDatetime = Field(description="When AlphaPulse first stored this value.")


class SeriesOut(BaseModel):
    id: int
    source: Source
    code: str = Field(description="The source's own key for the series.")
    name: str
    unit: str
    frequency: MacroFrequency
    year_start_month: int = Field(
        ge=1,
        le=12,
        description="The month the series' years start in: 1 for calendar years, 4 for India's "
        "financial year. Annual and quarterly periods count from it. A year that starts after "
        "January is named by the two calendar years it spans, such as FY 2025-26.",
    )
    geography: str
    periods: int = Field(description="Periods with a value.")
    latest: LatestPoint | None = Field(description="The latest period's current value.")


class ObservationOut(BaseModel):
    period_start: date
    value: MacroValue
    known_from: IstDatetime
    revisions: int = Field(description="Earlier values this period had, as of `as_of`.")
    artifact_id: int


class SeriesEditionOut(BaseModel):
    published_on: date = Field(
        description="The date the source file says it was published, with no time or zone. Not "
        "when AlphaPulse captured it, and not when any one value in it was first released."
    )
    known_from: IstDatetime = Field(
        description="When AlphaPulse captured this edition: the first run that read this file, "
        "or read it again after another one."
    )
    definition: str = Field(
        description="The file's own definition of the series, with its benchmark changes and "
        "estimated months."
    )
    attribution: str = Field(
        description="How to credit the file's publisher. It can run over several lines."
    )
    artifact: ArtifactRef = Field(
        description="The file. Its `fetched_at` is when AlphaPulse first fetched these bytes, "
        "which can be before this capture."
    )


class ObservationSeries(BaseModel):
    series: SeriesOut
    as_of: IstDatetime = Field(description="Values are those known at this moment.")
    points: list[ObservationOut] = Field(description="Oldest period first.")
    artifacts: list[ArtifactRef] = Field(description="Every raw response the points came from.")
    edition: SeriesEditionOut | None = Field(
        description="What the newest file AlphaPulse had captured by `as_of` says about the "
        "series. Null for a source whose files state no publication date, and before the first "
        "file was captured."
    )


router = APIRouter(prefix="/api/macro", tags=["macro"])


def _series_out(db: Db, series: list[MacroSeries]) -> list[SeriesOut]:
    ids = [item.id for item in series]
    periods = dict(
        db.execute(
            select(
                MacroObservation.series_id, func.count(func.distinct(MacroObservation.period_start))
            )
            .where(MacroObservation.series_id.in_(ids))
            .group_by(MacroObservation.series_id)
        ).all()
    )
    ranked = (
        select(
            MacroObservation,
            func.row_number()
            .over(
                partition_by=MacroObservation.series_id,
                order_by=(MacroObservation.period_start.desc(), MacroObservation.known_from.desc()),
            )
            .label("rank"),
        )
        .where(MacroObservation.series_id.in_(ids))
        .subquery()
    )
    newest = aliased(MacroObservation, ranked)
    latest = {row.series_id: row for row in db.scalars(select(newest).where(ranked.c.rank == 1))}
    return [
        SeriesOut(
            id=item.id,
            source=item.source,
            code=item.code,
            name=item.name,
            unit=item.unit,
            frequency=item.frequency,
            year_start_month=item.year_start_month,
            geography=item.geography,
            periods=periods.get(item.id, 0),
            latest=LatestPoint(
                period_start=point.period_start,
                value=point.value,
                known_from=point.known_from,
            )
            if (point := latest.get(item.id))
            else None,
        )
        for item in series
    ]


def _edition(db: Db, series_id: int, moment: datetime) -> SeriesEditionOut | None:
    found = db.execute(
        select(MacroSeriesEdition, MacroPublication.published_on, RawArtifact)
        .select_from(MacroSeriesEdition)
        .join(MacroPublication)
        .join(RawArtifact, RawArtifact.id == MacroPublication.raw_artifact_id)
        .where(MacroSeriesEdition.series_id == series_id, MacroSeriesEdition.known_from <= moment)
        .order_by(MacroSeriesEdition.known_from.desc())
        .limit(1)
    ).one_or_none()
    if found is None:
        return None
    edition, published_on, artifact = found
    return SeriesEditionOut(
        published_on=published_on,
        known_from=edition.known_from,
        definition=edition.definition,
        attribution=edition.attribution,
        artifact=ArtifactRef.of(artifact),
    )


@router.get("/series")
def list_series(
    db: Db,
    source: Source | None = None,
    geography: Annotated[str | None, Query(description="ISO 3166 alpha-3, or WLD.")] = None,
    q: Annotated[str | None, Query(min_length=2, description="Words of the name.")] = None,
) -> list[SeriesOut]:
    statement = select(MacroSeries)
    if source is not None:
        statement = statement.where(MacroSeries.source == source)
    if geography is not None:
        statement = statement.where(MacroSeries.geography == geography.upper())
    if q is not None:
        for word in q.split():
            statement = statement.where(MacroSeries.name.ilike(f"%{word}%"))
    series = list(
        db.scalars(statement.order_by(MacroSeries.source, MacroSeries.name, MacroSeries.geography))
    )
    return _series_out(db, series)


@router.get("/series/{series_id}/observations")
def series_observations(
    series_id: int,
    db: Db,
    now: Now,
    as_of: Annotated[
        datetime | None,
        Query(description="Read values as they were known then. Defaults to now."),
    ] = None,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
) -> ObservationSeries:
    series = db.get(MacroSeries, series_id)
    if series is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no macro series with id {series_id}")
    moment = as_of or now
    if moment.tzinfo is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "as_of needs a time zone")
    statement = (
        select(MacroObservation)
        .where(MacroObservation.series_id == series_id, MacroObservation.known_from <= moment)
        .order_by(MacroObservation.period_start, MacroObservation.known_from)
    )
    if from_date:
        statement = statement.where(MacroObservation.period_start >= from_date)
    if to_date:
        statement = statement.where(MacroObservation.period_start <= to_date)
    by_period: dict[date, list[MacroObservation]] = {}
    for row in db.scalars(statement):
        by_period.setdefault(row.period_start, []).append(row)
    points = [
        ObservationOut(
            period_start=period,
            value=rows[-1].value,
            known_from=rows[-1].known_from,
            revisions=len(rows) - 1,
            artifact_id=rows[-1].raw_artifact_id,
        )
        for period, rows in by_period.items()
    ]
    artifact_ids = {point.artifact_id for point in points}
    artifacts = db.scalars(
        select(RawArtifact).where(RawArtifact.id.in_(artifact_ids)).order_by(RawArtifact.id)
    )
    return ObservationSeries(
        series=_series_out(db, [series])[0],
        as_of=moment,
        points=points,
        artifacts=[ArtifactRef.of(artifact) for artifact in artifacts],
        edition=_edition(db, series_id, moment),
    )
