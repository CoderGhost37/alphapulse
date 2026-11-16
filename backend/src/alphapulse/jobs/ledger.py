"""The `job_run` state machine and the advisory locks that guard it.

Every status write goes through `open_run` or `move`, which check the move against `NEXT`:

    (new) -> pending    the API asked for a run; the worker will claim it
    (new) -> running    the worker or the CLI started a run
    (new) -> skipped    another run of the job held its lock
    pending -> running | skipped
    running -> succeeded | failed

A process holds its job's advisory lock for as long as its run is `running`. Postgres drops the
lock when the process dies, so a `running` row whose lock nobody holds is stale.
"""

import hashlib
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.jobs.job import FailureHook, JobFailure, report_failure
from alphapulse.logs import redact
from alphapulse.models import JobRun
from alphapulse.models.enums import JobStatus, JobTrigger

PENDING, RUNNING, SUCCEEDED, FAILED, SKIPPED = (
    JobStatus.PENDING,
    JobStatus.RUNNING,
    JobStatus.SUCCEEDED,
    JobStatus.FAILED,
    JobStatus.SKIPPED,
)

NEXT: Mapping[JobStatus | None, frozenset[JobStatus]] = {
    None: frozenset({PENDING, RUNNING, SKIPPED}),
    PENDING: frozenset({RUNNING, SKIPPED}),
    RUNNING: frozenset({SUCCEEDED, FAILED}),
    SUCCEEDED: frozenset(),
    FAILED: frozenset(),
    SKIPPED: frozenset(),
}

BUSY = "another run of this job was in progress"
STALE = "the process running it stopped before it finished (crash, kill or restart)"


class IllegalTransitionError(Exception):
    pass


def _entering(
    status: JobStatus, at: datetime, rows_changed: int | None, error: str | None
) -> dict[str, Any]:
    if status in (FAILED, SKIPPED) and not error:
        raise IllegalTransitionError(f"a {status} run needs a reason")
    values: dict[str, Any] = {"status": status}
    if status is RUNNING:
        values["started_at"] = at
    elif status is not PENDING:
        values["finished_at"] = at
    if status is SUCCEEDED:
        values["rows_changed"] = rows_changed
    if error:
        values["error"] = redact(error)
    return values


def open_run(
    connection: Connection,
    job_name: str,
    status: JobStatus,
    at: datetime,
    *,
    trigger: JobTrigger,
    scheduled_for: datetime | None = None,
    error: str | None = None,
) -> int | None:
    """Insert a run in `status`. None when its slot, or a waiting request, already has a row."""
    if status not in NEXT[None]:
        raise IllegalTransitionError(f"a run cannot start out {status}")
    statement = (
        insert(JobRun)
        .values(
            job_name=job_name,
            trigger=trigger,
            scheduled_for=scheduled_for,
            requested_at=at,
            **_entering(status, at, None, error),
        )
        .on_conflict_do_nothing()
        .returning(JobRun.id)
    )
    return connection.execute(statement).scalar_one_or_none()


def move(
    connection: Connection,
    run_id: int,
    source: JobStatus,
    target: JobStatus,
    at: datetime,
    *,
    rows_changed: int | None = None,
    error: str | None = None,
) -> bool:
    """Move a run from `source` to `target`. False when the run is no longer in `source`."""
    if target not in NEXT[source]:
        raise IllegalTransitionError(f"{source} -> {target}")
    values = _entering(target, at, rows_changed, error)
    if "finished_at" in values:
        # The run may have started on another process's clock, which can be ahead of ours.
        values["finished_at"] = func.greatest(at, JobRun.started_at)
    statement = (
        update(JobRun)
        .where(JobRun.id == run_id, JobRun.status == source)
        .values(**values)
        .returning(JobRun.id)
    )
    return connection.execute(statement).scalar_one_or_none() is not None


def request_run(session: Session, job_name: str, at: datetime) -> int:
    """Ask the worker to run a job. A request already waiting for that job is reused."""
    run_id = open_run(session.connection(), job_name, PENDING, at, trigger=JobTrigger.MANUAL)
    if run_id is None:
        run_id = session.scalars(
            select(JobRun.id).where(JobRun.job_name == job_name, JobRun.status == PENDING)
        ).one()
    return run_id


def pending_run_ids(connection: Connection) -> list[int]:
    statement = select(JobRun.id).where(JobRun.status == PENDING).order_by(JobRun.id)
    return list(connection.scalars(statement))


def lock_key(job_name: str) -> int:
    digest = hashlib.blake2b(f"alphapulse.job:{job_name}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def try_lock(connection: Connection, job_name: str) -> bool:
    return bool(connection.scalar(select(func.pg_try_advisory_lock(lock_key(job_name)))))


def unlock(connection: Connection, job_name: str) -> None:
    connection.scalar(select(func.pg_advisory_unlock(lock_key(job_name))))


def close_stale_runs(session: Session, now: datetime, on_failure: FailureHook) -> int:
    """Fail every `running` run whose job lock no live process holds. Returns how many.

    The session must be bound to one connection, because the locks it takes belong to it.
    """
    names = list(
        session.scalars(select(JobRun.job_name).where(JobRun.status == RUNNING).distinct())
    )
    closed: list[JobFailure] = []
    for name in names:
        if not try_lock(session.connection(), name):
            continue
        try:
            stale = session.scalars(
                select(JobRun.id).where(JobRun.job_name == name, JobRun.status == RUNNING)
            )
            for run_id in list(stale):
                if move(session.connection(), run_id, RUNNING, FAILED, now, error=STALE):
                    closed.append(JobFailure(name, run_id, STALE, now))
            session.commit()
        finally:
            session.rollback()
            unlock(session.connection(), name)
    for failure in closed:
        report_failure(on_failure, failure)
    return len(closed)
