"""One-shot commands. Each returns the process exit code."""

import time
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from alphapulse.amfi.backfill import BackfillBusyError, Scope, WindowOutcome, backfill
from alphapulse.amfi.http import amfi_client
from alphapulse.clock import utc_now
from alphapulse.db import create_db_engine
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.market_calendar_store import import_holiday_list, parse_holiday_csv
from alphapulse.models.enums import HistoryWindowStatus, JobStatus, Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.universe.importer import import_constituents


def run_job(settings: Settings, name: str) -> int:
    """Run a job in this process under its lock, as a manual run."""
    engine = create_db_engine(settings)
    try:
        result = Runner(engine).run_now(JOBS[name])
    finally:
        engine.dispose()
    outcome = f"{name} run {result.run_id} {result.status}"
    if result.status is JobStatus.SUCCEEDED:
        print(f"{outcome}, {result.rows_changed} rows changed")
        return 0
    print(f"{outcome}: {result.error}")
    return 1


def import_calendar(settings: Settings, year: int, path: Path) -> int:
    """Load a year's full holiday list from a CSV Kushagra made, as a manual source."""
    entries = parse_holiday_csv(path.read_text())
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            written = import_holiday_list(session, year, entries, Source.MANUAL, utc_now())
            session.commit()
    finally:
        engine.dispose()
    print(f"loaded {written} calendar days for {year}")
    return 0


def _describe(outcome: WindowOutcome) -> str:
    window = f"{outcome.from_date} to {outcome.to_date}"
    if outcome.status is HistoryWindowStatus.FAILED:
        return f"{window}: failed: {outcome.error}"
    done = "done" if outcome.fetched else "done earlier, not fetched again"
    return (
        f"{window}: {done}, {outcome.rows_changed} rows changed, "
        f"{outcome.disagreements} stored NAVs disagreed and were kept"
    )


def backfill_history(settings: Settings, scope: Scope) -> int:
    """Fetch AMFI NAV history for one AMC window by window. Rerun it to resume."""
    engine = create_db_engine(settings)
    try:
        with (
            engine.connect() as connection,
            Session(bind=connection) as session,
            amfi_client() as client,
        ):
            outcomes = backfill(
                session,
                scope,
                client=client,
                store=RawStore(settings.raw_data_dir),
                clock=utc_now,
                sleep=time.sleep,
                delay_seconds=settings.amfi_history_delay_seconds,
            )
    except BackfillBusyError as error:
        print(error)
        return 1
    finally:
        engine.dispose()
    for outcome in outcomes:
        print(_describe(outcome))
    return 0 if all(o.status is HistoryWindowStatus.DONE for o in outcomes) else 1


def import_universe(settings: Settings, index_code: str, as_of: date, path: Path) -> int:
    """Load an index constituent file Kushagra downloaded, as of the date it describes."""
    content = path.read_bytes()
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            result = import_constituents(
                session,
                RawStore(settings.raw_data_dir),
                index_code=index_code,
                as_of=as_of,
                file_name=path.name,
                content=content,
                now=utc_now(),
            )
            session.commit()
    finally:
        engine.dispose()
    print(
        f"{index_code} as of {as_of}: {result.members} members, {result.added} added, "
        f"{result.removed} removed, {result.skipped} placeholder rows skipped, "
        f"{result.to_review} sector placements to review"
    )
    return 0
