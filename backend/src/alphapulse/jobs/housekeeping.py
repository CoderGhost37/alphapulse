"""Jobs that look after the worker itself."""

from sqlalchemy import select

from alphapulse.jobs import ledger
from alphapulse.jobs.job import JobContext


def heartbeat(context: JobContext) -> int:
    """Its run row is the record. The System screen reads the last success as the worker's pulse."""
    context.session.execute(select(1))
    return 0


def stale_run_sweep(context: JobContext) -> int:
    return ledger.close_stale_runs(context.session, context.started_at, context.on_failure)
