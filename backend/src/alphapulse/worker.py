import logging
import signal
import threading
from datetime import timedelta

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.exc import SQLAlchemyError

from alphapulse.clock import IST
from alphapulse.db import create_db_engine
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.settings import Settings

log = logging.getLogger(__name__)

# APScheduler drops a slot it could not start within this long, so a slot it does start is
# always the latest one in ON_TIME and maps back to its exact scheduled time.
LATE_START_SECONDS = 30
ON_TIME = timedelta(seconds=60)


def build_scheduler(runner: Runner) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(
        timezone=IST,
        executors={"default": ThreadPoolExecutor(8)},
        # Overlapping slots reach the runner, which records them as skipped. APScheduler's own
        # limit would drop them without a trace.
        job_defaults={"coalesce": True, "max_instances": 4},
    )
    for job in JOBS.values():
        scheduler.add_job(
            runner.run_latest_slot,
            job.trigger,
            args=[job, ON_TIME],
            id=job.name,
            misfire_grace_time=LATE_START_SECONDS,
        )
    return scheduler


def run(settings: Settings) -> None:
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    # The runner logs each run; APScheduler's per-execution lines would only repeat it.
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    engine = create_db_engine(settings)
    runner = Runner(engine)
    scheduler = build_scheduler(runner)
    closed = runner.close_stale_runs()
    scheduler.start()
    for job in JOBS.values():
        if job.catch_up and settings.job_catch_up:
            scheduler.add_job(
                runner.run_latest_slot, args=[job, job.catch_up], misfire_grace_time=None
            )
    log.info("worker started", extra={"jobs": list(JOBS), "stale_runs_closed": closed})

    while not stop.wait(settings.job_poll_seconds):
        try:
            for run_id in runner.pending_run_ids():
                scheduler.add_job(runner.run_request, args=[run_id, JOBS], misfire_grace_time=None)
        except SQLAlchemyError:
            log.warning("could not read pending job requests", exc_info=True)

    scheduler.shutdown(wait=True)
    engine.dispose()
    log.info("worker stopped")
