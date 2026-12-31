"""GET /api/live: the feed's quotes relayed from Redis as server-sent events."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx2 as httpx
import pytest
from api_client import api_client, lock_portfolio
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import Engine
from test_news import follow

from alphapulse.api import create_app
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


def client_for(relay: Relay) -> TestClient:
    return api_client(create_app(Settings(), relay=relay))


@pytest.fixture
def client(engine: Engine, redis: Redis) -> Iterator[TestClient]:
    with client_for(FAST) as client:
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
    engine: Engine, redis: Redis
) -> None:
    writer = LiveWriter(redis)
    with (
        client_for(Relay(flush=timedelta(seconds=1), lifetime=timedelta(seconds=5))) as client,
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


def test_a_stream_ends_after_its_lifetime(engine: Engine, redis: Redis) -> None:
    relay = Relay(flush=timedelta(seconds=0.1), lifetime=timedelta(seconds=0.5))
    with client_for(relay) as client, client.stream("GET", "/api/live") as response:
        sent = list(events(response))

    assert [event["type"] for event in sent] == ["snapshot"]


def test_streams_over_the_cap_are_refused_until_one_closes(engine: Engine, redis: Redis) -> None:
    relay = Relay(lifetime=timedelta(seconds=0.5), max_streams=1)
    with client_for(relay) as client:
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

    with client_for(FAST) as client, client.stream("GET", "/api/live") as response:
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
