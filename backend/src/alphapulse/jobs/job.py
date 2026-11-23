"""What a job is, what it is handed when it runs, and the slot maths for its IST schedule."""

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cached_property

from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.combining import OrTrigger
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.market_calendar import Calendar

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobFailure:
    job_name: str
    run_id: int
    error: str
    failed_at: datetime


# Told about every failed run, including one closed as stale. The `suggestions` job reads
# failures from `job_run` itself, so this only logs. It must not raise; if it does, the runner
# logs that and carries on.
FailureHook = Callable[[JobFailure], None]


def log_failure(failure: JobFailure) -> None:
    log.error(
        "job run failed",
        extra={"job": failure.job_name, "run_id": failure.run_id, "reason": failure.error},
    )


def report_failure(hook: FailureHook, failure: JobFailure) -> None:
    try:
        hook(failure)
    except Exception:
        log.exception("failure hook raised", extra={"job": failure.job_name})


@dataclass(frozen=True)
class JobContext:
    # The `job_run` row this run writes, for records that point back at their run.
    run_id: int
    # Committed together with the run's success, rolled back if the job raises.
    session: Session
    started_at: datetime
    scheduled_for: datetime | None
    on_failure: FailureHook

    @property
    def engine(self) -> Engine:
        """For a job that commits part way through. The runner pins `session` to the one
        connection that holds the job's lock, so each step opens its own session on this.
        """
        bind = self.session.get_bind()
        return bind if isinstance(bind, Engine) else bind.engine


@dataclass(frozen=True)
class Job:
    name: str
    description: str
    # A crontab line read in IST, such as "30 21 * * *" for 21:30 IST daily, or several joined
    # by "; ", which run at every slot of any of them.
    schedule: str
    # Does the work and returns how many rows it changed.
    run: Callable[[JobContext], int]
    trading_days_only: bool = False
    # When set, a worker that starts within this long after a slot it missed runs that slot.
    catch_up: timedelta | None = None
    # The fund picks are wrong or stale while it fails, so its failure reaches Telegram.
    blocks_picks: bool = False

    @cached_property
    def trigger(self) -> BaseTrigger:
        lines = [
            CronTrigger.from_crontab(line.strip(), timezone=IST)
            for line in self.schedule.split(";")
        ]
        return lines[0] if len(lines) == 1 else OrTrigger(lines)

    def runs_on(self, slot: datetime, calendar: Calendar) -> bool:
        return not self.trading_days_only or calendar.is_trading_day(slot.astimezone(IST).date())

    def _slots_after(self, start: datetime) -> Iterator[datetime]:
        slot = self.trigger.get_next_fire_time(None, start + timedelta(microseconds=1))
        while slot is not None:
            yield slot
            slot = self.trigger.get_next_fire_time(None, slot + timedelta(microseconds=1))

    def latest_slot(
        self, now: datetime, lookback: timedelta, calendar: Calendar
    ) -> datetime | None:
        """The last slot in (now - lookback, now] that the job runs on."""
        latest = None
        for slot in self._slots_after(now - lookback):
            if slot > now:
                break
            if self.runs_on(slot, calendar):
                latest = slot
        return latest

    def next_slot(self, now: datetime, calendar: Calendar) -> datetime | None:
        """The first slot after `now` that the job runs on, looking up to 31 days ahead."""
        for slot in self._slots_after(now):
            if slot > now + timedelta(days=31):
                return None
            if self.runs_on(slot, calendar):
                return slot
        return None
