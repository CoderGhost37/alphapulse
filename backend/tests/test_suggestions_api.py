"""The Suggestions inbox's routes: the list with its counts and working, and the moves."""

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_rules import DAYS, add_instrument, cross_rule, evening, up_crossings
from test_suggestions import fail

from alphapulse import auth
from alphapulse.api import create_app
from alphapulse.auth_api import CSRF_HEADER
from alphapulse.jobs.registry import JOBS
from alphapulse.models import AuditLog, Suggestion
from alphapulse.models.enums import SuggestionKind, SuggestionState
from alphapulse.rules import store as rules
from alphapulse.rules.evaluate import evaluate
from alphapulse.settings import Settings
from alphapulse.suggestions.build import build

NOW = evening(DAYS[-1])
EXPECTED = up_crossings(DAYS[0], DAYS[-1])


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW, step=timedelta(0))


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        abc = add_instrument(session, "INE000A01011", "ABC")
        rules.create(session, cross_rule(abc), now=evening(DAYS[0]) - timedelta(hours=8))
        evaluate(session, NOW)
        fail(session, "daily_bars", NOW - timedelta(hours=2), "UpstoxError: 503")
        build(session, NOW, JOBS.keys())
        session.commit()
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def inbox(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get("/api/suggestions", params=params)
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def test_the_inbox_shows_each_suggestion_with_its_working(client: TestClient) -> None:
    found = inbox(client)
    assert found["counts"] == {"open": len(EXPECTED) + 1, "snoozed": 0, "acted": 0, "dismissed": 0}
    rows = found["suggestions"]
    # Newest first: the data-health finding was built last.
    health = rows[0]
    assert (health["kind"], health["headline"]) == ("data_health", "The daily_bars job failed")
    assert health["health"]["reason"] == "job_failed"
    assert health["health"]["error"] == "UpstoxError: 503"
    assert at(health["health"]["failed_at"]) == NOW - timedelta(hours=2)
    assert health["event"] is None

    fired = rows[1:]
    assert [r["event"]["session"] for r in fired] == [d.isoformat() for d in reversed(EXPECTED)]
    latest = fired[0]
    assert latest["state"] == "open"
    assert latest["headline"] == "Close above 115.5 fired for ABC"
    assert latest["action"].startswith("Consider whether to buy ABC")
    assert latest["event"]["rule"]["parameters"] == {"direction": "up", "level": "115.5"}
    assert latest["event"]["evidence"]["comparison"]["relation"] == "crossed above"
    assert latest["health"] is None
    [sent] = latest["notifications"]
    assert (sent["channel"], sent["status"]) == ("in_app", "delivered")
    assert at(sent["delivered_at"]) == NOW

    only_health = inbox(client, kind="data_health")
    assert [r["id"] for r in only_health["suggestions"]] == [health["id"]]
    assert only_health["counts"]["open"] == 1
    assert len(inbox(client, limit=2)["suggestions"]) == 2


def test_a_due_input_shows_what_is_missing(client: TestClient, clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        session.add(
            Suggestion(
                kind=SuggestionKind.DATA_HEALTH,
                key="input_due:amc_portfolios:2026-11",
                headline="November 2026 portfolio files are missing for 2 AMCs",
                action="Save each AMC's file.",
                created_at=NOW + timedelta(minutes=1),
                state=SuggestionState.OPEN,
                state_changed_at=NOW + timedelta(minutes=1),
                detail={
                    "reason": "input_due",
                    "input": "amc_portfolios",
                    "period": "2026-11",
                    "items": ["alpha", "beta"],
                },
            )
        )
        session.commit()

    newest = inbox(client)["suggestions"][0]

    assert newest["health"] == {
        "reason": "input_due",
        "input": "amc_portfolios",
        "period": "2026-11",
        "items": ["alpha", "beta"],
    }


def test_snooze_dismiss_and_act_move_it_and_are_audited(
    client: TestClient, clean_ops: Engine, clock: FakeClock
) -> None:
    first, second, third = (r["id"] for r in inbox(client)["suggestions"][:3])

    past = client.post(f"/api/suggestions/{first}/snooze", json={"until": NOW.isoformat()})
    assert (past.status_code, past.json()["detail"]) == (
        422,
        "Snooze it until a time in the future.",
    )
    until = NOW + timedelta(days=1)
    snoozed = client.post(f"/api/suggestions/{first}/snooze", json={"until": until.isoformat()})
    assert snoozed.status_code == 200, snoozed.text
    assert (snoozed.json()["state"], at(snoozed.json()["snoozed_until"])) == ("snoozed", until)

    dismissed = client.post(f"/api/suggestions/{second}/dismiss")
    assert dismissed.json()["state"] == "dismissed"
    refused = client.post(f"/api/suggestions/{second}/act", json={"note": "Bought"})
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "This suggestion was dismissed, so it cannot be marked acted.",
    )

    acted = client.post(f"/api/suggestions/{third}/act", json={"note": "Bought 5 myself."})
    assert (acted.json()["state"], acted.json()["note"]) == ("acted", "Bought 5 myself.")

    found = inbox(client)
    assert found["counts"] == {
        "open": len(EXPECTED) + 1 - 3,
        "snoozed": 1,
        "acted": 1,
        "dismissed": 1,
    }
    order = [r["state"] for r in found["suggestions"]]
    assert order == ["open"] * (len(EXPECTED) - 2) + ["snoozed", "acted", "dismissed"]
    assert [r["id"] for r in inbox(client, state="snoozed")["suggestions"]] == [first]

    clock.now = until
    woken = inbox(client, state="open")["suggestions"]
    assert first in [r["id"] for r in woken]
    assert next(r for r in woken if r["id"] == first)["snoozed_until"] is None

    with Session(clean_ops) as session:
        audited = session.scalars(
            select(AuditLog.action).where(AuditLog.entity_type == "suggestion")
        ).all()
    assert sorted(audited) == ["suggestion_act", "suggestion_dismiss", "suggestion_snooze"]


def test_an_unknown_suggestion_or_a_long_note_is_refused(client: TestClient) -> None:
    missing = client.post("/api/suggestions/999999/dismiss")
    assert (missing.status_code, missing.json()["detail"]) == (
        404,
        "No suggestion has the id 999999.",
    )
    first = inbox(client)["suggestions"][0]["id"]
    long = client.post(f"/api/suggestions/{first}/act", json={"note": "x" * 1001})
    assert (long.status_code, long.json()["detail"]) == (
        422,
        "The note is 1,001 characters. Keep it to 1,000.",
    )
    naive = client.post(f"/api/suggestions/{first}/snooze", json={"until": "2026-12-01T10:00:00"})
    assert naive.status_code == 422


def test_the_inbox_and_its_moves_need_a_session(clean_ops: Engine, tmp_path: Path) -> None:
    with Session(clean_ops) as session:
        auth.set_password(session, "a throwaway test value", NOW, via="terminal")
    app = create_app(Settings(raw_data_dir=tmp_path, auth_cookie_secure=False))
    with TestClient(app, headers={CSRF_HEADER: "1"}) as client:
        assert client.get("/api/suggestions").status_code == 401
        assert client.post("/api/suggestions/1/dismiss").status_code == 401
