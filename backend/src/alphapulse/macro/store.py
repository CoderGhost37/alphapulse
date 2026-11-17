"""Writes macro series and their observations, keeping every revision."""

from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.macro.catalogue import SeriesSpec
from alphapulse.macro.parse import Point, SeriesNote
from alphapulse.models import MacroObservation, MacroPublication, MacroSeries, MacroSeriesEdition

# The column's scale. A value is rounded to it before comparing, or a source that sends more
# digits than Postgres keeps would look revised on every fetch.
_SCALE = Decimal("1e-16")


def upsert_series(session: Session, spec: SeriesSpec) -> int:
    values = {
        "source": spec.source,
        "code": spec.code,
        "name": spec.name,
        "unit": spec.unit,
        "frequency": spec.frequency,
        "geography": spec.geography,
        "year_start_month": spec.year_start_month,
    }
    statement = insert(MacroSeries).values(**values)
    return session.execute(
        statement.on_conflict_do_update(
            constraint="uq_macro_series_source_code",
            set_={
                key: statement.excluded[key]
                for key in ("name", "unit", "frequency", "geography", "year_start_month")
            },
        ).returning(MacroSeries.id)
    ).scalar_one()


def latest_values(session: Session, series_id: int) -> dict[date, Decimal]:
    """Each period's value as known now. Rows come oldest first, so the latest one wins."""
    rows = session.execute(
        select(MacroObservation.period_start, MacroObservation.value)
        .where(MacroObservation.series_id == series_id)
        .order_by(MacroObservation.known_from)
    )
    return {period: value for period, value in rows}


def write_points(
    session: Session,
    series_id: int,
    points: Iterable[Point],
    *,
    known_from: datetime,
    artifact_id: int,
) -> int:
    """Add a row for each new or revised period and return how many were added."""
    known = latest_values(session, series_id)
    # A source that repeats a period in one response counts once, with its last value.
    fetched = {point.period_start: point.value.quantize(_SCALE) for point in points}
    rows = [
        {
            "series_id": series_id,
            "period_start": period,
            "known_from": known_from,
            "value": value,
            "raw_artifact_id": artifact_id,
        }
        for period, value in sorted(fetched.items())
        if known.get(period) != value
    ]
    if rows:
        session.execute(insert(MacroObservation), rows)
    return len(rows)


def record_edition(
    session: Session,
    *,
    artifact_id: int,
    known_from: datetime,
    published_on: date,
    notes: Sequence[tuple[SeriesSpec, SeriesNote]],
) -> int:
    """Record the date a stored file says it was published and what it says about each of its
    series. Returns how many series gained an edition.

    The publication belongs to the file's bytes, so it is written once and kept. A series gains
    an edition, captured at `known_from`, only when its latest edition came from another file.
    So rereading the same file adds nothing, and a file that comes back after another one is
    captured again at this run, though its raw artifact was first fetched earlier.
    """
    session.execute(
        insert(MacroPublication)
        .values(raw_artifact_id=artifact_id, published_on=published_on)
        .on_conflict_do_nothing()
    )
    rows = []
    for spec, note in notes:
        series_id = upsert_series(session, spec)
        latest = session.scalar(
            select(MacroSeriesEdition.raw_artifact_id)
            .where(MacroSeriesEdition.series_id == series_id)
            .order_by(MacroSeriesEdition.known_from.desc())
            .limit(1)
        )
        if latest != artifact_id:
            rows.append(
                {
                    "series_id": series_id,
                    "known_from": known_from,
                    "raw_artifact_id": artifact_id,
                    "definition": note.definition,
                    "attribution": note.attribution,
                }
            )
    if rows:
        session.execute(insert(MacroSeriesEdition), rows)
    return len(rows)
