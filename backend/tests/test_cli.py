import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from conftest import host_limit
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from test_trades_api import ALPHA, BETA, BOUGHT, PARTIAL, seed
from trade_workbook import workbook

from alphapulse.clock import IST
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import JobRun, Transaction
from alphapulse.models.enums import JobStatus, JobTrigger

CLI = str(Path(sys.executable).parent / "alphapulse")


def alphapulse(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([CLI, *args], capture_output=True, text=True, timeout=host_limit(30))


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


def test_corporate_actions_import_loads_an_nse_file_and_prints_its_problem_lines(
    clean_ops: Engine, tmp_path: Path
) -> None:
    listing = tmp_path / "CF-CA-equities.csv"
    listing.write_text(
        '"SYMBOL","PURPOSE","EX-DATE"\n'
        '"NOSUCH","Bonus 1:1","28-Oct-2024"\n'
        '"NOSUCH","Final Dividend - Rs 10 Per Share","19-Aug-2024"\n'
    )

    result = subprocess.run(
        [CLI, "corporate-actions", "import", str(listing)],
        capture_output=True,
        text=True,
        timeout=host_limit(30),
        env={**os.environ, "RAW_DATA_DIR": str(tmp_path / "raw")},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "CF-CA-equities.csv: 2 lines. Bonuses and splits: 0 stored, 0 already stored from an "
        "earlier file, 0 already listed by Upstox. 1 dividends and 0 other lines counted and not "
        "stored.\n"
        "Line 2 (NOSUCH, 'Bonus 1:1'): no instrument AlphaPulse keeps has the NSE symbol NOSUCH; "
        "a renamed company is listed under its old symbol\n"
    )


def test_corporate_actions_import_reports_a_file_that_is_not_nses(tmp_path: Path) -> None:
    listing = tmp_path / "other.csv"
    listing.write_text("Symbol,Name\nABC,Abc\n")

    result = alphapulse("corporate-actions", "import", str(listing))

    assert result.returncode == 2
    assert "needs SYMBOL, PURPOSE and EX-DATE columns" in result.stderr
    assert "Traceback" not in result.stderr


def test_trades_import_checks_a_groww_export_and_then_imports_it(
    clean_ops: Engine, tmp_path: Path
) -> None:
    seed(clean_ops, {ALPHA: "5", BETA: "8"})
    export = tmp_path / "trades.xlsx"
    export.write_bytes(workbook([BOUGHT, PARTIAL]))
    env = {**os.environ, "RAW_DATA_DIR": str(tmp_path / "raw")}

    def run(*flags: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [CLI, "trades", "import", *flags, str(export)],
            capture_output=True,
            text=True,
            timeout=host_limit(30),
            env=env,
        )

    def stored() -> int:
        with Session(clean_ops) as session:
            return session.scalar(select(func.count()).select_from(Transaction)) or 0

    skipped = (
        "  BETA: skipped. The sell of 2 on 15 Apr 2026 is 2 more than the trades on file had "
        "bought by then, so earlier buys are missing: export the earlier years too.\n"
    )
    head = (
        "trades.xlsx: 2 rows from 01 Apr 2026 to 22 Nov 2026, 2 executed. Checked against "
        "Groww's holdings of 23 Nov 2026.\n"
    )

    checked = run("--check")

    assert checked.returncode == 0, checked.stderr
    assert checked.stdout == (
        f"{head}1 instrument would be imported with 1 transaction, 0 already imported, 1 "
        "skipped.\n"
        f"  ALPHA: would be imported, 1 of its 1 trade new.\n{skipped}"
        "Only checked: nothing was written.\n"
    )
    assert (stored(), (tmp_path / "raw").exists()) == (0, False)

    imported = run()

    assert imported.returncode == 0, imported.stderr
    assert imported.stdout == (
        f"{head}1 instrument imported with 1 transaction, 0 already imported, 1 skipped.\n"
        f"  ALPHA: imported, 1 of its 1 trade new.\n{skipped}"
    )
    assert stored() == 1


def test_trades_import_reports_a_file_that_is_not_the_export(tmp_path: Path) -> None:
    other = tmp_path / "other.xlsx"
    other.write_text("Symbol,Name\nABC,Abc\n")

    result = alphapulse("trades", "import", str(other))

    assert result.returncode == 2
    assert "the workbook is not a ZIP file" in result.stderr
    assert "Traceback" not in result.stderr
