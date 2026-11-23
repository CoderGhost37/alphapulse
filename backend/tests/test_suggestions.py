"""Suggestions built from rule events and data-health findings, and Kushagra's moves on them."""

import json
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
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
from alphapulse.settings import Settings
from alphapulse.suggestions import store
from alphapulse.suggestions.build import build
from alphapulse.suggestions.channels import WHERE, deliver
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

    assert build(session, NOW, JOBS) == len(fired)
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

    assert build(session, NOW + timedelta(minutes=5), JOBS) == 0
    evaluate(session, NOW + timedelta(hours=1))
    assert build(session, NOW + timedelta(hours=1), JOBS) == 0
    assert len(suggestions(session)) == len(fired)


def test_the_words_follow_the_signal_and_whether_the_name_is_held(session: Session) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    hold(session, abc)
    saved = evening(DAYS[0]) - timedelta(hours=8)
    rules.create(session, cross_rule(abc, name="Up"), now=saved)
    down = PriceCross(direction=Direction.DOWN, level=LEVEL)
    rules.create(session, cross_rule(abc, name="Down", condition=down), now=saved)
    evaluate(session, NOW)
    build(session, NOW, JOBS)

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

    assert build(session, NOW, JOBS) == 1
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
        "blocks_picks": False,
    }

    # Failing again while the first is open adds nothing.
    fail(session, "rules", NOW + timedelta(hours=1))
    assert build(session, NOW + timedelta(hours=1), JOBS) == 0

    # Once it is dealt with, the next build sees the job still failing.
    store.dismiss(session, found.id, now=NOW + timedelta(hours=2))
    assert build(session, NOW + timedelta(hours=2), JOBS) == 1
    latest = suggestions(session)[-1]
    store.act(session, latest.id, "Reran it", now=NOW + timedelta(hours=3))

    # A job that has since succeeded needs nothing.
    succeed(session, "rules", NOW + timedelta(hours=4))
    assert build(session, NOW + timedelta(hours=4), JOBS) == 0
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
    assert build(session, NOW, JOBS) == 0

    headlines = []
    for days_before in (14, 10, 3, 2, 1, 0):
        at = expires_at - timedelta(days=days_before, hours=1)
        login(session, LoginStatus.EXPIRING, expires_at)
        build(session, at, JOBS)
        build(session, at, JOBS)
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
    assert build(session, expires_at - timedelta(hours=2), JOBS) == 0
    login(session, LoginStatus.EXPIRING, expires_at)
    assert build(session, expires_at + timedelta(minutes=1), JOBS) == 0


def open_suggestion(session: Session) -> Suggestion:
    fail(session, "rules", NOW)
    build(session, NOW, JOBS)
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
    build(session, NOW + timedelta(hours=1), JOBS)
    second = suggestions(session)[-1]
    store.act(session, second.id, "  Restarted the worker.  ", now=NOW + timedelta(hours=2))
    assert (second.state, second.note) == (SuggestionState.ACTED, "Restarted the worker.")
    with pytest.raises(MoveRefusedError, match="was acted, so it cannot be dismissed"):
        store.dismiss(session, second.id, now=NOW + timedelta(hours=3))
    with pytest.raises(InvalidMoveError, match="Keep it to 1,000"):
        store.act(session, open_suggestion_again(session).id, "x" * 1001, now=NOW)


def open_suggestion_again(session: Session) -> Suggestion:
    fail(session, "daily_bars", NOW)
    build(session, NOW, JOBS)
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


TELEGRAM_TOKEN = "123456789:AAfake-telegram_bot-token-for-tests0000"  # gitleaks:allow
CHAT_ID = 4242


class FakeTelegram:
    """Takes every message until told to refuse; records each text it was sent."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.refusal: httpx2.Response | None = None

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        body = json.loads(request.content)
        assert body["chat_id"] == CHAT_ID
        self.texts.append(body["text"])
        return self.refusal or httpx2.Response(200, json={"ok": True, "result": {}})


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def telegram_on(tmp_path: Path) -> Settings:
    path = tmp_path / "telegram_bot_token"
    path.write_text(f"{TELEGRAM_TOKEN}\n")
    return Settings(telegram_bot_token_file=path, telegram_chat_id=str(CHAT_ID))


def sent(session: Session, channel: NotificationChannel) -> list[tuple[str, str | None]]:
    rows = session.scalars(
        select(Notification).where(Notification.channel == channel).order_by(Notification.id)
    )
    return [(row.status.value, row.detail) for row in rows]


def copy(session: Session, settings: Settings, telegram: FakeTelegram, at: datetime) -> int:
    return deliver(session, settings, at, transport=httpx2.MockTransport(telegram))


def test_an_expiring_token_reminder_is_copied_to_telegram_once(
    session: Session, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    expires_at = datetime(2027, 9, 3, 3, 30, tzinfo=NOW.tzinfo)
    at = expires_at - timedelta(days=14, hours=1)
    login(session, LoginStatus.EXPIRING, expires_at)
    build(session, at, JOBS)

    assert copy(session, telegram_on, telegram, at) == 1
    assert copy(session, telegram_on, telegram, at + timedelta(minutes=5)) == 0
    assert telegram.texts == [
        "The Upstox token expires within 14 days\n\n"
        "It expires on 3 Sep 2027 at 03:30 IST.\n\n"
        "Generate a new Analytics Token on the Upstox developer page, replace the token file "
        "on the server, then run the token check on System.\n\n" + WHERE
    ]
    assert sent(session, NotificationChannel.TELEGRAM) == [("delivered", None)]
    assert sent(session, NotificationChannel.IN_APP) == [("delivered", None)]


def test_a_rule_suggestion_and_a_failed_job_are_copied_without_the_error(
    session: Session, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    rules.create(session, cross_rule(abc), now=evening(DAYS[0]) - timedelta(hours=8))
    evaluate(session, NOW)
    fail(session, "daily_bars", NOW, error="RuntimeError: boom at 10.50")
    added = build(session, NOW, JOBS)

    assert copy(session, telegram_on, telegram, NOW) == added
    assert telegram.texts[0] == (
        "Close above 115.5 fired for ABC\n\n"
        "Consider whether to buy ABC. Read the chart and your thesis first.\n\n" + WHERE
    )
    assert telegram.texts[-1] == (
        "The daily_bars job failed\n\n"
        "Open the job on System, read the error and fix what it names, then run the job "
        "again.\n\n" + WHERE
    )
    assert all("boom" not in text for text in telegram.texts)


def test_a_refused_message_is_recorded_and_goes_again_on_the_next_run(
    session: Session, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    fail(session, "daily_bars", NOW)
    fail(session, "groww_holdings", NOW)
    build(session, NOW, JOBS)
    telegram.refusal = httpx2.Response(
        403, json={"ok": False, "description": "Forbidden: bot was blocked by the user"}
    )

    # It stops at the first refusal, so a Telegram that is down costs one request a run.
    assert copy(session, telegram_on, telegram, NOW) == 1
    assert len(telegram.texts) == 1
    assert sent(session, NotificationChannel.TELEGRAM) == [
        ("failed", "Telegram answered HTTP 403: Forbidden: bot was blocked by the user")
    ]

    telegram.refusal = None
    later = NOW + timedelta(minutes=5)
    assert copy(session, telegram_on, telegram, later) == 2
    assert sent(session, NotificationChannel.TELEGRAM) == [("delivered", None)] * 2
    rows = session.scalars(select(Notification).order_by(Notification.id)).all()
    assert {row.delivered_at for row in rows if row.channel is NotificationChannel.TELEGRAM} == {
        later
    }


def test_only_open_suggestions_of_the_last_day_are_copied(
    session: Session, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    fail(session, "daily_bars", NOW)
    fail(session, "groww_holdings", NOW)
    build(session, NOW, JOBS)
    first, second = suggestions(session)
    store.dismiss(session, first.id, now=NOW)

    assert copy(session, telegram_on, telegram, NOW + timedelta(hours=24)) == 0
    assert copy(session, telegram_on, telegram, NOW + timedelta(hours=23)) == 1
    assert telegram.texts == [f"{second.headline}\n\n{second.action}\n\n" + WHERE]


def test_telegram_off_sends_nothing_and_half_set_says_so_on_one_suggestion(
    session: Session, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    fail(session, "daily_bars", NOW)
    fail(session, "rules", NOW)
    build(session, NOW, JOBS)

    assert copy(session, Settings(), telegram, NOW) == 0
    assert sent(session, NotificationChannel.TELEGRAM) == []

    half = telegram_on.model_copy(update={"telegram_chat_id": None})
    assert copy(session, half, telegram, NOW) == 1
    assert telegram.texts == []
    assert sent(session, NotificationChannel.TELEGRAM) == [
        ("failed", "TELEGRAM_CHAT_ID is not set.")
    ]


def test_a_large_evening_goes_out_ten_a_run(
    session: Session, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    for n in range(3):
        company = add_instrument(session, f"INE000A0101{n}", f"C{n}")
        rules.create(
            session,
            cross_rule(company, name=f"Close above 115.5 on C{n}"),
            now=evening(DAYS[0]) - timedelta(hours=8),
        )
    evaluate(session, NOW)
    added = build(session, NOW, JOBS)
    assert added > 10

    assert copy(session, telegram_on, telegram, NOW) == 10
    assert copy(session, telegram_on, telegram, NOW + timedelta(minutes=5)) == added - 10
    assert len(telegram.texts) == added
    assert sent(session, NotificationChannel.TELEGRAM) == [("delivered", None)] * added


def test_a_detail_it_cannot_read_still_sends_the_headline_and_action(
    session: Session, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    fail(session, "daily_bars", NOW)
    build(session, NOW, JOBS)
    (found,) = suggestions(session)
    found.detail = {"reason": "from_a_later_version"}
    session.flush()

    assert copy(session, telegram_on, telegram, NOW) == 1
    assert telegram.texts == [f"{found.headline}\n\n{found.action}\n\n" + WHERE]


def test_the_job_keeps_its_suggestions_when_telegram_cannot_be_used(
    clean_ops: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Half set, so the job reaches no network: the token file without the chat id.
    path = tmp_path / "telegram_bot_token"
    path.write_text(f"{TELEGRAM_TOKEN}\n")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN_FILE", str(path))
    with Session(clean_ops) as session:
        fail(session, "daily_bars", NOW)
        session.commit()

    result = Runner(clean_ops, clock=FakeClock(NOW)).run_now(JOBS["suggestions"])

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 2)
    with Session(clean_ops) as session:
        assert [s.headline for s in suggestions(session)] == ["The daily_bars job failed"]
        assert sent(session, NotificationChannel.TELEGRAM) == [
            ("failed", "TELEGRAM_CHAT_ID is not set.")
        ]
