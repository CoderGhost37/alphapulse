"""GET /api/connections: each broker connection's state, Upstox's from the latest token check."""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import httpx2
import pytest
from api_client import api_client
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from test_upstox_client import error_body
from test_upstox_token_check import SLOT, Harness, expiring_in

from alphapulse.api import create_app
from alphapulse.settings import Settings


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


@pytest.fixture
def client(clean_ops: Engine) -> Iterator[TestClient]:
    with api_client(create_app(Settings(), clock=lambda: SLOT + timedelta(hours=5))) as client:
        yield client


def connections(client: TestClient) -> dict[str, dict[str, object]]:
    response = client.get("/api/connections")
    assert response.status_code == 200
    return {entry["provider"]: entry for entry in response.json()["connections"]}


def test_before_any_check_both_are_never_checked(
    client: TestClient,
) -> None:
    listed = connections(client)
    assert list(listed) == ["upstox", "groww"]
    assert listed["upstox"] == {
        "provider": "upstox",
        "state": "never_checked",
        "checked_at": None,
        "expires_at": None,
        "days_left": None,
        "http_status": None,
        "detail": None,
        "check_job": "upstox_token_check",
        "synced_at": None,
        "holdings": None,
    }
    groww = listed["groww"]
    assert (groww["state"], groww["check_job"], groww["synced_at"]) == (
        "never_checked",
        "groww_holdings",
        None,
    )


def test_upstox_shows_the_latest_check_in_ist_with_days_left_at_that_check(
    client: TestClient, harness: Harness
) -> None:
    harness.write(expiring_in(3))
    harness.run()

    upstox = connections(client)["upstox"]
    assert upstox == {
        "provider": "upstox",
        "state": "expiring",
        "checked_at": "2026-11-20T07:00:00+05:30",
        "expires_at": "2026-11-23T03:30:00+05:30",
        "days_left": 3,
        "http_status": 200,
        "detail": None,
        "check_job": "upstox_token_check",
        "synced_at": None,
        "holdings": None,
    }


def test_a_rejected_check_shows_on_the_route_and_as_a_failed_job(
    client: TestClient, harness: Harness
) -> None:
    harness.upstox.answer = lambda _: httpx2.Response(
        401, content=error_body("UDAPI100050", "Invalid token used to access API")
    )
    harness.run()

    upstox = connections(client)["upstox"]
    assert (upstox["state"], upstox["http_status"], upstox["days_left"]) == ("rejected", 401, 287)
    (job,) = [job for job in client.get("/api/jobs").json() if job["name"] == "upstox_token_check"]
    assert job["last_run"]["status"] == "failed"
    assert "rejected" in job["last_run"]["error"]


def test_the_route_needs_a_login(clean_ops: Engine) -> None:
    with TestClient(create_app(Settings(), clock=lambda: SLOT)) as client:
        assert client.get("/api/connections").status_code in {401, 503}
