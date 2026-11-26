"""What the runner guarantees, against real Postgres. Two engines stand in for two processes."""

import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from conftest import FakeClock, host_limit
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.db import create_db_engine
from alphapulse.jobs import ledger
from alphapulse.jobs.job import Job, JobContext, JobFailure
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.market_calendar import Holiday
from alphapulse.market_calendar_store import import_holiday_list
from alphapulse.models import JobRun, UserSettings
from alphapulse.models.enums import JobStatus, JobTrigger, Source
from alphapulse.settings import Settings

START = datetime(2026, 11, 16, 10, 0, tzinfo=UTC)


def job(name: str, body: Callable[[JobContext], int], **options: object) -> Job:
    return Job(name=name, description="test", schedule="0 16 * * *", run=body, **options)  # type: ignore[arg-type]


def runs(engine: Engine, job_name: str) -> list[JobRun]:
    with Session(engine) as session:
        statement = select(JobRun).where(JobRun.job_name == job_name).order_by(JobRun.id)
        return list(session.scalars(statement))


def writes_a_setting(context: JobContext) -> int:
    context.session.add(UserSettings(key="written", value={"by": "job"}))
    return 1


def settings_keys(engine: Engine) -> list[str]:
    with Session(engine) as session:
        return list(session.scalars(select(UserSettings.key)))


class Gate:
    """A job body that holds its run open until the test releases it."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def __call__(self, context: JobContext) -> int:
        self.calls += 1
        self.entered.set()
        assert self.release.wait(timeout=host_limit(10))
        return 0


@pytest.fixture
def other_engine() -> Iterator[Engine]:
    """A second pool, so its connections behave like another worker's."""
    engine = create_db_engine(Settings())
    yield engine
    engine.dispose()


def in_thread(work: Callable[[], object]) -> threading.Thread:
    thread = threading.Thread(target=work)
    thread.start()
    return thread


def test_a_run_is_recorded_from_start_to_success(clean_ops: Engine) -> None:
    runner = Runner(clean_ops, clock=FakeClock(START))

    result = runner.run_now(job("writer", writes_a_setting))

    [run] = runs(clean_ops, "writer")
    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1)
    assert (run.status, run.trigger, run.rows_changed, run.error) == (
        JobStatus.SUCCEEDED,
        JobTrigger.MANUAL,
        1,
        None,
    )
    assert run.started_at == START
    assert run.finished_at == START + timedelta(seconds=1)
    assert settings_keys(clean_ops) == ["written"]


def test_a_failing_job_is_recorded_reported_and_rolled_back(clean_ops: Engine) -> None:
    reported: list[JobFailure] = []
    runner = Runner(clean_ops, clock=FakeClock(START), on_failure=reported.append)

    def fails(context: JobContext) -> int:
        writes_a_setting(context)
        raise ValueError("Upstox refused token=abc123")

    result = runner.run_now(job("fails", fails))

    [run] = runs(clean_ops, "fails")
    reason = "ValueError: Upstox refused token=[REDACTED]"
    assert (result.status, run.status, run.error) == (JobStatus.FAILED, JobStatus.FAILED, reason)
    assert run.finished_at is not None
    assert settings_keys(clean_ops) == []
    assert reported == [JobFailure("fails", run.id, reason, run.finished_at)]


def test_a_failure_never_stops_the_runner_even_when_the_hook_breaks(clean_ops: Engine) -> None:
    def broken_hook(failure: JobFailure) -> None:
        raise RuntimeError("alert channel down")

    runner = Runner(clean_ops, on_failure=broken_hook)

    def fails(context: JobContext) -> int:
        raise ValueError("boom")

    assert runner.run_now(job("fails", fails)).status is JobStatus.FAILED
    assert runner.run_now(JOBS["heartbeat"]).status is JobStatus.SUCCEEDED


def test_a_second_run_while_one_holds_the_lock_is_recorded_as_skipped(
    clean_ops: Engine, other_engine: Engine
) -> None:
    gate = Gate()
    slow = job("slow", gate)
    first = in_thread(lambda: Runner(clean_ops).run_now(slow))
    assert gate.entered.wait(timeout=host_limit(10))

    second = Runner(other_engine).run_now(slow)

    assert (second.status, second.error) == (JobStatus.SKIPPED, ledger.BUSY)
    assert [r.status for r in runs(clean_ops, "slow")] == [JobStatus.RUNNING, JobStatus.SKIPPED]
    gate.release.set()
    first.join(timeout=host_limit(10))
    assert [r.status for r in runs(clean_ops, "slow")] == [JobStatus.SUCCEEDED, JobStatus.SKIPPED]
    assert Runner(other_engine).run_now(slow).status is JobStatus.SUCCEEDED
    assert gate.calls == 2


def test_a_scheduled_slot_runs_at_most_once_across_workers(
    clean_ops: Engine, other_engine: Engine
) -> None:
    gate = Gate()
    slow = job("slow", gate)
    slot = datetime(2026, 11, 16, 16, 0, tzinfo=IST)
    first = in_thread(lambda: Runner(clean_ops).run_slot(slow, slot))
    assert gate.entered.wait(timeout=host_limit(10))

    assert Runner(other_engine).run_slot(slow, slot) is None
    gate.release.set()
    first.join(timeout=host_limit(10))
    assert Runner(other_engine).run_slot(slow, slot) is None

    [run] = runs(clean_ops, "slow")
    assert (run.scheduled_for, run.status, gate.calls) == (slot, JobStatus.SUCCEEDED, 1)


def test_a_slot_that_finds_its_job_busy_is_skipped_once(
    clean_ops: Engine, other_engine: Engine
) -> None:
    gate = Gate()
    slow = job("slow", gate)
    slot = datetime(2026, 11, 16, 16, 0, tzinfo=IST)
    manual = in_thread(lambda: Runner(clean_ops).run_now(slow))
    assert gate.entered.wait(timeout=host_limit(10))

    result = Runner(other_engine).run_slot(slow, slot)
    gate.release.set()
    manual.join(timeout=host_limit(10))

    assert result is not None
    assert (result.status, result.error) == (JobStatus.SKIPPED, ledger.BUSY)
    assert Runner(other_engine).run_slot(slow, slot) is None
    skipped = [r for r in runs(clean_ops, "slow") if r.scheduled_for == slot]
    assert [(r.status, r.started_at) for r in skipped] == [(JobStatus.SKIPPED, None)]


SLOW_RUN = """
import time
from alphapulse.db import create_db_engine
from alphapulse.jobs.job import Job
from alphapulse.jobs.runner import Runner
from alphapulse.settings import Settings

def slow(context):
    time.sleep(60)
    return 0

Runner(create_db_engine(Settings())).run_now(Job("crashes", "test", "* * * * *", slow))
"""


def wait_for(condition: Callable[[], bool], timeout: float = 15) -> None:
    deadline = time.monotonic() + host_limit(timeout)
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def test_a_run_left_by_a_killed_process_is_closed_when_a_worker_starts(
    clean_ops: Engine,
) -> None:
    reported: list[JobFailure] = []
    restarted_at = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=5)
    restarted = Runner(clean_ops, clock=lambda: restarted_at, on_failure=reported.append)
    with subprocess.Popen([sys.executable, "-c", SLOW_RUN]) as process:
        wait_for(lambda: [r.status for r in runs(clean_ops, "crashes")] == [JobStatus.RUNNING])
        assert restarted.close_stale_runs() == 0, "a live run is not stale"
        process.send_signal(signal.SIGKILL)
        process.wait(timeout=host_limit(10))

    wait_for(lambda: restarted.close_stale_runs() == 1)

    [run] = runs(clean_ops, "crashes")
    assert (run.status, run.error, run.finished_at) == (
        JobStatus.FAILED,
        ledger.STALE,
        restarted_at,
    )
    assert reported == [JobFailure("crashes", run.id, ledger.STALE, restarted_at)]


def test_the_sweep_job_closes_stale_runs_but_not_itself(clean_ops: Engine) -> None:
    with clean_ops.begin() as connection:
        ledger.open_run(connection, "orphan", JobStatus.RUNNING, START, trigger=JobTrigger.MANUAL)

    result = Runner(clean_ops, clock=FakeClock(START)).run_now(JOBS["stale_run_sweep"])

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1)
    assert [r.status for r in runs(clean_ops, "orphan")] == [JobStatus.FAILED]


def test_a_request_waits_for_a_worker_and_runs_once(clean_ops: Engine) -> None:
    writer = job("writer", writes_a_setting)
    with Session(clean_ops) as session:
        run_id = ledger.request_run(session, "writer", START)
        assert ledger.request_run(session, "writer", START) == run_id, "a second click joins it"
        session.commit()
    [waiting] = runs(clean_ops, "writer")
    assert (waiting.status, waiting.requested_at, waiting.started_at) == (
        JobStatus.PENDING,
        START,
        None,
    )

    runner = Runner(clean_ops)
    assert runner.pending_run_ids() == [run_id]
    result = runner.run_request(run_id, {"writer": writer})

    assert result is not None
    assert result.status is JobStatus.SUCCEEDED
    assert runner.run_request(run_id, {"writer": writer}) is None
    assert runner.pending_run_ids() == []
    assert settings_keys(clean_ops) == ["written"]


def test_a_request_for_a_busy_or_unknown_job_is_skipped_with_its_reason(
    clean_ops: Engine, other_engine: Engine
) -> None:
    gate = Gate()
    slow = job("slow", gate)
    with Session(clean_ops) as session:
        busy = ledger.request_run(session, "slow", START)
        unknown = ledger.request_run(session, "retired", START)
        session.commit()
    holder = in_thread(lambda: Runner(clean_ops).run_now(slow))
    assert gate.entered.wait(timeout=host_limit(10))

    runner = Runner(other_engine)
    busy_result = runner.run_request(busy, {"slow": slow})
    unknown_result = runner.run_request(unknown, {"slow": slow})
    gate.release.set()
    holder.join(timeout=host_limit(10))

    assert busy_result is not None
    assert unknown_result is not None
    assert (busy_result.status, busy_result.error) == (JobStatus.SKIPPED, ledger.BUSY)
    assert unknown_result.status is JobStatus.SKIPPED
    assert [r.error for r in runs(clean_ops, "retired")] == ["no job named 'retired' is registered"]


def test_a_missed_slot_runs_once_on_start_within_its_grace_window(clean_ops: Engine) -> None:
    bars = job("daily_bars", writes_a_setting, trading_days_only=True, catch_up=timedelta(hours=2))
    with Session(clean_ops) as session:
        wednesday = Holiday(datetime(2026, 11, 18).date(), "test holiday")  # noqa: DTZ001
        import_holiday_list(session, 2026, [wednesday], Source.MANUAL, START)
        session.commit()

    def start_at(hh: int, mm: int, day: int) -> JobStatus | None:
        at = datetime(2026, 11, day, hh, mm, tzinfo=IST)
        result = Runner(clean_ops, clock=lambda: at).run_latest_slot(bars, timedelta(hours=2))
        return None if result is None else result.status

    assert start_at(17, 0, 16) is JobStatus.SUCCEEDED, "Monday, one hour late"
    assert start_at(17, 30, 16) is None, "a second restart finds the slot done"
    assert start_at(18, 30, 17) is None, "Tuesday, past the two-hour window"
    assert start_at(17, 0, 18) is None, "Wednesday is a holiday"
    assert start_at(17, 0, 21) is None, "Saturday"
    assert start_at(15, 0, 19) is None, "Thursday, before the slot"

    [run] = runs(clean_ops, "daily_bars")
    assert (run.scheduled_for, run.trigger) == (
        datetime(2026, 11, 16, 16, 0, tzinfo=IST),
        JobTrigger.SCHEDULED,
    )


def changes_nothing(context: JobContext) -> int:
    return 0


def test_daily_bars_asks_every_hour_on_a_holiday_morning(clean_ops: Engine) -> None:
    bars = replace(JOBS["daily_bars"], run=changes_nothing)
    with Session(clean_ops) as session:
        tuesday = Holiday(datetime(2026, 11, 24).date(), "test holiday")  # noqa: DTZ001
        import_holiday_list(session, 2026, [tuesday], Source.MANUAL, START)
        session.commit()

    for hour in (10, 11):
        clock = FakeClock(datetime(2026, 11, 24, hour, 5, tzinfo=IST))
        result = Runner(clean_ops, clock=clock).run_latest_slot(bars, timedelta(hours=1))
        assert result is not None and result.status is JobStatus.SUCCEEDED

    assert [run.scheduled_for for run in runs(clean_ops, "daily_bars")] == [
        datetime(2026, 11, 24, 10, 0, tzinfo=IST),
        datetime(2026, 11, 24, 11, 0, tzinfo=IST),
    ]
