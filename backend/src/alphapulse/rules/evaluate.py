"""The `rules` job: every enabled rule over the stored daily bars of every name in its scope.

A rule watches a name from its first session on or after the later of two days: the day the
rule's version was saved, and the day the name came into scope (added to the watchlist, first
open lot bought, research started). The firing machine is replayed from that session through the
latest stored bar on every run, with indicators read over the whole stored history, and an event
is stored only for a fire on a session after the one the previous run evaluated. So a rerun, or
a run after Upstox restates old bars, never adds events in the past, and a run after missed
evenings catches up on each missed session.

Bars are read up to the run's IST day, so a run on a past clock sees only what that evening
would have seen. Funds (NAV rules) and live rules are not evaluated here.
"""

import bisect
import logging
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import (
    AlertEvent,
    AlertRule,
    AlertRuleState,
    Candidate,
    Instrument,
    Lot,
    WatchlistEntry,
)
from alphapulse.models.enums import CandidateState, RuleCadence, RuleScope
from alphapulse.rules.conditions import checks
from alphapulse.rules.engine import replay
from alphapulse.rules.store import condition_of, snapshot
from alphapulse.stored_bars import DailyBar, instrument_daily_bars

log = logging.getLogger(__name__)

NO_BARS = "No daily bars are stored for this name yet; the daily bars job fetches them."
IN_RESEARCH = (CandidateState.RESEARCHING, CandidateState.CANDIDATE)


@dataclass(frozen=True, slots=True)
class Subject:
    instrument_id: int
    # The day it came into the rule's scope.
    since: date


def _day(moment: datetime) -> date:
    return moment.astimezone(IST).date()


def subjects(session: Session, rule: AlertRule) -> list[Subject]:
    """The names a rule watches now, each with the day it came into scope."""
    match rule.scope:
        case RuleScope.INSTRUMENT:
            if rule.instrument_id is None:
                raise RuntimeError(f"rule {rule.id} has an instrument scope and no instrument")
            return [Subject(rule.instrument_id, date.min)]
        case RuleScope.WATCHLIST:
            entries = session.scalars(
                select(WatchlistEntry).where(
                    WatchlistEntry.removed_at.is_(None), WatchlistEntry.book == rule.book
                )
            )
            return [Subject(e.instrument_id, _day(e.added_at)) for e in entries]
        case RuleScope.HOLDINGS:
            rows = session.execute(
                select(Lot.instrument_id, func.min(Lot.acquired_on))
                .where(Lot.instrument_id.is_not(None), Lot.remaining_quantity > 0)
                .group_by(Lot.instrument_id)
            ).all()
            return [
                Subject(instrument_id, since)
                for instrument_id, since in rows
                if instrument_id is not None
            ]
        case RuleScope.CANDIDATES:
            candidates = session.scalars(select(Candidate).where(Candidate.state.in_(IN_RESEARCH)))
            return [Subject(c.instrument_id, _day(c.started_at)) for c in candidates]


@dataclass(slots=True)
class Outcome:
    events: int = 0
    states: int = 0


def _evaluate(
    session: Session,
    rule: AlertRule,
    subject: Subject,
    bars: list[DailyBar],
    now: datetime,
    run_id: int | None,
    snap: dict[str, Any],
) -> Outcome:
    outcome = Outcome()
    condition = condition_of(rule)
    starts_on = max(_day(rule.version_from), subject.since)
    days = [bar.day for bar in bars]
    start, end = bisect.bisect_left(days, starts_on), len(bars)
    answers = checks(condition, bars)
    result = replay(answers, start, end, rule.cooldown_sessions)

    prior = session.get(AlertRuleState, (rule.id, subject.instrument_id))
    already = None
    if prior is not None and prior.rule_version == rule.version and prior.starts_on == starts_on:
        already = prior.evaluated_through
    for fire in result.fires:
        day = bars[fire.index].day
        if already is not None and day <= already:
            continue
        if fire.check.evidence is None:
            raise RuntimeError("a fire has no evidence")
        inserted = session.scalar(
            insert(AlertEvent)
            .values(
                rule_id=rule.id,
                rule_version=rule.version,
                instrument_id=subject.instrument_id,
                session=day,
                recorded_at=now,
                job_run_id=run_id,
                rule=snap,
                evidence=fire.check.evidence().model_dump(mode="json"),
            )
            .on_conflict_do_nothing(constraint="uq_alert_event_dedupe")
            .returning(AlertEvent.id)
        )
        outcome.events += inserted is not None

    latest: dict[str, Any] | None = None
    reason: str | None = NO_BARS
    if bars:
        check = answers(end - 1)
        reason = check.reason
        if check.evidence is not None:
            latest, reason = check.evidence().model_dump(mode="json"), None
    values = {
        "rule_version": rule.version,
        "starts_on": starts_on,
        "evaluated_through": days[end - 1] if end > start else None,
        "phase": result.phase,
        "fired_on": None if result.fired_index is None else days[result.fired_index],
        "suppressed": result.suppressed,
        "latest": latest,
        "latest_reason": reason,
    }
    if prior is None:
        session.add(
            AlertRuleState(
                rule_id=rule.id, instrument_id=subject.instrument_id, updated_at=now, **values
            )
        )
        outcome.states += 1
    elif any(getattr(prior, key) != value for key, value in values.items()):
        for key, value in values.items():
            setattr(prior, key, value)
        prior.updated_at = now
        outcome.states += 1
    return outcome


def evaluate(session: Session, now: datetime, run_id: int | None = None) -> int:
    """Evaluate every enabled rule through the bars stored up to `now`'s IST day. Returns the
    events stored plus the states written.
    """
    today = _day(now)
    session.execute(
        delete(AlertRuleState).where(
            AlertRuleState.rule_id.in_(select(AlertRule.id).where(AlertRule.enabled.is_(False)))
        )
    )
    enabled = session.scalars(
        select(AlertRule)
        .where(AlertRule.enabled.is_(True), AlertRule.cadence == RuleCadence.END_OF_DAY)
        .order_by(AlertRule.id)
    ).all()
    bars: dict[int, list[DailyBar]] = {}
    total = Outcome()
    for rule in enabled:
        watched = subjects(session, rule)
        session.execute(
            delete(AlertRuleState).where(
                AlertRuleState.rule_id == rule.id,
                AlertRuleState.instrument_id.not_in([s.instrument_id for s in watched]),
            )
        )
        isin = (
            None
            if rule.instrument_id is None
            else session.get_one(Instrument, rule.instrument_id).isin
        )
        snap = snapshot(rule, isin)
        for subject in watched:
            if subject.instrument_id not in bars:
                bars[subject.instrument_id] = instrument_daily_bars(
                    session, subject.instrument_id, today
                )
            outcome = _evaluate(
                session, rule, subject, bars[subject.instrument_id], now, run_id, snap
            )
            total.events += outcome.events
            total.states += outcome.states
    session.flush()
    log.info(
        "rules evaluated",
        extra={"rules": len(enabled), "events": total.events, "states": total.states},
    )
    return total.events + total.states


def evaluate_rules(context: JobContext) -> int:
    return evaluate(context.session, context.started_at, context.run_id)
