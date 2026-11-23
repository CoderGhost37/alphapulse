"""The `suggestions` job: a suggestion for each new rule event and data-health finding, sent on
every channel. Each suggestion's `key` names its source, so building again adds nothing:

- `alert_event:<id>`: each rule event, whenever it fired and whatever became of the rule.
- `job_run:<id>`: a registered job whose latest finished run failed, unless a suggestion about
  that job is still open or snoozed. Once that one is dismissed or acted on, a later failed run
  brings a new one.
- `login_expiring:upstox:<expiry day>:<reminder>`: the Upstox token, accepted at its latest
  check, within 14, 3 or 1 days of its expiry, or expiring today. A token that has expired, or
  that Upstox refused, fails the `upstox_token_check` run, which brings a `job_run` suggestion.
- `input_due:<input>:<period>`: a file only Kushagra can supply has fallen due
  (`suggestions.inputs`), unless a reminder for that input is still open or snoozed.
- `action_pending:<instrument>:<type>:<ex-date>`: a listed split or bonus needs confirmation.
  An action that no longer needs confirmation closes any live reminder.
- `fund_picks:<month>:<file>`: the current month of fund holdings, by the first 12 hex digits
  of its file's SHA-256, once Groww has synced within `PICKS_SYNC_DAYS`. A newer file or month
  closes the live digest, so the inbox holds one.
- `picks_price:<month>:<level>:<isin>`: a fund pick he would buy or add today traded at a good
  price or back in range (`picks.prices`), once per stock, level and fund month. Built by the
  `picks_prices` job rather than this one, so it reaches Telegram within the minute.

`picks.message.key` makes every fund picks key.

The words are fixed per condition and say what to consider, never an order. They carry no
figures: the screen shows the event's inputs, the finding's detail or the fund picks digest
through its formatters.
"""

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from redis import Redis
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import broker_book
from alphapulse.jobs.job import Job, JobContext
from alphapulse.ledger.actions import pending
from alphapulse.ledger.rebuild import day_text
from alphapulse.live import Live, LiveReader
from alphapulse.lots.store import InstrumentHolding, first_held, holdings
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import AlertEvent, Instrument, JobRun, Lot, ProviderStatus, Suggestion
from alphapulse.models.enums import (
    AlertTrigger,
    JobStatus,
    LoginStatus,
    Provider,
    RuleCondition,
    SuggestionKind,
    SuggestionState,
)
from alphapulse.picks import message, prices, read
from alphapulse.picks.digest import PicksDigest, digest
from alphapulse.settings import Settings
from alphapulse.suggestions import inputs
from alphapulse.suggestions.channels import deliver, notify
from alphapulse.suggestions.health import ActionPending, InputDue, JobFailed, LoginExpiring
from alphapulse.suggestions.store import ACTION_PREFIX, LIVE, action_key, resolve
from alphapulse.upstox.token_check import REMINDER_DAYS, days_left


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
# Without a recent Groww sync the digest would tell him to buy what he already owns. Three days
# covers a long weekend, since Groww syncs on trading days only.
PICKS_SYNC_DAYS = 3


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
        if event.trigger is AlertTrigger.STOP:
            headline = f"{name} reached the stop in {event.rule['name']}"
            action = "Review the trade price, the saved stop and your position."
        else:
            headline = f"{event.rule['name']} fired for {name}"
            action = ACTIONS[lean(event.rule), event.instrument_id in held].format(name=name)
        suggestion = _new(
            SuggestionKind.RULE,
            f"alert_event:{event.id}",
            headline,
            action,
            now,
        )
        suggestion.alert_event_id = event.id
        _add(session, suggestion, now)
    return len(rows)


def _exists(session: Session, key: str) -> bool:
    return session.scalar(select(Suggestion.id).where(Suggestion.key == key)) is not None


def _failed_jobs(session: Session, now: datetime, jobs: Mapping[str, Job]) -> int:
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
            job=run.job_name,
            run_id=run.id,
            error=run.error,
            failed_at=run.finished_at,
            blocks_picks=jobs[run.job_name].blocks_picks,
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


def _inputs_due(session: Session, now: datetime, amc_store: Path | None) -> int:
    added = 0
    for due in inputs.due(session, now, amc_store):
        key = f"input_due:{due.input.value}:{due.period}"
        live = session.scalar(
            select(Suggestion.id).where(
                Suggestion.kind == SuggestionKind.DATA_HEALTH,
                Suggestion.detail["reason"].astext == "input_due",
                Suggestion.detail["input"].astext == due.input.value,
                Suggestion.state.in_(LIVE),
            )
        )
        if live is not None or _exists(session, key):
            continue
        suggestion = _new(SuggestionKind.DATA_HEALTH, key, due.headline, due.action, now)
        detail = InputDue(input=due.input.value, period=due.period, items=list(due.items))
        suggestion.detail = detail.model_dump(mode="json")
        _add(session, suggestion, now)
        added += 1
    return added


def _actions_pending(session: Session, now: datetime) -> int:
    starts: dict[int, date] = {}
    for holding in holdings(session):
        if isinstance(holding, InstrumentHolding):
            start = first_held(session, holding)
            if start is not None:
                starts[holding.instrument_id] = min(start, starts.get(holding.instrument_id, start))

    today = now.astimezone(IST).date()
    pending_keys = set()
    added = 0
    for instrument in session.scalars(select(Instrument).where(Instrument.id.in_(starts))):
        name = instrument.symbol or instrument.name
        for item in pending(
            session, instrument.id, first_held_on=starts[instrument.id], today=today
        ):
            key = action_key(instrument.id, item.type, item.ex_date)
            pending_keys.add(key)
            if _exists(session, key):
                continue
            detail = ActionPending(
                isin=instrument.isin,
                type=item.type,
                ex_date=item.ex_date,
                ratio_from=item.ratio_from,
                ratio_to=item.ratio_to,
                source=item.source,
                dispute=item.dispute,
            )
            suggestion = _new(
                SuggestionKind.DATA_HEALTH,
                key,
                f"Review {name}'s {item.type.value} with ex-date {day_text(item.ex_date)}",
                "Check the terms and confirm the action. Until it is confirmed, the holding's "
                "value and tax preview may use the wrong share count.",
                now,
            )
            suggestion.detail = detail.model_dump(mode="json")
            _add(session, suggestion, now)
            added += 1

    live = session.scalars(
        select(Suggestion.key).where(
            Suggestion.key.startswith(ACTION_PREFIX), Suggestion.state.in_(LIVE)
        )
    )
    for key in set(live) - pending_keys:
        resolve(session, key, "The action is no longer pending.", now)
    return added


def _fund_picks(session: Session, now: datetime) -> int:
    month = read.current_month(session)
    if month is None:
        return 0
    if _exists(session, message.digest_key(month.month, month.file_sha256)):
        return 0
    broker = broker_book(session)
    if broker is not None and now.astimezone(IST).date() - broker.as_of > timedelta(
        days=PICKS_SYNC_DAYS
    ):
        return 0
    today = read.today(session, now)
    if today is None:
        return 0
    live = session.scalars(
        select(Suggestion.key).where(
            Suggestion.kind == SuggestionKind.FUND_PICKS,
            Suggestion.detail["message"].astext == "digest",
            Suggestion.state.in_(LIVE),
        )
    )
    for old in list(live):
        resolve(session, old, "A newer list replaced this one.", now)
    detail = digest(today)
    headline, action = message.words(detail)
    suggestion = _new(SuggestionKind.FUND_PICKS, message.key(detail), headline, action, now)
    suggestion.detail = detail.model_dump(mode="json")
    _add(session, suggestion, now)
    return 1


def price_alerts(session: Session, live: LiveReader, now: datetime) -> int:
    """Adds each fund picks price alert due at `now`, in the caller's transaction. Nothing
    unless the feed is live. Returns the alerts added.
    """
    status = live.status()
    if status is None or not isinstance(status.phase, Live):
        return 0
    quotes = live.quotes()
    today = read.today(session, now)
    # Yesterday's holdings may miss a stock he bought since, and the alert would tell him to
    # buy it again. A failed morning sync already reaches him as a failed job.
    if today is None or today.holdings_as_of != now.astimezone(IST).date():
        return 0
    month = today.consensus.month.month
    this_month = (
        Suggestion.kind == SuggestionKind.FUND_PICKS,
        Suggestion.detail["month"].astext == month.isoformat(),
    )
    latest_digest = session.scalar(
        select(Suggestion.detail)
        .where(*this_month, Suggestion.detail["message"].astext == "digest")
        .order_by(Suggestion.id.desc())
        .limit(1)
    )
    waiting = (
        frozenset()
        if latest_digest is None
        else PicksDigest.model_validate(latest_digest).waiting()
    )
    sent = set(session.scalars(select(Suggestion.key).where(*this_month)))
    alerts = prices.due(
        month,
        today.advice,
        today.context.month_ranges,
        waiting,
        quotes,
        load_calendar(session),
        now,
        sent,
    )
    for alert in alerts:
        headline, action = message.words(alert)
        suggestion = _new(SuggestionKind.FUND_PICKS, message.key(alert), headline, action, now)
        suggestion.detail = alert.model_dump(mode="json")
        _add(session, suggestion, now)
    return len(alerts)


def build(
    session: Session, now: datetime, jobs: Mapping[str, Job], *, amc_store: Path | None = None
) -> int:
    """Add every suggestion not yet built, in the caller's transaction. `jobs` are the
    registered jobs, whose failures count, and `amc_store` the mutual fund consensus store the
    AMC reminder reads. Returns the suggestions added.
    """
    return (
        _from_events(session, now)
        + _failed_jobs(session, now, jobs)
        + _expiring_login(session, now)
        + _inputs_due(session, now, amc_store)
        + _actions_pending(session, now)
        + _fund_picks(session, now)
    )


def build_suggestions(context: JobContext) -> int:
    # The registry imports this module for the job itself.
    from alphapulse.jobs.registry import JOBS

    # Built and committed before anything is sent, on a session of its own because the run's
    # session commits only with the run's success.
    settings = Settings()
    with Session(context.engine) as session:
        added = build(session, context.started_at, JOBS, amc_store=settings.mf_consensus_dir)
        session.commit()
        return added + deliver(session, settings, context.started_at)


def picks_prices(context: JobContext) -> int:
    settings = Settings()
    redis = Redis.from_url(settings.redis_url, socket_timeout=5)
    try:
        # Its own session, as in build_suggestions: the alerts are committed before any is sent.
        with Session(context.engine) as session:
            added = price_alerts(session, LiveReader(redis), context.started_at)
            session.commit()
            return added + deliver(session, settings, context.started_at)
    finally:
        redis.close()
