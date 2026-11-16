import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import JobRun
from alphapulse.models.enums import JobStatus, JobTrigger

CLI = str(Path(sys.executable).parent / "alphapulse")


def alphapulse(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([CLI, *args], capture_output=True, text=True, timeout=30)


def test_job_run_runs_the_job_here_and_records_a_manual_run(clean_ops: Engine) -> None:
    result = alphapulse("job", "run", "heartbeat")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "heartbeat run 1 succeeded, 0 rows changed\n"
    with Session(clean_ops) as session:
        run = session.scalars(select(JobRun)).one()
    assert (run.job_name, run.trigger, run.status) == (
        "heartbeat",
        JobTrigger.MANUAL,
        JobStatus.SUCCEEDED,
    )


def test_job_run_refuses_an_unknown_job() -> None:
    result = alphapulse("job", "run", "no_such_job")
    assert result.returncode == 2
    assert "invalid choice" in result.stderr


def test_calendar_import_loads_a_year_from_csv(clean_ops: Engine, tmp_path: Path) -> None:
    listing = tmp_path / "holidays-2026.csv"
    listing.write_text(
        "date,description,opens,closes\n"
        "2026-11-20,test holiday,,\n"
        "2026-11-09,test muhurat,18:00,19:00\n"
    )

    result = alphapulse("calendar", "import", "--year", "2026", str(listing))

    assert result.returncode == 0, result.stderr
    assert result.stdout == "loaded 2 calendar days for 2026\n"
    with Session(clean_ops) as session:
        calendar = load_calendar(session)
    assert not calendar.is_trading_day(date(2026, 11, 20))
    assert calendar.is_open(datetime(2026, 11, 9, 18, 30, tzinfo=IST))
    assert calendar.years_missing_holidays(date(2026, 11, 16)) == []


def test_calendar_import_reports_a_bad_file_without_a_traceback(
    clean_ops: Engine, tmp_path: Path
) -> None:
    listing = tmp_path / "holidays.csv"
    listing.write_text("date,description,opens,closes\n2027-01-26,test holiday,,\n")

    result = alphapulse("calendar", "import", "--year", "2026", str(listing))

    assert result.returncode == 2
    assert "days outside 2026: 2027-01-26" in result.stderr
    assert "Traceback" not in result.stderr
