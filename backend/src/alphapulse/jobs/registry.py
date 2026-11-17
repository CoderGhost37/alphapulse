"""Every job the worker schedules. The worker, the API and the docs all read `JOBS`.

To add a job, write `def my_job(context: JobContext) -> int` that returns the rows it changed,
then add a `Job(...)` below. Schedules are crontab lines in IST.
"""

from collections.abc import Mapping

from alphapulse.jobs.housekeeping import heartbeat, stale_run_sweep
from alphapulse.jobs.job import Job

JOBS: Mapping[str, Job] = {
    job.name: job
    for job in (
        Job(
            name="heartbeat",
            description="Shows the worker is alive and can reach Postgres.",
            schedule="*/5 * * * *",
            run=heartbeat,
        ),
        Job(
            name="stale_run_sweep",
            description="Closes runs left running by a process that stopped mid-run.",
            schedule="*/10 * * * *",
            run=stale_run_sweep,
        ),
    )
}
