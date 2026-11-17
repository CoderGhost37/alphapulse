"""Every job the worker schedules. The worker, the API and the docs all read `JOBS`.

To add a job, write `def my_job(context: JobContext) -> int` that returns the rows it changed,
then add a `Job(...)` below. Schedules are crontab lines in IST.
"""

from collections.abc import Mapping
from datetime import timedelta

from alphapulse.amfi.nav_job import amfi_nav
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
        Job(
            name="amfi_nav",
            description="Fetches AMFI's NAVAll.txt when it has changed, keeps the file, stores "
            "every scheme and NAV, and checks the result.",
            # The plan's evening and next-morning slots. Each run records how many schemes had
            # the day's NAV, which shows when AMFI really publishes.
            schedule="30 7,10,21,23 * * *",
            run=amfi_nav,
            catch_up=timedelta(hours=2),
        ),
    )
}
