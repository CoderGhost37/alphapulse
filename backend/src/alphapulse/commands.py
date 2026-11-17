"""One-shot commands. Each returns the process exit code."""

from pathlib import Path

from sqlalchemy.orm import Session

from alphapulse.clock import utc_now
from alphapulse.db import create_db_engine
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.market_calendar_store import import_holiday_list, parse_holiday_csv
from alphapulse.models.enums import JobStatus, Source
from alphapulse.settings import Settings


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
