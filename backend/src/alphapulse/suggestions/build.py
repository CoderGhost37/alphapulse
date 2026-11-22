"""The `suggestions` job: a suggestion for each new rule event and data-health finding, sent on
every channel. Each suggestion's `key` names its source, so building again adds nothing:

- `alert_event:<id>`: each rule event, whenever it fired and whatever became of the rule.
- `job_run:<id>`: a registered job whose latest finished run failed, unless a suggestion about
  that job is still open or snoozed. Once that one is dismissed or acted on, a later failed run
  brings a new one.
- `login_expiring:upstox:<expiry day>:<reminder>`: the Upstox token, accepted at its latest
  check, within 14, 3 or 1 days of its expiry, or expiring today. A token that has expired, or
  that Upstox refused, fails the `upstox_token_check` run, which brings a `job_run` suggestion.

The words are fixed per condition and say what to consider, never an order. They carry no
figures: the screen shows the event's inputs, or the finding's detail, through its formatters.
"""

from collections.abc import Collection, Mapping
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import AlertEvent, Instrument, JobRun, Lot, ProviderStatus, Suggestion
from alphapulse.models.enums import (
    JobStatus,
    LoginStatus,
    Provider,
    RuleCondition,
    SuggestionKind,
    SuggestionState,
)
from alphapulse.suggestions.channels import notify
from alphapulse.upstox.token_check import REMINDER_DAYS, days_left

LIVE = (SuggestionState.OPEN, SuggestionState.SNOOZED)


class Lean(StrEnum):
    """Which way a rule's signal points for the name it fired on."""

    UP = "up"
    DOWN = "down"
    NEITHER = "neither"


# What to consider, by the signal's lean and whether Kushagra holds the name.
ACTIONS: Mapping[tuple[Lean, bool], str] = {
    (Lean.DOWN, True): "Consider trimming {name}. Check the position, your stop and the tax on "
    "its lots before you decide.",
    (Lean.DOWN, False): "Consider waiting before you buy {name}: the signal points down.",
    (Lean.UP, True): "Consider holding {name}, and whether the signal supports adding to it.",
    (Lean.UP, False): "Consider whether to buy {name}. Read the chart and your thesis first.",
    (Lean.NEITHER, True): "Consider reviewing {name}. Check the news and the chart for what "
    "moved it.",
    (Lean.NEITHER, False): "Consider reviewing {name}. Check the news and the chart for what "
    "moved it.",
}
JOB_ACTION = "Open the job on System, read the error and fix what it names, then run the job again."
LOGIN_ACTION = (
    "Generate a new Analytics Token on the Upstox developer page, replace the token file on the "
    "server, then run the token check on System."
)
REMINDER_WORDS = {14: "within 14 days", 3: "within 3 days", 1: "by tomorrow", 0: "today"}


class _Detail(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class JobFailed(_Detail):
    reason: Literal["job_failed"] = "job_failed"
    job: str
    run_id: int
    # Redacted by the runner before it was stored.
    error: str
    failed_at: datetime


class LoginExpiring(_Detail):
    reason: Literal["login_expiring"] = "login_expiring"
    provider: Provider
    expires_at: datetime
    # IST calendar days left when the reminder was built.
    days_left: int
    checked_at: datetime


Health = Annotated[JobFailed | LoginExpiring, Field(discriminator="reason")]
HEALTH: TypeAdapter[Health] = TypeAdapter(Health)


def lean(rule: Mapping[str, Any]) -> Lean:
    """Read from the rule as the event stored it, so an event outlives later changes to its
    rule's parameters.
    """
    parameters = rule["parameters"]
    match RuleCondition(rule["condition"]):
        case RuleCondition.PRICE_CROSS | RuleCondition.EMA_CROSS | RuleCondition.MACD_CROSS:
            return Lean.UP if parameters["direction"] == "up" else Lean.DOWN
        case RuleCondition.NEAR_52W:
            return Lean.UP if parameters["extreme"] == "high" else Lean.DOWN
        case RuleCondition.RSI_REENTRY:
            return Lean.UP if parameters["zone"] == "oversold" else Lean.DOWN
        case RuleCondition.DRAWDOWN:
            return Lean.DOWN
        case RuleCondition.VOLUME_SPIKE:
            return Lean.NEITHER


def _add(session: Session, suggestion: Suggestion, now: datetime) -> None:
    session.add(suggestion)
    session.flush()
    notify(session, suggestion, now)


def _new(kind: SuggestionKind, key: str, headline: str, action: str, now: datetime) -> Suggestion:
    return Suggestion(
        kind=kind,
        key=key,
        headline=headline,
        action=action,
        created_at=now,
        state=SuggestionState.OPEN,
        state_changed_at=now,
    )


def _from_events(session: Session, now: datetime) -> int:
    held = set(
        session.scalars(
            select(Lot.instrument_id).where(
                Lot.instrument_id.is_not(None), Lot.remaining_quantity > 0
            )
        )
    )
    rows = session.execute(
        select(AlertEvent, Instrument)
        .join(Instrument, Instrument.id == AlertEvent.instrument_id)
        .outerjoin(Suggestion, Suggestion.alert_event_id == AlertEvent.id)
        .where(Suggestion.id.is_(None))
        .order_by(AlertEvent.session, AlertEvent.id)
    ).all()
    for event, instrument in rows:
        name = instrument.symbol or instrument.name
        suggestion = _new(
            SuggestionKind.RULE,
            f"alert_event:{event.id}",
            f"{event.rule['name']} fired for {name}",
            ACTIONS[lean(event.rule), event.instrument_id in held].format(name=name),
            now,
        )
        suggestion.alert_event_id = event.id
        _add(session, suggestion, now)
    return len(rows)


def _exists(session: Session, key: str) -> bool:
    return session.scalar(select(Suggestion.id).where(Suggestion.key == key)) is not None


def _failed_jobs(session: Session, now: datetime, jobs: Collection[str]) -> int:
    latest = session.scalars(
        select(JobRun)
        .where(JobRun.status.in_([JobStatus.SUCCEEDED, JobStatus.FAILED]))
        .ext(distinct_on(JobRun.job_name))
        .order_by(JobRun.job_name, JobRun.finished_at.desc(), JobRun.id.desc())
    ).all()
    added = 0
    for run in latest:
        if run.status is not JobStatus.FAILED or run.job_name not in jobs:
            continue
        key = f"job_run:{run.id}"
        live = session.scalar(
            select(Suggestion.id).where(
                Suggestion.kind == SuggestionKind.DATA_HEALTH,
                Suggestion.detail["job"].astext == run.job_name,
                Suggestion.state.in_(LIVE),
            )
        )
        if live is not None or _exists(session, key):
            continue
        if run.error is None or run.finished_at is None:
            raise RuntimeError(f"failed run {run.id} has no error or finish time")
        detail = JobFailed(
            job=run.job_name, run_id=run.id, error=run.error, failed_at=run.finished_at
        )
        suggestion = _new(
            SuggestionKind.DATA_HEALTH, key, f"The {run.job_name} job failed", JOB_ACTION, now
        )
        suggestion.detail = detail.model_dump(mode="json")
        _add(session, suggestion, now)
        added += 1
    return added


def _expiring_login(session: Session, now: datetime) -> int:
    status = session.get(ProviderStatus, Provider.UPSTOX)
    if status is None or status.status not in (LoginStatus.OK, LoginStatus.EXPIRING):
        return 0
    expires_at = status.expires_at
    if expires_at is None or now >= expires_at:
        return 0
    left = days_left(expires_at, now)
    due = [day for day in REMINDER_DAYS if day >= left]
    if not due:
        return 0
    reminder = min(due)
    key = f"login_expiring:upstox:{expires_at.astimezone(IST).date().isoformat()}:{reminder}"
    if _exists(session, key):
        return 0
    detail = LoginExpiring(
        provider=Provider.UPSTOX,
        expires_at=expires_at,
        days_left=left,
        checked_at=status.checked_at,
    )
    suggestion = _new(
        SuggestionKind.DATA_HEALTH,
        key,
        f"The Upstox token expires {REMINDER_WORDS[reminder]}",
        LOGIN_ACTION,
        now,
    )
    suggestion.detail = detail.model_dump(mode="json")
    _add(session, suggestion, now)
    return 1


def build(session: Session, now: datetime, jobs: Collection[str]) -> int:
    """Add every suggestion not yet built, in the caller's transaction. `jobs` names the
    registered jobs, whose failures count. Returns the suggestions added.
    """
    return (
        _from_events(session, now)
        + _failed_jobs(session, now, jobs)
        + _expiring_login(session, now)
    )


def build_suggestions(context: JobContext) -> int:
    # The registry imports this module for the job itself.
    from alphapulse.jobs.registry import JOBS

    return build(context.session, context.started_at, JOBS.keys())
