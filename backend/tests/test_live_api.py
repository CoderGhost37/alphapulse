"""GET /api/live: the feed's quotes relayed from Redis as server-sent events."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx2 as httpx
import pytest
from api_client import lock_portfolio
from conftest import FakeClock
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_news import follow

from alphapulse import auth, live_api
from alphapulse.api import create_app
from alphapulse.auth_api import CSRF_HEADER, Access, book_visible
from alphapulse.clock import Clock
from alphapulse.live import Backoff, FeedStatus, Live, LiveWriter, Phase, Quote, Symbol
from alphapulse.live_api import Relay
from alphapulse.settings import Settings
from alphapulse.upstox.feed_wire import SegmentStatus

AT = datetime(2026, 11, 23, 4, 30, tzinfo=UTC)
RELIANCE = Symbol("isin", "INE002A01018")
NIFTY = Symbol("index", "NIFTY 50")
FAST = Relay(
    flush=timedelta(seconds=0.3),
    status_every=timedelta(seconds=0.3),
    lifetime=timedelta(seconds=5),
)


PASSWORD, LOCK = "a long login password", "book-lock"
OPENED = datetime(2026, 11, 23, 4, 0, tzinfo=UTC)


@contextmanager
def client_for(
    engine: Engine, relay: Relay = FAST, clock: Clock = lambda: OPENED
) -> Iterator[TestClient]:
    """A logged-in browser, since a stream reads its login again while it is open."""
    with Session(engine) as db:
        auth.set_password(db, PASSWORD, OPENED, via="terminal")
    app = create_app(Settings(auth_cookie_secure=False), clock=clock, relay=relay)
    with TestClient(app, headers={CSRF_HEADER: "1"}) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield client


@pytest.fixture
def client(clean_ops: Engine, redis: Redis) -> Iterator[TestClient]:
    with client_for(clean_ops) as client:
        yield client


def quote(price: str, at: datetime = AT) -> Quote:
    return Quote(price=Decimal(price), previous_close=Decimal("1360.20"), traded_at=at, quantity=5)


def status(phase: Phase) -> FeedStatus:
    return FeedStatus(
        phase=phase,
        since=AT,
        written_at=AT,
        indices=6,
        held=12,
        watched=30,
        today=8,
        left_out=0,
        nse=None,
        last_frame_at=AT,
        quotes_last_minute=40,
        reconnects=0,
    )


def events(response: httpx.Response) -> Iterator[dict[str, Any]]:
    assert response.status_code == 200
    for line in response.iter_lines():
        if line.startswith("data: "):
            event: dict[str, Any] = json.loads(line.removeprefix("data: "))
            yield event


def test_a_stream_opens_with_a_snapshot_of_every_quote_and_the_feed(
    client: TestClient, redis: Redis
) -> None:
    writer = LiveWriter(redis)
    writer.write_quotes({RELIANCE: quote("1377.50")}, snapshot=True)
    index = Quote(price=Decimal("25800.6"), previous_close=None, traded_at=None, quantity=None)
    writer.write_quotes({NIFTY: index}, snapshot=True)
    writer.write_status(status(Live()))

    with client.stream("GET", "/api/live") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        first = next(events(response))

    assert first["type"] == "snapshot"
    assert first["quotes"] == {
        "isin:INE002A01018": {
            "price": "1377.50",
            "previous_close": "1360.20",
            "traded_at": "2026-11-23T10:00:00+05:30",
            "quantity": 5,
            "circuit": None,
        },
        "index:NIFTY 50": {
            "price": "25800.6",
            "previous_close": None,
            "traded_at": None,
            "quantity": None,
            "circuit": None,
        },
    }
    assert first["feed"]["health"] == "live"
    assert first["feed"]["status"]["last_frame_at"] == "2026-11-23T10:00:00+05:30"


def test_with_nothing_in_redis_the_snapshot_is_empty_and_the_feed_not_running(
    client: TestClient,
) -> None:
    with client.stream("GET", "/api/live") as response:
        first = next(events(response))

    assert first["quotes"] == {}
    assert first["feed"]["health"] == "not_running"


def test_a_quote_written_after_the_snapshot_arrives_as_quotes(
    client: TestClient, redis: Redis
) -> None:
    with client.stream("GET", "/api/live") as response:
        stream = events(response)
        next(stream)
        LiveWriter(redis).write_quotes({RELIANCE: quote("1380.00")}, snapshot=False)
        second = next(stream)

    assert second == {
        "type": "quotes",
        "quotes": {
            "isin:INE002A01018": {
                "price": "1380.00",
                "previous_close": "1360.20",
                "traded_at": "2026-11-23T10:00:00+05:30",
                "quantity": 5,
                "circuit": None,
            }
        },
    }


def test_two_quotes_for_a_name_within_one_interval_send_only_the_later(
    clean_ops: Engine, redis: Redis
) -> None:
    writer = LiveWriter(redis)
    with (
        client_for(
            clean_ops, Relay(flush=timedelta(seconds=1), lifetime=timedelta(seconds=5))
        ) as client,
        client.stream("GET", "/api/live") as response,
    ):
        stream = events(response)
        next(stream)
        writer.write_quotes({RELIANCE: quote("1380.00")}, snapshot=False)
        writer.write_quotes({RELIANCE: quote("1381.50", AT + timedelta(seconds=1))}, False)
        writer.write_quotes({NIFTY: quote("25810.00")}, snapshot=False)
        second = next(stream)

    assert second["type"] == "quotes"
    assert {symbol: q["price"] for symbol, q in second["quotes"].items()} == {
        "isin:INE002A01018": "1381.50",
        "index:NIFTY 50": "25810.00",
    }


def test_a_change_in_the_feed_health_arrives_as_feed(client: TestClient, redis: Redis) -> None:
    writer = LiveWriter(redis)
    writer.write_status(status(Live()))
    with client.stream("GET", "/api/live") as response:
        stream = events(response)
        next(stream)
        writer.write_status(status(Backoff(retry_at=AT, detail="the socket closed")))
        second = next(stream)

    assert second["type"] == "feed"
    assert second["feed"]["health"] == "backoff"
    assert second["feed"]["detail"] == "the socket closed"
    assert second["feed"]["status"]["last_frame_at"] == "2026-11-23T10:00:00+05:30"


def test_the_market_opening_arrives_as_feed(client: TestClient, redis: Redis) -> None:
    writer = LiveWriter(redis)
    before = status(Live()).model_copy(update={"nse": SegmentStatus.PRE_OPEN_END})
    writer.write_status(before)
    with client.stream("GET", "/api/live") as response:
        stream = events(response)
        assert next(stream)["feed"]["status"]["nse"] == "PRE_OPEN_END"
        writer.write_status(before.model_copy(update={"nse": SegmentStatus.NORMAL_OPEN}))
        second = next(stream)

    assert second["type"] == "feed"
    assert second["feed"]["status"]["nse"] == "NORMAL_OPEN"


def test_a_stream_ends_after_its_lifetime(clean_ops: Engine, redis: Redis) -> None:
    relay = Relay(flush=timedelta(seconds=0.1), lifetime=timedelta(seconds=0.5))
    with client_for(clean_ops, relay) as client, client.stream("GET", "/api/live") as response:
        sent = list(events(response))

    assert [event["type"] for event in sent] == ["snapshot"]


def test_streams_over_the_cap_are_refused_until_one_closes(clean_ops: Engine, redis: Redis) -> None:
    relay = Relay(lifetime=timedelta(seconds=0.5), max_streams=1)
    with client_for(clean_ops, relay) as client:
        with client.stream("GET", "/api/live") as first:
            stream = events(first)
            next(stream)
            assert client.get("/api/live").status_code == 503
            list(stream)
        with client.stream("GET", "/api/live") as again:
            assert next(events(again))["type"] == "snapshot"


def test_a_stream_opened_while_the_portfolio_is_locked_carries_no_name_he_only_holds(
    clean_ops: Engine, redis: Redis
) -> None:
    [watched] = follow(clean_ops, 1)
    lock_portfolio(clean_ops)
    writer = LiveWriter(redis)
    index = Quote(price=Decimal("25800.6"), previous_close=None, traded_at=None, quantity=None)
    writer.write_quotes(
        {RELIANCE: quote("1377.50"), Symbol("isin", watched): quote("412.00"), NIFTY: index},
        snapshot=True,
    )
    writer.write_status(status(Live()))

    with client_for(clean_ops) as client, client.stream("GET", "/api/live") as response:
        stream = events(response)
        first = next(stream)
        writer.write_quotes({RELIANCE: quote("1380.00")}, snapshot=False)
        writer.write_quotes({Symbol("isin", watched): quote("413.00")}, snapshot=False)
        second = next(stream)

    assert set(first["quotes"]) == {f"isin:{watched}", "index:NIFTY 50"}
    assert first["feed"]["health"] == "live"
    assert {symbol: q["price"] for symbol, q in second["quotes"].items()} == {
        f"isin:{watched}": "413.00"
    }


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(OPENED, step=timedelta(0))


@pytest.fixture
def browser(clean_ops: Engine, redis: Redis, clock: FakeClock) -> Iterator[TestClient]:
    """A browser logged in with the portfolio unlocked. Every tab of it shares its cookies, so a
    request made while a stream is open is another tab's.
    """
    with client_for(clean_ops, clock=clock) as client:
        with Session(clean_ops) as db:
            auth.set_portfolio_lock(db, LOCK, OPENED, via="terminal")
        answer = client.post("/api/auth/portfolio/unlock", json={"password": LOCK})
        assert answer.status_code == 204
        yield client


def expire(clock: FakeClock, after: timedelta) -> None:
    clock.now = OPENED + after


@pytest.mark.parametrize("how", ["the unlock expires", "another tab locks"])
def test_an_open_stream_stops_naming_his_holdings_when_the_unlock_ends(
    clean_ops: Engine, browser: TestClient, redis: Redis, clock: FakeClock, how: str
) -> None:
    [watched] = follow(clean_ops, 1)
    writer = LiveWriter(redis)
    both = {RELIANCE: quote("1377.50"), Symbol("isin", watched): quote("412.00")}
    writer.write_quotes(both, snapshot=True)

    with browser.stream("GET", "/api/live") as response:
        stream = events(response)
        opened = next(stream)
        assert opened["book_visible"] is True
        assert set(opened["quotes"]) == {str(RELIANCE), f"isin:{watched}"}
        expire(clock, auth.UNLOCK_LIFETIME - timedelta(seconds=1))
        writer.write_quotes({RELIANCE: quote("1378.00")}, snapshot=False)
        assert set(next(stream)["quotes"]) == {str(RELIANCE)}

        if how == "another tab locks":
            assert browser.post("/api/auth/portfolio/lock").status_code == 204
        else:
            expire(clock, auth.UNLOCK_LIFETIME)
        writer.write_quotes({RELIANCE: quote("1380.00")}, snapshot=False)
        # The last snapshot replaces what the browser holds, and then the stream is over.
        [last] = stream

    assert last["type"] == "snapshot"
    assert last["book_visible"] is False
    assert set(last["quotes"]) == {f"isin:{watched}"}
    with browser.stream("GET", "/api/live") as response:
        again = next(events(response))
    assert again["book_visible"] is False
    assert set(again["quotes"]) == {f"isin:{watched}"}


@pytest.mark.parametrize("how", ["the session expires", "another tab logs out"])
def test_an_open_stream_ends_with_nothing_more_when_the_login_ends(
    browser: TestClient, redis: Redis, clock: FakeClock, how: str
) -> None:
    with browser.stream("GET", "/api/live") as response:
        stream = events(response)
        next(stream)
        if how == "another tab logs out":
            assert browser.post("/api/auth/logout").status_code == 204
        else:
            expire(clock, auth.SESSION_LIFETIME)
        LiveWriter(redis).write_quotes({RELIANCE: quote("1380.00")}, snapshot=False)
        assert list(stream) == []

    assert browser.get("/api/live").status_code == 401


def end_every_session(engine: Engine) -> None:
    with Session(engine) as db:
        auth.log_out_everywhere(db, auth.Client(address=None))


def test_a_login_that_ends_between_the_session_gate_and_the_stream_opens_none(
    clean_ops: Engine, client: TestClient, redis: Redis
) -> None:
    LiveWriter(redis).write_quotes({RELIANCE: quote("1377.50")}, snapshot=True)

    def revoked_after_the_gate() -> bool:
        end_every_session(clean_ops)
        # With no portfolio lock set the book stays visible, login or none.
        return True

    app = client.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[book_visible] = revoked_after_the_gate
    response = client.get("/api/live")

    assert (response.status_code, response.json()) == (401, {"detail": "Log in to continue."})


def test_a_login_that_ends_as_the_stream_opens_gets_no_snapshot(
    clean_ops: Engine, client: TestClient, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    LiveWriter(redis).write_quotes({RELIANCE: quote("1377.50")}, snapshot=True)
    nameable = live_api._nameable

    def revoked(request: Request, access: Access) -> frozenset[str] | None:
        end_every_session(clean_ops)
        return nameable(request, access)

    monkeypatch.setattr(live_api, "_nameable", revoked)
    with client.stream("GET", "/api/live") as response:
        assert list(events(response)) == []


def test_an_open_stream_ends_when_the_unlock_cannot_be_read_again(
    browser: TestClient, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(_: object) -> Access:
        raise OperationalError("select", {}, Exception("the database is down"))

    with browser.stream("GET", "/api/live") as response:
        stream = events(response)
        next(stream)
        monkeypatch.setattr(live_api, "access_now", unreadable)
        LiveWriter(redis).write_quotes({RELIANCE: quote("1380.00")}, snapshot=False)
        assert list(stream) == []
