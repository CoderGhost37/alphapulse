"""Alerts written once each into the Alerts inbox from the stored Today day and the feed's
quotes, then sent to Telegram and Grok Bot as Kushagra chose per alert type.
"""

import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

import httpx2
import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import listed_action
from picks_seed import groww
from pydantic import TypeAdapter
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_suggestions import CHAT_ID, TELEGRAM_TOKEN, FakeTelegram

from alphapulse.alerts import build as alerts
from alphapulse.alerts.detail import AlertType
from alphapulse.alerts.prefs import change_channel_prefs, channel_prefs, set_channel_prefs
from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.daily import rule, store
from alphapulse.daily.rule import Buy, BuyLater, Facts, Hold, MarketOrder, Sell, Stock
from alphapulse.jobs.job import JobContext, log_failure
from alphapulse.jobs.registry import JOBS
from alphapulse.live import FeedStatus, Quote, Symbol
from alphapulse.market_calendar import SpecialSession
from alphapulse.market_calendar_store import load_calendar, set_market_day
from alphapulse.models import DailyDay, Instrument, Notification, Suggestion
from alphapulse.models.enums import (
    AssetClass,
    ListedAction,
    NotificationChannel,
    NotificationStatus,
    SuggestionKind,
    SuggestionState,
)
from alphapulse.settings import Settings
from alphapulse.suggestions.build import build
from alphapulse.suggestions.channels import GROK_BATCH, deliver, deliver_grok

D = Decimal
TODAY = date(2026, 12, 31)
SESSION = date(2026, 12, 30)
URL = "https://grok.example/hooks/routine"
SECRET = "k" * 48


def at(hour: int, minute: int = 0, day: date = TODAY) -> datetime:
    return datetime.combine(day, time(hour, minute), IST)


def instrument(session: Session, n: int) -> Stock:
    row = Instrument(
        isin=f"INE{n:09d}", symbol=f"S{n}", name=f"Stock {n}", asset_class=AssetClass.EQUITY
    )
    session.add(row)
    session.flush()
    return Stock(row.isin, row.id, f"S{n}", f"Stock {n}", "Banks")


def facts(rank: int, trend: int = 1) -> Facts:
    close = D(1000)
    ema200 = close * (D("1.1") if trend < 0 else D("0.9"))
    ema50 = ema200 * (D("0.95") if trend < 0 else D("1.05"))
    return Facts(rank, close, ema50, ema200, None, None, None, trend)


def store_day(session: Session, trade_date: date, *calls: rule.Call) -> None:
    session_day = trade_date - timedelta(days=1)
    day = rule.Day(trade_date, session_day, D(600_000), D(0), D(50_000), calls, None, 12, 2)
    body = store.Body(day, 200, (), {})
    session.add(
        DailyDay(
            trade_date=trade_date,
            prices_session=session_day,
            built_at=at(9, 0, trade_date),
            groww_synced_at=at(8, 50, trade_date),
            freed_cash=D(0),
            body=TypeAdapter(store.Body).dump_python(body, mode="json"),
        )
    )
    session.flush()


@pytest.fixture
def stocks(session: Session) -> list[Stock]:
    found = [instrument(session, n) for n in range(1, 4)]
    store_day(
        session,
        TODAY,
        Sell(found[0], D(10), facts(30, trend=-1), MarketOrder(10, D(10_000)), None),
        Buy(found[1], D(0), facts(2), D("1010.00"), BuyLater.BOOK_FULL, D(50_000)),
        Hold(found[2], D(10), facts(55)),
    )
    return found


def alert_rows(session: Session) -> list[Suggestion]:
    return list(
        session.scalars(
            select(Suggestion)
            .where(Suggestion.kind == SuggestionKind.ALERT)
            .order_by(Suggestion.id)
        )
    )


def test_todays_day_writes_each_alert_once_in_the_inbox(
    session: Session, stocks: list[Stock]
) -> None:
    assert build(session, at(9, 5), JOBS) == 3
    assert build(session, at(9, 10), JOBS) == 0

    rows = alert_rows(session)
    assert [r.key for r in rows] == [
        f"alert:stop_met:2026-12-31:{stocks[0].isin}",
        f"alert:drop_out_risk:2026-12-31:{stocks[2].isin}",
        f"alert:buy_blocked:2026-12-31:{stocks[1].isin}",
    ]
    assert rows[0].headline == "S1 met its stop at the close, so Today sells it"
    assert rows[2].detail is not None and rows[2].detail["money_needed"] == "49572.35"
    channels = session.scalars(
        select(Notification.channel).where(Notification.suggestion_id == rows[0].id)
    )
    assert list(channels) == [NotificationChannel.IN_APP]


def test_a_day_built_before_today_writes_no_alert(session: Session) -> None:
    stock = instrument(session, 1)
    store_day(session, SESSION, Sell(stock, D(10), facts(30, -1), MarketOrder(10, D(1)), None))
    assert build(session, at(9, 5), JOBS) == 0


def test_a_worker_first_up_after_the_close_tells_what_still_holds_the_next_day(
    session: Session,
) -> None:
    stock = instrument(session, 1)
    sale = Sell(stock, D(10), facts(30, -1), MarketOrder(10, D(1)), None)
    store_day(session, SESSION, sale)
    assert build(session, at(15, 30, SESSION), JOBS) == 0
    store_day(session, TODAY, sale)
    assert build(session, at(9, 5), JOBS) == 1


class FakeRoutine:
    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []
        self.deliveries: list[str] = []
        self.answer = httpx2.Response(204)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == URL and request.headers["X-Signature"].startswith("sha256=")
        self.payloads.append(json.loads(request.content))
        self.deliveries.append(request.headers["X-AlphaPulse-Delivery"])
        return self.answer


@pytest.fixture
def grok_on(tmp_path: Path) -> Settings:
    path = tmp_path / "grok_webhook_secret"
    path.write_text(SECRET)
    return Settings(
        grok_webhook_url=URL, grok_webhook_secret_file=path, app_url="https://app.example/"
    )


def to_grok(session: Session, settings: Settings, routine: FakeRoutine, now: datetime) -> int:
    return deliver_grok(
        session,
        settings,
        now,
        transport=httpx2.MockTransport(routine),
        clock=lambda: now,
        sleep=lambda _: None,
    )


def grok_status(session: Session) -> dict[str, NotificationStatus]:
    rows = session.execute(
        select(Suggestion.key, Notification.status)
        .join(Notification, Notification.suggestion_id == Suggestion.id)
        .where(Notification.channel == NotificationChannel.GROK_BOT)
    )
    return {key.split(":")[1]: status for key, status in rows}


@pytest.mark.usefixtures("stocks")
def test_grok_bot_gets_a_stop_at_once_and_the_rest_in_one_digest_from_four(
    session: Session, grok_on: Settings
) -> None:
    build(session, at(9, 5), JOBS)
    routine = FakeRoutine()

    assert to_grok(session, grok_on, routine, at(9, 5)) == 1
    (urgent,) = routine.payloads
    assert (urgent["schema"], urgent["delivery"], urgent["sent_at"]) == (
        "alphapulse.alerts/1",
        "urgent",
        "2026-12-31T09:05:00+05:30",
    )
    (stop,) = urgent["alerts"]
    assert (stop["alert_type"], stop["symbol"], stop["link"]) == (
        "stop_met",
        "S1",
        "https://app.example/",
    )
    assert stop["numbers"]["close"] == "1000" and stop["numbers"]["shares"] == "10"
    assert all(isinstance(v, str) for v in stop["numbers"].values())
    assert to_grok(session, grok_on, routine, at(15, 59)) == 0

    assert to_grok(session, grok_on, routine, at(16, 0)) == 2
    digest = routine.payloads[-1]
    assert digest["delivery"] == "digest"
    assert [a["alert_type"] for a in digest["alerts"]] == ["drop_out_risk", "buy_blocked"]
    assert digest["alerts"][1]["numbers"]["money_needed"] == "49572.35"
    assert to_grok(session, grok_on, routine, at(16, 5)) == 0
    assert set(grok_status(session).values()) == {NotificationStatus.DELIVERED}


@pytest.mark.usefixtures("stocks")
def test_a_failed_delivery_is_recorded_and_goes_again_with_the_same_id(
    session: Session, grok_on: Settings
) -> None:
    build(session, at(9, 5), JOBS)
    routine = FakeRoutine()
    routine.answer = httpx2.Response(503)

    to_grok(session, grok_on, routine, at(9, 5))
    detail = session.scalar(
        select(Notification.detail).where(Notification.channel == NotificationChannel.GROK_BOT)
    )
    assert detail == "Grok Bot answered HTTP 503"
    routine.answer = httpx2.Response(204)
    to_grok(session, grok_on, routine, at(9, 10))

    assert routine.deliveries == [routine.deliveries[0]] * 4
    assert grok_status(session) == {"stop_met": NotificationStatus.DELIVERED}


@pytest.mark.usefixtures("stocks")
def test_a_channel_turned_off_for_a_type_does_not_get_it(
    session: Session, grok_on: Settings, tmp_path: Path
) -> None:
    prefs = dict(channel_prefs(session))
    prefs[AlertType.STOP_MET] = frozenset()
    prefs[AlertType.BUY_BLOCKED] = frozenset({NotificationChannel.TELEGRAM})
    set_channel_prefs(session, prefs, now=at(8, 0))
    build(session, at(9, 5), JOBS)

    routine = FakeRoutine()
    assert to_grok(session, grok_on, routine, at(16, 0)) == 1
    assert [a["alert_type"] for a in routine.payloads[0]["alerts"]] == ["drop_out_risk"]

    token = tmp_path / "telegram_bot_token"
    token.write_text(TELEGRAM_TOKEN)
    telegram = FakeTelegram()
    settings = Settings(telegram_bot_token_file=token, telegram_chat_id=str(CHAT_ID))
    deliver(session, settings, at(16, 0), transport=httpx2.MockTransport(telegram))
    assert [t.split("\n")[0] for t in telegram.texts] == [
        "S3's rank is nearing Today's sell rank",
        "S2, a top Today buy, waits for a slot",
    ]
    assert "About ₹49,572 of fresh money buys 49 shares" in telegram.texts[1]
    assert "31 Dec 2026. Rank 2." in telegram.texts[1]


@pytest.mark.usefixtures("stocks")
def test_a_webhook_half_set_up_is_off_and_a_bad_one_says_so_on_one_alert(
    session: Session, tmp_path: Path
) -> None:
    build(session, at(9, 5), JOBS)
    secret = tmp_path / "grok_webhook_secret"
    assert to_grok(session, Settings(grok_webhook_url=URL), FakeRoutine(), at(16, 0)) == 0
    template = Settings(grok_webhook_url="", grok_webhook_secret_file=secret)
    assert to_grok(session, template, FakeRoutine(), at(16, 0)) == 0
    assert grok_status(session) == {}

    bad = Settings(grok_webhook_url=URL, grok_webhook_secret_file=secret)
    assert to_grok(session, bad, FakeRoutine(), at(16, 0)) == 1
    assert grok_status(session) == {"stop_met": NotificationStatus.FAILED}


@pytest.mark.usefixtures("stocks")
def test_a_digest_that_failed_all_evening_goes_the_next_morning(
    session: Session, grok_on: Settings
) -> None:
    build(session, at(9, 5), JOBS)
    routine = FakeRoutine()
    to_grok(session, grok_on, routine, at(9, 5))
    routine.answer = httpx2.Response(503)
    to_grok(session, grok_on, routine, at(23, 55))
    routine.answer = httpx2.Response(204)

    tomorrow = TODAY + timedelta(days=1)
    assert to_grok(session, grok_on, routine, at(10, 0, tomorrow)) == 2
    assert routine.payloads[-1]["delivery"] == "digest"


def test_a_digest_a_day_overdue_is_dropped(
    session: Session, stocks: list[Stock], grok_on: Settings
) -> None:
    build(session, at(9, 5), JOBS)
    late = at(16, 0, TODAY + timedelta(days=1))
    assert to_grok(session, grok_on, FakeRoutine(), late) == 0


def test_an_alert_the_routine_refuses_does_not_hold_back_the_rest(
    session: Session, grok_on: Settings
) -> None:
    calls = [
        Sell(instrument(session, n), D(10), facts(30, -1), MarketOrder(10, D(1)), None)
        for n in (1, 2)
    ]
    store_day(session, TODAY, *calls)
    build(session, at(9, 5), JOBS)

    refusing = FakeRoutine()
    refusing.answer = httpx2.Response(422)
    assert to_grok(session, grok_on, refusing, at(9, 5)) == 2
    down = FakeRoutine()
    down.answer = httpx2.Response(401)
    assert to_grok(session, grok_on, down, at(9, 10)) == 1


def test_alerts_that_keep_being_refused_do_not_hold_back_a_new_one(
    session: Session, grok_on: Settings
) -> None:
    calls = [
        Sell(instrument(session, n), D(10), facts(30, -1), MarketOrder(10, D(1)), None)
        for n in range(1, GROK_BATCH + 1)
    ]
    store_day(session, TODAY, *calls)
    build(session, at(9, 5), JOBS)
    refusing = FakeRoutine()
    refusing.answer = httpx2.Response(422)
    assert to_grok(session, grok_on, refusing, at(9, 5)) == GROK_BATCH

    new = instrument(session, 99)
    held(session, new)
    assert big_moves(session, at(11, 1), {Symbol("isin", new.isin): quote("90")}) == 1
    routine = FakeRoutine()
    to_grok(session, grok_on, routine, at(11, 1))
    assert routine.payloads[0]["alerts"][0]["symbol"] == "S99"


def test_two_jobs_sending_at_once_send_an_alert_once(clean_ops: Engine, grok_on: Settings) -> None:
    with Session(clean_ops) as session:
        stock = instrument(session, 1)
        store_day(session, TODAY, Sell(stock, D(9), facts(30, -1), MarketOrder(9, D(1)), None))
        build(session, at(9, 5), JOBS)
        session.commit()
    second = FakeRoutine()

    class Racing(FakeRoutine):
        """While it answers the first job, a second one runs."""

        def __call__(self, request: httpx2.Request) -> httpx2.Response:
            with Session(clean_ops) as other:
                assert to_grok(other, grok_on, second, at(9, 5)) == 0
            return super().__call__(request)

    first = Racing()
    with Session(clean_ops) as session:
        assert to_grok(session, grok_on, first, at(9, 5)) == 1
    with Session(clean_ops) as session:
        assert to_grok(session, grok_on, second, at(9, 6)) == 0
    assert (len(first.payloads), second.payloads) == (1, [])


def two_stops(engine: Engine) -> None:
    with Session(engine) as session:
        sales = [
            Sell(instrument(session, n), D(9), facts(30, -1), MarketOrder(9, D(1)), None)
            for n in (1, 2)
        ]
        store_day(session, TODAY, *sales)
        build(session, at(9, 5), JOBS)
        session.commit()


def turn_off(engine: Engine, channel: NotificationChannel) -> None:
    with Session(engine) as other:
        prefs = {t: on - {channel} for t, on in channel_prefs(other).items()}
        set_channel_prefs(other, prefs, now=at(9, 5))
        other.commit()


def test_grok_bot_turned_off_during_a_run_gets_nothing_more(
    clean_ops: Engine, grok_on: Settings
) -> None:
    two_stops(clean_ops)

    class Off(FakeRoutine):
        def __call__(self, request: httpx2.Request) -> httpx2.Response:
            turn_off(clean_ops, NotificationChannel.GROK_BOT)
            return super().__call__(request)

    routine = Off()
    with Session(clean_ops) as session:
        assert to_grok(session, grok_on, routine, at(9, 5)) == 1
    assert len(routine.payloads) == 1


def test_an_urgent_alert_turned_off_during_a_pause_is_not_tried_again(
    clean_ops: Engine, grok_on: Settings
) -> None:
    two_stops(clean_ops)
    routine = FakeRoutine()
    routine.answer = httpx2.Response(503)
    with Session(clean_ops) as session:
        deliver_grok(
            session,
            grok_on,
            at(9, 5),
            transport=httpx2.MockTransport(routine),
            clock=lambda: at(9, 5),
            sleep=lambda _: turn_off(clean_ops, NotificationChannel.GROK_BOT),
        )
        failed = session.scalars(
            select(Notification.detail).where(Notification.channel == NotificationChannel.GROK_BOT)
        ).all()
    assert len(routine.payloads) == 1
    assert failed == ["Turned off for this alert before Grok Bot took it"]


def test_a_digest_is_tried_again_without_a_type_turned_off_during_the_pause(
    clean_ops: Engine, grok_on: Settings
) -> None:
    digest_day(clean_ops)

    class Busy(FakeRoutine):
        def __call__(self, request: httpx2.Request) -> httpx2.Response:
            self.answer = httpx2.Response(204 if self.payloads else 503)
            return super().__call__(request)

    def off(_: float) -> None:
        with Session(clean_ops) as other:
            change_channel_prefs(
                other,
                {AlertType.BUY_BLOCKED: {NotificationChannel.GROK_BOT: False}},
                now=at(16, 0),
            )
            other.commit()

    routine = Busy()
    with Session(clean_ops) as session:
        deliver_grok(
            session,
            grok_on,
            at(16, 0),
            transport=httpx2.MockTransport(routine),
            clock=lambda: at(16, 0),
            sleep=off,
        )
        assert grok_status(session) == {
            "drop_out_risk": NotificationStatus.DELIVERED,
            "buy_blocked": NotificationStatus.FAILED,
        }
    sent = [[a["alert_type"] for a in p["alerts"]] for p in routine.payloads]
    assert sent == [["drop_out_risk", "buy_blocked"], ["drop_out_risk"]]
    # Not the same alerts, so not the same delivery.
    assert routine.deliveries[0] != routine.deliveries[1]


def digest_day(engine: Engine) -> None:
    with Session(engine) as session:
        near, top = instrument(session, 1), instrument(session, 2)
        blocked = Buy(top, D(0), facts(2), D("1010.00"), BuyLater.BOOK_FULL, D(50_000))
        store_day(session, TODAY, Hold(near, D(10), facts(55)), blocked)
        build(session, at(9, 5), JOBS)
        session.commit()


def test_the_live_job_leaves_the_digest_to_the_suggestions_job(
    clean_ops: Engine, grok_on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest_day(clean_ops)
    routine = FakeRoutine()
    send = partial(deliver_grok, transport=httpx2.MockTransport(routine), sleep=lambda _: None)
    monkeypatch.setattr(alerts, "deliver_grok", send)
    monkeypatch.setattr(alerts, "Settings", lambda: grok_on)
    with Session(clean_ops) as session:
        alerts.live_alerts(JobContext(1, session, at(16, 0), None, log_failure))
        assert routine.payloads == []
        assert to_grok(session, grok_on, routine, at(16, 0)) == 2
    assert len(routine.payloads) == 1


def test_a_digest_waits_for_an_alert_the_other_job_is_sending(
    clean_ops: Engine, grok_on: Settings
) -> None:
    digest_day(clean_ops)
    routine = FakeRoutine()

    def run() -> int:
        with Session(clean_ops) as session:
            return to_grok(session, grok_on, routine, at(16, 0))

    with Session(clean_ops) as other, ThreadPoolExecutor(1) as pool:
        # As the live job holds it while Telegram answers.
        other.execute(select(Suggestion).order_by(Suggestion.id).limit(1).with_for_update())
        digest = pool.submit(run)
        done, _ = wait([digest], timeout=0.5)
        assert not done and routine.payloads == []
        other.commit()
        assert digest.result(timeout=10) == 2
    assert [len(p["alerts"]) for p in routine.payloads] == [2]


def telegram_on(tmp_path: Path) -> Settings:
    token = tmp_path / "telegram_bot_token"
    token.write_text(TELEGRAM_TOKEN)
    return Settings(telegram_bot_token_file=token, telegram_chat_id=str(CHAT_ID))


@pytest.mark.parametrize("change", ["turned_off", "dismissed"])
def test_telegram_sends_nothing_turned_off_or_dismissed_during_a_run(
    clean_ops: Engine, tmp_path: Path, change: str
) -> None:
    two_stops(clean_ops)

    class Changing(FakeTelegram):
        def __call__(self, request: httpx2.Request) -> httpx2.Response:
            if change == "turned_off":
                turn_off(clean_ops, NotificationChannel.TELEGRAM)
            else:
                with Session(clean_ops) as other:
                    alert_rows(other)[1].state = SuggestionState.DISMISSED
                    other.commit()
            return super().__call__(request)

    telegram = Changing()
    transport = httpx2.MockTransport(telegram)
    with Session(clean_ops) as session:
        assert deliver(session, telegram_on(tmp_path), at(9, 5), transport=transport) == 1
    assert len(telegram.texts) == 1


def test_an_alert_this_code_cannot_read_goes_by_its_type_and_not_without_one(
    session: Session, tmp_path: Path
) -> None:
    calls = [Hold(instrument(session, n), D(10), facts(55)) for n in range(1, 5)]
    store_day(session, TODAY, *calls)
    build(session, at(9, 5), JOBS)
    known, off, unknown, odd = alert_rows(session)
    known.detail = {"alert": "stop_met", "new_field": 1}
    off.detail = {"alert": "big_move", "new_field": 1}
    unknown.detail = {"alert": "from_a_later_version"}
    odd.detail = ["not", "an", "object"]  # type: ignore[assignment]
    prefs = dict(channel_prefs(session))
    prefs[AlertType.BIG_MOVE] = frozenset()
    set_channel_prefs(session, prefs, now=at(8, 0))

    telegram = FakeTelegram()
    transport = httpx2.MockTransport(telegram)
    assert deliver(session, telegram_on(tmp_path), at(9, 5), transport=transport) == 1
    assert telegram.texts[0].startswith(known.headline)


def told(session: Session, day: date, *calls: rule.Call, built: bool = True) -> list[str]:
    """The types of the alerts the day of `calls` adds. `built` False stores it unalerted."""
    store_day(session, day, *calls)
    if not built:
        return []
    before = {r.id for r in alert_rows(session)}
    build(session, at(9, 5, day), JOBS)
    return [r.key.split(":")[1] for r in alert_rows(session) if r.id not in before]


def test_what_goes_on_from_day_to_day_is_told_once_until_it_ends(session: Session) -> None:
    one, two = instrument(session, 1), instrument(session, 2)
    # Monday to Friday, each a session.
    days = [date(2026, 12, 28) + timedelta(days=n) for n in range(5)]
    waiting = Sell(one, D(10), facts(30, -1), rule.SaleLater.LONG_TERM, None)
    placed = Sell(one, D(10), facts(30, -1), MarketOrder(10, D(1)), None)
    blocked = Buy(two, D(0), facts(2), D("1010.00"), BuyLater.BOOK_FULL, D(50_000))
    lower = Buy(two, D(0), facts(9), D("1010.00"), BuyLater.BOOK_FULL, D(50_000))

    assert told(session, days[0], waiting, blocked) == ["stop_met", "buy_blocked"]
    assert told(session, days[1], waiting, blocked) == []
    assert told(session, days[2], waiting, lower) == []
    # The sale can go now, and the buy waits near the top of the board again.
    assert told(session, days[3], placed, blocked) == ["stop_met", "buy_blocked"]
    assert told(session, days[4], placed, blocked) == []


def test_shares_of_a_sale_that_could_not_go_before_are_told_when_they_can(
    session: Session,
) -> None:
    stock = instrument(session, 1)
    days = [date(2026, 12, 28) + timedelta(days=n) for n in range(5)]

    def sale(held: int, shares: int) -> Sell:
        return Sell(stock, D(held), facts(30, -1), MarketOrder(shares, D(shares)), None)

    # Four of ten can go; he has not sold them, then he sells one of them.
    assert told(session, days[0], sale(10, 4)) == ["stop_met"]
    assert told(session, days[1], sale(10, 4)) == []
    assert told(session, days[2], sale(9, 3)) == []
    # He sells the other three, and two of the six that waited can go.
    assert told(session, days[3], sale(6, 2)) == ["stop_met"]
    assert told(session, days[4], sale(6, 6)) == ["stop_met"]


def test_a_broken_setup_is_left_to_the_job_already_saying_so(
    clean_ops: Engine, tmp_path: Path
) -> None:
    two_stops(clean_ops)
    missing = Settings(
        telegram_bot_token_file=tmp_path / "none",
        telegram_chat_id=str(CHAT_ID),
        grok_webhook_url=URL,
        grok_webhook_secret_file=tmp_path / "none",
    )
    with Session(clean_ops) as other, Session(clean_ops) as session:
        other.execute(select(Suggestion).order_by(Suggestion.id).limit(1).with_for_update())
        assert deliver(session, missing, at(9, 5)) == 0
        assert deliver_grok(session, missing, at(9, 5)) == 0
        other.commit()
        assert deliver(session, missing, at(9, 6)) == 1
        assert deliver_grok(session, missing, at(9, 6)) == 1


def test_what_began_on_a_day_never_alerted_is_still_told(session: Session) -> None:
    near = Hold(instrument(session, 1), D(10), facts(55))
    assert told(session, SESSION, near, built=False) == []
    assert told(session, TODAY, near) == ["drop_out_risk"]
    assert told(session, TODAY + timedelta(days=1), near) == []


def held(session: Session, *stocks: Stock) -> None:
    groww(session, TODAY, [(s.instrument_id, "10", None) for s in stocks])


def quote(price: str) -> Quote:
    return Quote(price=D(price), previous_close=D(100), traded_at=at(11, 0), quantity=5)


def feed_status(phase: str = "live", now: datetime | None = None) -> FeedStatus:
    """The feed's status as Redis holds it."""
    more: dict[str, dict[str, Any]] = {
        "idle": {"next_at": at(9, 0)},
        "backoff": {"retry_at": at(12, 0), "detail": "x"},
    }
    written = now or at(11, 0)
    counts = dict.fromkeys(
        ("indices", "held", "watched", "today", "left_out", "quotes_last_minute", "reconnects"), 0
    )
    return FeedStatus.model_validate(
        {
            "phase": {"phase": phase, **more.get(phase, {})},
            "since": written,
            "written_at": written,
            "nse": None,
            "last_frame_at": written,
            **counts,
        }
    )


def big_moves(session: Session, now: datetime, quotes: dict[Symbol, Quote]) -> int:
    return alerts.from_quotes(session, now, quotes, feed_status())


@pytest.mark.parametrize("phase", ["idle", "connecting", "backoff", None])
def test_quotes_left_by_a_feed_that_is_not_live_raise_nothing(
    session: Session, phase: str | None
) -> None:
    one = instrument(session, 1)
    held(session, one)
    quotes = {Symbol("isin", one.isin): quote("90")}
    feed = None if phase is None else feed_status(phase)
    assert alerts.from_quotes(session, at(11, 1), quotes, feed) == 0
    # Nothing was written, so the day's one alert is still there to send.
    assert big_moves(session, at(11, 2), quotes) == 1


def test_a_holding_of_an_older_groww_sync_raises_nothing(session: Session) -> None:
    one = instrument(session, 1)
    groww(session, SESSION, [(one.instrument_id, "10", None)])
    assert big_moves(session, at(11, 1), {Symbol("isin", one.isin): quote("90")}) == 0


@pytest.mark.parametrize(
    ("now", "count"), [((9, 14), 0), ((11, 1), 1), ((15, 31), 1), ((15, 32), 0)]
)
def test_a_big_move_is_read_only_while_the_market_is_open(
    session: Session, now: tuple[int, int], count: int
) -> None:
    one = instrument(session, 1)
    held(session, one)
    moved = quote("90").model_copy(update={"circuit": "lower", "traded_at": at(9, 8)})
    assert big_moves(session, at(*now), {Symbol("isin", one.isin): moved}) == count


def test_an_evening_special_session_is_read_at_its_own_hours(session: Session) -> None:
    one = instrument(session, 1)
    held(session, one)
    set_market_day(session, SpecialSession(TODAY, "Muhurat", at(18, 0), at(19, 0)), at(8, 0))
    symbol = Symbol("isin", one.isin)
    early = {symbol: quote("90")}
    assert big_moves(session, at(11, 1), early) == 0
    assert big_moves(session, at(18, 5), early) == 0
    evening = {symbol: quote("90").model_copy(update={"traded_at": at(18, 4)})}
    assert big_moves(session, at(18, 5), evening) == 1

    slot = JOBS["live_alerts"].next_slot(at(18, 0), load_calendar(session))
    assert slot == at(18, 1)


def test_a_holding_far_from_the_previous_close_raises_one_alert_a_day(session: Session) -> None:
    one, two, three = (instrument(session, n) for n in range(1, 4))
    held(session, one, two)
    quotes = {
        Symbol("isin", one.isin): quote("91.50"),
        Symbol("isin", two.isin): quote("105"),
        Symbol("isin", three.isin): quote("150"),
        Symbol("index", "NIFTY 50"): quote("150"),
    }

    assert big_moves(session, at(11, 1), quotes) == 1
    assert big_moves(session, at(11, 2), quotes) == 0
    (row,) = alert_rows(session)
    assert row.headline == "S1 is down sharply today"
    assert row.detail is not None and row.detail["change_pct"] == "-8.50"


def test_a_stock_that_comes_off_its_circuit_is_not_told_again(session: Session) -> None:
    one = instrument(session, 1)
    held(session, one)
    symbol = Symbol("isin", one.isin)
    stuck = quote("110").model_copy(update={"circuit": "upper"})
    assert big_moves(session, at(11, 1), {symbol: stuck}) == 1
    assert big_moves(session, at(11, 2), {symbol: quote("109")}) == 0
    assert big_moves(session, at(14, 0), {symbol: quote("91")}) == 1


def test_a_holding_ex_a_split_today_raises_no_big_move(session: Session, tmp_path: Path) -> None:
    one = instrument(session, 1)
    held(session, one)
    row = session.get_one(Instrument, one.instrument_id)
    listed_action(session, tmp_path, row, ListedAction.SPLIT, TODAY, (1, 2))
    quotes = {Symbol("isin", one.isin): quote("50")}
    assert big_moves(session, at(11, 1), quotes) == 0

    # The split gave the stock a new ISIN, and its action stayed on the old one.
    fresh = instrument(session, 2)
    session.get_one(Instrument, fresh.instrument_id).symbol = one.symbol
    session.flush()
    held(session, fresh)
    assert big_moves(session, at(11, 2), {Symbol("isin", fresh.isin): quote("50")}) == 0


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        stock = instrument(session, 1)
        store_day(session, TODAY, Hold(stock, D(10), facts(58)))
        build(session, at(9, 5), JOBS)
        session.commit()
    clock = FakeClock(at(9, 6), step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def test_the_inbox_shows_an_alert_with_its_figures(client: TestClient) -> None:
    response = client.get("/api/suggestions", params={"kind": "alert"})
    assert response.status_code == 200, response.text
    (item,) = response.json()["suggestions"]
    assert item["health"] is None and item["alert"]["alert"] == "drop_out_risk"
    assert (item["alert"]["rank"], item["alert"]["sell_rank"]) == (58, 60)


def test_channels_are_chosen_per_alert_type_and_audited(client: TestClient) -> None:
    every = client.get("/api/suggestions/alert-channels").json()
    assert every[0] == {"alert": "stop_met", "telegram": True, "grok_bot": True}
    assert len(every) == len(AlertType)

    response = client.put(
        "/api/suggestions/alert-channels",
        json={"channels": [{"alert": "big_move", "telegram": False, "grok_bot": True}]},
    )

    assert response.status_code == 200, response.text
    by_type = {row["alert"]: row for row in response.json()}
    assert by_type["big_move"] == {"alert": "big_move", "telegram": False, "grok_bot": True}
    assert by_type["stop_met"]["telegram"] is True


def test_a_stale_page_changes_only_the_channel_it_names(client: TestClient) -> None:
    def put(change: dict[str, object]) -> dict[str, object]:
        response = client.put("/api/suggestions/alert-channels", json={"channels": [change]})
        assert response.status_code == 200, response.text
        (row,) = [r for r in response.json() if r["alert"] == "big_move"]
        return dict(row)

    row = put({"alert": "big_move", "grok_bot": False})
    assert row == {"alert": "big_move", "telegram": True, "grok_bot": False}
    # Another tab, opened before that, still shows Grok Bot on and turns Telegram off.
    row = put({"alert": "big_move", "telegram": False})
    assert row == {"alert": "big_move", "telegram": False, "grok_bot": False}


def test_an_alert_this_version_cannot_read_still_shows_its_words(
    client: TestClient, clean_ops: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with Session(clean_ops) as session:
        stock = instrument(session, 2)
        held(session, stock)
        assert big_moves(session, at(11, 1), {Symbol("isin", stock.isin): quote("90")}) == 1
        newest = alert_rows(session)[-1]
        assert newest.detail is not None
        newest.detail = {**newest.detail, "from_a_later_version": "secret-figure"}
        session.commit()

    response = client.get("/api/suggestions", params={"kind": "alert"})
    assert response.status_code == 200, response.text
    unread, read = response.json()["suggestions"]
    assert (unread["headline"], unread["alert"]) == ("S2 is down sharply today", None)
    assert unread["action"].startswith("Information only")
    assert read["alert"]["alert"] == "drop_out_risk"
    assert "secret-figure" not in caplog.text
