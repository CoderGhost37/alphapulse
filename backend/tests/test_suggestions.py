"""Suggestions built from rule events and data-health findings, and Kushagra's moves on them."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from conftest import FakeClock
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_rules import DAYS, LEVEL, add_instrument, cross_rule, evening, up_crossings

from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.models import (
    Account,
    AlertEvent,
    AuditLog,
    Instrument,
    JobRun,
    Lot,
    Notification,
    ProviderStatus,
    Suggestion,
    Transaction,
)
from alphapulse.models.enums import (
    AccountKind,
    JobStatus,
    JobTrigger,
    LoginStatus,
    NotificationChannel,
    NotificationStatus,
    Provider,
    Source,
    SuggestionKind,
    SuggestionState,
    TransactionType,
)
from alphapulse.rules import store as rules
from alphapulse.rules.conditions import Direction, PriceCross
from alphapulse.rules.evaluate import evaluate
from alphapulse.suggestions import store
from alphapulse.suggestions.build import build
from alphapulse.suggestions.store import InvalidMoveError, MoveRefusedError, shown

D = Decimal
NOW = evening(DAYS[-1])


def hold(session: Session, instrument: Instrument) -> None:
    account = Account(kind=AccountKind.DEMAT, institution="Groww", number="1")
    session.add(account)
    session.flush()
    buy = Transaction(
        account_id=account.id,
        instrument_id=instrument.id,
        type=TransactionType.BUY,
        source=Source.MANUAL,
        source_ref="t1",
        trade_date=DAYS[0],
        quantity=D(10),
        price=D(110),
        amount=D(1100),
    )
    session.add(buy)
    session.flush()
    session.add(
        Lot(
            account_id=account.id,
            instrument_id=instrument.id,
            acquired_on=DAYS[0],
            original_quantity=D(10),
            remaining_quantity=D(10),
            unit_cost=D(110),
            transaction_id=buy.id,
        )
    )
    session.flush()


def suggestions(session: Session) -> list[Suggestion]:
    return list(session.scalars(select(Suggestion).order_by(Suggestion.id)))


def fail(session: Session, job: str, at: datetime, error: str = "RuntimeError: boom") -> JobRun:
    run = JobRun(
        job_name=job,
        trigger=JobTrigger.MANUAL,
        requested_at=at,
        started_at=at,
        finished_at=at,
        status=JobStatus.FAILED,
        error=error,
    )
    session.add(run)
    session.flush()
    return run


def succeed(session: Session, job: str, at: datetime) -> None:
    session.add(
        JobRun(
            job_name=job,
            trigger=JobTrigger.MANUAL,
            requested_at=at,
            started_at=at,
            finished_at=at,
            status=JobStatus.SUCCEEDED,
            rows_changed=0,
        )
    )
    session.flush()


def test_each_rule_event_becomes_one_suggestion_and_building_again_adds_none(
    session: Session,
) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    rules.create(session, cross_rule(abc), now=evening(DAYS[0]) - timedelta(hours=8))
    evaluate(session, NOW)
    fired = session.scalars(select(AlertEvent).order_by(AlertEvent.session)).all()
    assert [e.session for e in fired] == up_crossings(DAYS[0], DAYS[-1])

    assert build(session, NOW, JOBS.keys()) == len(fired)
    built = suggestions(session)
    assert [s.alert_event_id for s in built] == [e.id for e in fired]
    first = built[0]
    assert first.kind is SuggestionKind.RULE
    assert first.state is SuggestionState.OPEN
    assert first.headline == "Close above 115.5 fired for ABC"
    assert first.action == "Consider whether to buy ABC. Read the chart and your thesis first."
    sent = session.scalars(select(Notification).where(Notification.suggestion_id == first.id))
    assert [(n.channel, n.status, n.delivered_at) for n in sent] == [
        (NotificationChannel.IN_APP, NotificationStatus.DELIVERED, NOW)
    ]

    assert build(session, NOW + timedelta(minutes=5), JOBS.keys()) == 0
    evaluate(session, NOW + timedelta(hours=1))
    assert build(session, NOW + timedelta(hours=1), JOBS.keys()) == 0
    assert len(suggestions(session)) == len(fired)


def test_the_words_follow_the_signal_and_whether_the_name_is_held(session: Session) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    hold(session, abc)
    saved = evening(DAYS[0]) - timedelta(hours=8)
    rules.create(session, cross_rule(abc, name="Up"), now=saved)
    down = PriceCross(direction=Direction.DOWN, level=LEVEL)
    rules.create(session, cross_rule(abc, name="Down", condition=down), now=saved)
    evaluate(session, NOW)
    build(session, NOW, JOBS.keys())

    actions = {s.headline: s.action for s in suggestions(session)}
    assert actions["Up fired for ABC"] == (
        "Consider holding ABC, and whether the signal supports adding to it."
    )
    assert actions["Down fired for ABC"] == (
        "Consider trimming ABC. Check the position, your stop and the tax on its lots before "
        "you decide."
    )


def test_a_failed_job_brings_one_suggestion_until_it_is_dealt_with(session: Session) -> None:
    run = fail(session, "rules", NOW, "RuntimeError: no bars")
    fail(session, "a_job_since_removed", NOW)

    assert build(session, NOW, JOBS.keys()) == 1
    [found] = suggestions(session)
    assert found.kind is SuggestionKind.DATA_HEALTH
    assert found.headline == "The rules job failed"
    assert found.detail is not None
    detail = dict(found.detail)
    assert datetime.fromisoformat(detail.pop("failed_at")) == NOW
    assert detail == {
        "reason": "job_failed",
        "job": "rules",
        "run_id": run.id,
        "error": "RuntimeError: no bars",
    }

    # Failing again while the first is open adds nothing.
    fail(session, "rules", NOW + timedelta(hours=1))
    assert build(session, NOW + timedelta(hours=1), JOBS.keys()) == 0

    # Once it is dealt with, the next build sees the job still failing.
    store.dismiss(session, found.id, now=NOW + timedelta(hours=2))
    assert build(session, NOW + timedelta(hours=2), JOBS.keys()) == 1
    latest = suggestions(session)[-1]
    store.act(session, latest.id, "Reran it", now=NOW + timedelta(hours=3))

    # A job that has since succeeded needs nothing.
    succeed(session, "rules", NOW + timedelta(hours=4))
    assert build(session, NOW + timedelta(hours=4), JOBS.keys()) == 0
    assert len(suggestions(session)) == 2


def login(session: Session, status: LoginStatus, expires_at: datetime) -> None:
    session.merge(
        ProviderStatus(
            provider=Provider.UPSTOX,
            status=status,
            checked_at=NOW,
            expires_at=expires_at,
            http_status=200 if status in (LoginStatus.OK, LoginStatus.EXPIRING) else 401,
        )
    )
    session.flush()


def test_an_expiring_upstox_token_is_reminded_at_14_3_and_1_days_and_on_the_day(
    session: Session,
) -> None:
    expires_at = NOW + timedelta(days=20)
    login(session, LoginStatus.OK, expires_at)
    assert build(session, NOW, JOBS.keys()) == 0

    headlines = []
    for days_before in (14, 10, 3, 2, 1, 0):
        at = expires_at - timedelta(days=days_before, hours=1)
        login(session, LoginStatus.EXPIRING, expires_at)
        build(session, at, JOBS.keys())
        build(session, at, JOBS.keys())
        headlines = [s.headline for s in suggestions(session)]
    assert headlines == [
        "The Upstox token expires within 14 days",
        "The Upstox token expires within 3 days",
        "The Upstox token expires by tomorrow",
        "The Upstox token expires today",
    ]
    reminder = suggestions(session)[0]
    assert reminder.detail is not None
    assert reminder.detail["days_left"] == 14
    assert reminder.action.startswith("Generate a new Analytics Token")

    # Expired or refused, the token check's failed run says so instead.
    login(session, LoginStatus.REJECTED, expires_at)
    assert build(session, expires_at - timedelta(hours=2), JOBS.keys()) == 0
    login(session, LoginStatus.EXPIRING, expires_at)
    assert build(session, expires_at + timedelta(minutes=1), JOBS.keys()) == 0


def open_suggestion(session: Session) -> Suggestion:
    fail(session, "rules", NOW)
    build(session, NOW, JOBS.keys())
    return suggestions(session)[0]


def test_a_snooze_hides_it_until_its_time_and_must_be_in_the_future(session: Session) -> None:
    found = open_suggestion(session)
    with pytest.raises(InvalidMoveError, match="in the future"):
        store.snooze(session, found.id, NOW, now=NOW)

    until = NOW + timedelta(days=1)
    store.snooze(session, found.id, until, now=NOW)
    assert (found.state, found.snoozed_until) == (SuggestionState.SNOOZED, until)
    assert shown(found, until - timedelta(seconds=1)) is SuggestionState.SNOOZED
    assert shown(found, until) is SuggestionState.OPEN

    # A woken snooze can be snoozed again or dismissed.
    store.snooze(session, found.id, until + timedelta(days=7), now=until)
    store.dismiss(session, found.id, now=until + timedelta(hours=1))
    assert (found.state, found.snoozed_until) == (SuggestionState.DISMISSED, None)


def test_a_dismissed_or_acted_suggestion_cannot_move(session: Session) -> None:
    found = open_suggestion(session)
    store.dismiss(session, found.id, now=NOW)
    with pytest.raises(MoveRefusedError, match="was dismissed, so it cannot be marked acted"):
        store.act(session, found.id, None, now=NOW)
    with pytest.raises(MoveRefusedError):
        store.snooze(session, found.id, NOW + timedelta(days=1), now=NOW)

    fail(session, "rules", NOW + timedelta(hours=1))
    build(session, NOW + timedelta(hours=1), JOBS.keys())
    second = suggestions(session)[-1]
    store.act(session, second.id, "  Restarted the worker.  ", now=NOW + timedelta(hours=2))
    assert (second.state, second.note) == (SuggestionState.ACTED, "Restarted the worker.")
    with pytest.raises(MoveRefusedError, match="was acted, so it cannot be dismissed"):
        store.dismiss(session, second.id, now=NOW + timedelta(hours=3))
    with pytest.raises(InvalidMoveError, match="Keep it to 1,000"):
        store.act(session, open_suggestion_again(session).id, "x" * 1001, now=NOW)


def open_suggestion_again(session: Session) -> Suggestion:
    fail(session, "daily_bars", NOW)
    build(session, NOW, JOBS.keys())
    return suggestions(session)[-1]


def test_every_move_is_audited_with_before_and_after(session: Session) -> None:
    found = open_suggestion(session)
    until = NOW + timedelta(days=7)
    store.snooze(session, found.id, until, now=NOW)
    store.act(session, found.id, "Reran it", now=NOW + timedelta(hours=1))

    audited = session.scalars(
        select(AuditLog).where(AuditLog.entity_type == "suggestion").order_by(AuditLog.id)
    ).all()
    assert [(a.action, a.entity_id, a.actor) for a in audited] == [
        ("suggestion_snooze", str(found.id), "user"),
        ("suggestion_act", str(found.id), "user"),
    ]
    assert audited[0].before == {"state": "open", "snoozed_until": None, "note": None}
    assert audited[0].after == {
        "state": "snoozed",
        "snoozed_until": until.isoformat(),
        "note": None,
    }
    assert audited[1].after == {"state": "acted", "snoozed_until": None, "note": "Reran it"}


def test_the_suggestions_job_builds_in_its_own_run(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        fail(session, "daily_bars", NOW)
        session.commit()
    result = Runner(clean_ops, clock=FakeClock(NOW)).run_now(JOBS["suggestions"])
    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1)
    with Session(clean_ops) as session:
        assert [s.headline for s in suggestions(session)] == ["The daily_bars job failed"]
