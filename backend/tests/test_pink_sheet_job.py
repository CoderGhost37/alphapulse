"""The Pink Sheet job end to end against Postgres and a raw store, with the World Bank's page
and workbook played by a mock transport.
"""

import hashlib
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from pink_workbook import WORKBOOK_URL, Book, Text, workbook
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session
from test_macro_jobs import MONDAY, Harness

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import RunResult
from alphapulse.macro.jobs import ingest_pink_sheet
from alphapulse.models import (
    JobRun,
    MacroObservation,
    MacroPublication,
    MacroSeries,
    MacroSeriesEdition,
    RawArtifact,
)
from alphapulse.models.enums import JobStatus, Source
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore

DUBAI, GOLD = "pink:crude_oil_dubai", "pink:gold"
TABLES = (MacroSeries, MacroObservation, RawArtifact, MacroPublication, MacroSeriesEdition)
# Nine commodities, Jan to Apr 2000; the builder's Nov and Dec 1999 are never stored.
POINTS = 9 * 4


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def run(harness: Harness) -> RunResult:
    return harness.run("macro_pink_sheet", ingest_pink_sheet)


def counts(harness: Harness) -> dict[str, int]:
    with Session(harness.engine) as session:
        return {
            table.__tablename__: session.scalar(select(func.count()).select_from(table)) or 0
            for table in TABLES
        }


def started(harness: Harness, result: RunResult) -> datetime:
    with Session(harness.engine) as session:
        started_at = session.get_one(JobRun, result.run_id).started_at
    assert started_at is not None
    return started_at


def history(harness: Harness, code: str, period: date) -> list[tuple[Decimal, int, datetime]]:
    """Every value the period has had, as (value, raw artifact, known from), oldest first."""
    series = harness.series(Source.WORLD_BANK, code)
    return [
        (row.value, row.raw_artifact_id, row.known_from)
        for row in harness.observations(series.id, period)
    ]


def editions(harness: Harness, code: str) -> list[tuple[datetime, int, str]]:
    series = harness.series(Source.WORLD_BANK, code)
    with Session(harness.engine) as session:
        rows = session.scalars(
            select(MacroSeriesEdition)
            .where(MacroSeriesEdition.series_id == series.id)
            .order_by(MacroSeriesEdition.known_from)
        )
        return [(row.known_from, row.raw_artifact_id, row.definition) for row in rows]


def artifact(harness: Harness, artifact_id: int) -> RawArtifact:
    with Session(harness.engine) as session:
        return session.get_one(RawArtifact, artifact_id)


def revised(price: str) -> bytes:
    """The default workbook with Dubai's oldest stored month, Jan 2000, at another price."""
    return workbook(Book().with_cell("Crude oil, Dubai", "2000M01", price))


def test_the_job_runs_daily_at_eight_in_ist_and_catches_up() -> None:
    job = JOBS["macro_pink_sheet"]
    slot = job.trigger.get_next_fire_time(None, MONDAY)

    assert slot is not None
    assert slot.astimezone(IST).strftime("%a %H:%M") == "Mon 08:00"
    assert job.catch_up == timedelta(hours=12)


def test_the_first_run_stores_every_month_from_2000_with_its_file_date_and_notes(
    harness: Harness,
) -> None:
    result = run(harness)

    assert result.status is JobStatus.SUCCEEDED, result.error
    assert result.rows_changed == POINTS
    assert counts(harness) == {
        "macro_series": 9,
        "macro_observation": POINTS,
        "raw_artifact": 1,
        "macro_publication": 1,
        "macro_series_edition": 9,
    }
    when = started(harness, result)
    # The builder prices gold at 600 in Nov 1999, one more each month.
    ((value, file, known_from),) = history(harness, GOLD, date(2000, 1, 1))
    assert (value, known_from) == (Decimal(602), when)
    assert history(harness, GOLD, date(1999, 12, 1)) == []
    stored = artifact(harness, file)
    assert (stored.source, stored.name, stored.content_type) == (
        Source.WORLD_BANK,
        WORKBOOK_URL,
        XLSX_MEDIA_TYPE,
    )
    assert harness.store.read(stored.sha256) == harness.sources.pink_sheet.workbooks[WORKBOOK_URL]
    ((captured, from_file, definition),) = editions(harness, GOLD)
    assert (captured, from_file, definition) == (when, file, "Gold, test definition of gold")
    with harness.engine.connect() as connection:
        published = connection.execute(
            text("SELECT raw_artifact_id, published_on FROM macro_publication")
        ).one()
    assert tuple(published) == (file, date(2026, 11, 3))


def test_an_unchanged_rerun_changes_no_table(harness: Harness) -> None:
    run(harness)
    first = counts(harness)

    again = run(harness)

    assert (again.status, again.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert counts(harness) == first


def test_a_revised_oldest_month_adds_one_row_from_the_new_file_and_a_new_edition(
    harness: Harness,
) -> None:
    first = run(harness)
    harness.sources.pink_sheet.publish(revised("102.5"))

    second = run(harness)

    assert second.rows_changed == 1
    old, new = history(harness, DUBAI, date(2000, 1, 1))
    assert (old[0], old[2]) == (Decimal(102), started(harness, first))
    assert (new[0], new[2]) == (Decimal("102.5"), started(harness, second))
    assert new[1] != old[1]
    ((_, kept, _),) = history(harness, DUBAI, date(2000, 2, 1))
    assert kept == old[1]
    assert [file for _, file, _ in editions(harness, GOLD)] == [old[1], new[1]]
    assert counts(harness)["macro_publication"] == 2


def test_a_file_that_returns_after_another_is_captured_again(harness: Harness) -> None:
    first = run(harness)
    harness.sources.pink_sheet.publish(revised("102.5"))
    second = run(harness)
    harness.sources.pink_sheet.publish(workbook())

    third = run(harness)

    assert third.rows_changed == 1
    a, b = history(harness, DUBAI, date(2000, 1, 1))[:2]
    assert history(harness, DUBAI, date(2000, 1, 1))[2] == (
        Decimal(102),
        a[1],
        started(harness, third),
    )
    # The raw store keeps one row per file, first fetched in the first run.
    assert artifact(harness, a[1]).fetched_at == started(harness, first)
    assert counts(harness)["raw_artifact"] == 2
    assert [(when, file) for when, file, _ in editions(harness, DUBAI)] == [
        (started(harness, first), a[1]),
        (started(harness, second), b[1]),
        (started(harness, third), a[1]),
    ]


def test_a_file_that_changes_only_its_notes_returns_zero_and_adds_editions(
    harness: Harness,
) -> None:
    run(harness)
    observations = counts(harness)["macro_observation"]
    notes = [
        ("Gold, spot average of daily rates, from June 2025", provider)
        if definition.startswith("Gold,")
        else (definition, provider)
        for definition, provider in Book().descriptions
    ]
    harness.sources.pink_sheet.publish(workbook(Book(descriptions=notes)))

    second = run(harness)

    assert (second.status, second.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert counts(harness)["macro_observation"] == observations
    assert counts(harness)["macro_series_edition"] == 18
    assert [definition for _, _, definition in editions(harness, GOLD)] == [
        "Gold, test definition of gold",
        "Gold, spot average of daily rates, from June 2025",
    ]


def dated(updated: str) -> bytes:
    return workbook(replace(Book(), updated=Text(updated)))


def test_a_workbook_dated_on_the_run_day_in_ist_is_stored(harness: Harness) -> None:
    harness.sources.pink_sheet.publish(dated("Updated on November 16, 2026"))

    assert run(harness).status is JobStatus.SUCCEEDED


def test_a_workbook_dated_after_the_run_day_in_ist_fails_and_stores_nothing(
    harness: Harness,
) -> None:
    harness.sources.pink_sheet.publish(dated("Updated on November 17, 2026"))

    result = run(harness)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "updated on 2026-11-17, after 2026-11-16 in IST" in result.error
    assert set(counts(harness).values()) == {0}


def test_a_workbook_the_reader_refuses_fails_the_run_and_stores_nothing(harness: Harness) -> None:
    book = Book()
    book = replace(
        book, columns=[replace(c, unit="($/kg)") if c.header == "Gold" else c for c in book.columns]
    )
    harness.sources.pink_sheet.publish(workbook(book))

    result = run(harness)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "not the unit '($/troy oz)'" in result.error
    assert set(counts(harness).values()) == {0}


def test_a_refused_page_fails_the_run_with_its_status(harness: Harness) -> None:
    harness.sources.pink_sheet.page = httpx2.Response(403)

    result = run(harness)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "commodity-markets answered HTTP 403" in result.error


def test_a_failure_after_the_editions_keeps_nothing_but_the_stored_file(harness: Harness) -> None:
    def fails_after(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
        ingest_pink_sheet(context, client, store)
        raise RuntimeError("stopped after the editions were written")

    result = harness.run("macro_pink_sheet", fails_after)

    assert result.status is JobStatus.FAILED
    assert set(counts(harness).values()) == {0}
    content = harness.sources.pink_sheet.workbooks[WORKBOOK_URL]
    assert harness.store.path(hashlib.sha256(content).hexdigest()).read_bytes() == content
