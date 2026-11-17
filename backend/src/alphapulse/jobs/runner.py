"""Runs a job under its advisory lock and records the run in `job_run`.

Each run uses two connections. The lock connection holds the job's advisory lock and writes
the run's start and any failure, each committed at once so the System screen sees them. The
job's own session does the work and marks the run succeeded in the same transaction, so a run
is `succeeded` exactly when its work committed.
"""

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session

from alphapulse.clock import Clock, utc_now
from alphapulse.jobs import ledger
from alphapulse.jobs.job import (
    FailureHook,
    Job,
    JobContext,
    JobFailure,
    log_failure,
    report_failure,
)
from alphapulse.jobs.ledger import BUSY, FAILED, PENDING, RUNNING, SKIPPED, SUCCEEDED
from alphapulse.logs import redact
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import JobRun
from alphapulse.models.enums import JobStatus, JobTrigger

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunResult:
    run_id: int
    status: JobStatus
    rows_changed: int | None = None
    error: str | None = None


def _skipped(job_name: str, run_id: int, reason: str) -> RunResult:
    log.info("job run skipped", extra={"job": job_name, "run_id": run_id, "reason": reason})
    return RunResult(run_id, SKIPPED, error=reason)


class Runner:
    def __init__(
        self, engine: Engine, *, clock: Clock = utc_now, on_failure: FailureHook = log_failure
    ) -> None:
        self.engine = engine
        self.clock = clock
        self.on_failure = on_failure

    def run_latest_slot(self, job: Job, lookback: timedelta) -> RunResult | None:
        """Run the job's latest slot in the last `lookback`, unless that slot already ran."""
        with Session(self.engine) as session:
            calendar = load_calendar(session)
        slot = job.latest_slot(self.clock(), lookback, calendar)
        return None if slot is None else self.run_slot(job, slot)

    def run_slot(self, job: Job, slot: datetime) -> RunResult | None:
        """Run one scheduled slot. None when that slot already has a run, from any process."""
        with self._lock(job.name) as (connection, locked):
            now = self.clock()
            status = RUNNING if locked else SKIPPED
            run_id = ledger.open_run(
                connection,
                job.name,
                status,
                now,
                trigger=JobTrigger.SCHEDULED,
                scheduled_for=slot,
                error=None if locked else BUSY,
            )
            connection.commit()
            if run_id is None:
                return None
            if not locked:
                return _skipped(job.name, run_id, BUSY)
            return self._work(connection, job, run_id, now, slot)

    def run_now(self, job: Job) -> RunResult:
        """Run the job in this process, as the CLI does."""
        with self._lock(job.name) as (connection, locked):
            now = self.clock()
            status = RUNNING if locked else SKIPPED
            error = None if locked else BUSY
            run_id = ledger.open_run(
                connection, job.name, status, now, trigger=JobTrigger.MANUAL, error=error
            )
            connection.commit()
            if run_id is None:
                raise RuntimeError("a manual run always gets a new row")
            if not locked:
                return _skipped(job.name, run_id, BUSY)
            return self._work(connection, job, run_id, now, None)

    def run_request(self, run_id: int, jobs: Mapping[str, Job]) -> RunResult | None:
        """Claim and run a pending request. None when it is gone or another worker has it."""
        with self.engine.connect() as connection:
            # The row lock comes before the advisory lock, so two workers never both try one
            # request and the loser cannot mark it skipped while the winner runs it.
            job_name = connection.scalar(
                select(JobRun.job_name)
                .where(JobRun.id == run_id, JobRun.status == PENDING)
                .with_for_update(skip_locked=True)
            )
            if job_name is None:
                return None
            now = self.clock()
            job = jobs.get(job_name)
            if job is None:
                reason = f"no job named {job_name!r} is registered"
                ledger.move(connection, run_id, PENDING, SKIPPED, now, error=reason)
                connection.commit()
                return _skipped(job_name, run_id, reason)
            if not ledger.try_lock(connection, job.name):
                ledger.move(connection, run_id, PENDING, SKIPPED, now, error=BUSY)
                connection.commit()
                return _skipped(job.name, run_id, BUSY)
            try:
                ledger.move(connection, run_id, PENDING, RUNNING, now)
                connection.commit()
                return self._work(connection, job, run_id, now, None)
            finally:
                connection.rollback()
                ledger.unlock(connection, job.name)

    def pending_run_ids(self) -> list[int]:
        with self.engine.connect() as connection:
            return ledger.pending_run_ids(connection)

    def close_stale_runs(self) -> int:
        with self._pinned_session() as session:
            return ledger.close_stale_runs(session, self.clock(), self.on_failure)

    @contextmanager
    def _lock(self, job_name: str) -> Iterator[tuple[Connection, bool]]:
        with self.engine.connect() as connection:
            locked = ledger.try_lock(connection, job_name)
            try:
                yield connection, locked
            finally:
                if locked:
                    # Each step commits what it keeps, so this only clears a failed statement.
                    connection.rollback()
                    ledger.unlock(connection, job_name)

    @contextmanager
    def _pinned_session(self) -> Iterator[Session]:
        """A session that keeps one connection across commits, so a lock it takes stays put."""
        with self.engine.connect() as connection, Session(bind=connection) as session:
            yield session

    def _work(
        self,
        lock_connection: Connection,
        job: Job,
        run_id: int,
        started_at: datetime,
        scheduled_for: datetime | None,
    ) -> RunResult:
        with self._pinned_session() as session:
            try:
                context = JobContext(run_id, session, started_at, scheduled_for, self.on_failure)
                rows = job.run(context)
                finished = ledger.move(
                    session.connection(),
                    run_id,
                    RUNNING,
                    SUCCEEDED,
                    self.clock(),
                    rows_changed=rows,
                )
                if finished:
                    session.commit()
                    log.info(
                        "job run succeeded",
                        extra={"job": job.name, "run_id": run_id, "rows_changed": rows},
                    )
                    return RunResult(run_id, SUCCEEDED, rows_changed=rows)
                # A sweep closed the run while it worked, so its work must not land either.
                session.rollback()
                log.warning(
                    "run was closed as stale; its work is discarded", extra={"run_id": run_id}
                )
                return RunResult(run_id, FAILED, error=ledger.STALE)
            except BaseException as raised:
                session.rollback()
                error = redact(f"{type(raised).__name__}: {raised}")
                failed_at = self.clock()
                ledger.move(lock_connection, run_id, RUNNING, FAILED, failed_at, error=error)
                lock_connection.commit()
                log.error("job raised", exc_info=True, extra={"job": job.name, "run_id": run_id})
                report_failure(self.on_failure, JobFailure(job.name, run_id, error, failed_at))
                if not isinstance(raised, Exception):
                    raise
                return RunResult(run_id, FAILED, error=error)
