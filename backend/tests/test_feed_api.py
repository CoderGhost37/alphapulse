"""GET /api/feed: the feed's health from the status it keeps in Redis."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from api_client import api_client
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import Engine

from alphapulse.api import create_app
from alphapulse.live import Backoff, FeedStatus, Halted, Idle, Live, LiveWriter, Phase
from alphapulse.settings import Settings
from alphapulse.upstox.feed_wire import SegmentStatus

AT = datetime(2026, 11, 23, 4, 30, tzinfo=UTC)


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    with api_client(create_app(Settings())) as client:
        yield client


def write(redis: Redis, phase: Phase) -> None:
    LiveWriter(redis).write_status(
        FeedStatus(
            phase=phase,
            since=AT,
            written_at=AT,
            indices=6,
            held=12,
            watched=30,
            today=8,
            left_out=1,
            nse=SegmentStatus.NORMAL_OPEN,
            last_frame_at=AT,
            quotes_last_minute=4210,
            reconnects=2,
        )
    )


def feed(client: TestClient) -> dict[str, object]:
    response = client.get("/api/feed")
    assert response.status_code == 200
    body: dict[str, object] = response.json()
    return body


def test_with_no_status_the_feed_is_not_running(client: TestClient, redis: Redis) -> None:
    assert feed(client) == {
        "health": "not_running",
        "detail": None,
        "next_at": None,
        "status": None,
    }


def test_a_live_feed_shows_its_counts_in_ist(client: TestClient, redis: Redis) -> None:
    write(redis, Live())

    assert feed(client) == {
        "health": "live",
        "detail": None,
        "next_at": None,
        "status": {
            "since": "2026-11-23T10:00:00+05:30",
            "written_at": "2026-11-23T10:00:00+05:30",
            "indices": 6,
            "held": 12,
            "watched": 30,
            "today": 8,
            "left_out": 1,
            "nse": "NORMAL_OPEN",
            "last_frame_at": "2026-11-23T10:00:00+05:30",
            "quotes_last_minute": 4210,
            "reconnects": 2,
        },
    }


@pytest.mark.parametrize(
    ("phase", "health", "detail"),
    [
        (Idle(next_at=AT), "idle", None),
        (Backoff(retry_at=AT, detail="the feed closed"), "backoff", "the feed closed"),
        (Halted(retry_at=AT, detail="the login expired"), "halted", "the login expired"),
    ],
)
def test_the_next_open_or_retry_is_shown_with_the_reason(
    client: TestClient, redis: Redis, phase: Phase, health: str, detail: str | None
) -> None:
    write(redis, phase)

    body = feed(client)
    assert (body["health"], body["detail"], body["next_at"]) == (
        health,
        detail,
        "2026-11-23T10:00:00+05:30",
    )


def test_an_unreachable_redis_is_told_apart_from_a_stopped_feed(
    engine: Engine, tmp_path: Path
) -> None:
    settings = Settings(redis_url=f"unix://{tmp_path}/absent.sock")
    with api_client(create_app(settings)) as client:
        assert feed(client)["health"] == "redis_unreachable"
