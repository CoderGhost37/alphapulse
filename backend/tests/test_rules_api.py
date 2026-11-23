"""The Rules screen's routes: conditions, rules with their states, events with their inputs."""

from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_rules import DAYS, LEVEL, add_instrument, evening, up_crossings, wave

from alphapulse.api import create_app
from alphapulse.models import AuditLog
from alphapulse.rules.evaluate import evaluate
from alphapulse.settings import Settings

ISIN = "INE000A01011"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(evening(DAYS[0]), step=timedelta(0))


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        add_instrument(session, ISIN, "ABC")
        session.commit()
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def cross(**changes: Any) -> dict[str, Any]:
    return {
        "name": "ABC above 115.5",
        "condition": {"kind": "price_cross", "direction": "up", "level": f"{LEVEL:f}"},
        "scope": "instrument",
        "isin": ISIN,
        "book": "long_term",
        "cooldown_sessions": 0,
        "enabled": True,
        **changes,
    }


def test_the_conditions_list_every_parameter_with_its_bounds(client: TestClient) -> None:
    found = client.get("/api/rules").json()
    specs = {spec["kind"]: spec for spec in found["conditions"]}
    assert set(specs) == {
        "price_cross",
        "near_52w",
        "drawdown",
        "ema_cross",
        "rsi_reentry",
        "macd_cross",
        "volume_spike",
    }
    macd = {p["name"]: p for p in specs["macd_cross"]["parameters"]}
    assert macd["fast"]["default"] == "12"
    assert macd["fast"]["kind"] == "integer"
    assert (macd["fast"]["minimum"], macd["fast"]["maximum"]) == ("1", "500")
    assert macd["direction"]["choices"] == ["up", "down"]
    drawdown = {p["name"]: p for p in specs["drawdown"]["parameters"]}
    assert drawdown["threshold_percent"]["unit"] == "percent"
    assert drawdown["threshold_percent"]["exclusive_minimum"] is True
    assert drawdown["threshold_percent"]["default"] is None
    assert specs["ema_cross"]["description"].startswith("EMA(fast) crosses EMA(slow)")
    assert found["rules"] == []


def test_a_rule_is_created_evaluated_and_shown_with_its_events(
    client: TestClient, clean_ops: Engine, clock: FakeClock
) -> None:
    created = client.post("/api/rules", json=cross())
    assert created.status_code == 200, created.text
    rule = created.json()
    assert (rule["symbol"], rule["version"], rule["subjects"]) == ("ABC", 1, [])
    assert rule["parameters"] == {"direction": "up", "level": "115.5"}

    with Session(clean_ops) as session:
        evaluate(session, evening(DAYS[-1]))
        session.commit()

    clock.now = evening(DAYS[-1])
    shown = client.get("/api/rules").json()["rules"][0]
    subject = shown["subjects"][0]
    expected = up_crossings(DAYS[0], DAYS[-1])
    assert subject["isin"] == ISIN
    assert subject["phase"] == "armed"
    assert subject["fired_on"] == expected[-1].isoformat()
    assert subject["evaluated_through"] == DAYS[-1].isoformat()
    assert subject["latest"]["comparison"]["right"] == {
        "label": "your level",
        "value": "115.5",
        "unit": "rupees",
    }

    events = client.get("/api/rules/events").json()
    assert [e["session"] for e in events] == [day.isoformat() for day in reversed(expected)]
    first = events[-1]
    assert first["rule"]["name"] == "ABC above 115.5"
    assert first["symbol"] == "ABC"
    comparison = first["evidence"]["comparison"]
    assert comparison["relation"] == "crossed above"
    assert Decimal(comparison["left"]["value"]) == wave(DAYS.index(expected[0]))
    labels = [reading["label"] for reading in first["evidence"]["readings"]]
    assert labels == ["Close", "Close, session before"]
    assert client.get("/api/rules/events", params={"rule_id": rule["id"] + 1}).json() == []


def test_edits_and_deletes_are_audited_and_refusals_say_why(
    client: TestClient, clean_ops: Engine
) -> None:
    rule = client.post("/api/rules", json=cross()).json()
    edited = client.put(f"/api/rules/{rule['id']}", json=cross(cooldown_sessions=3))
    assert edited.json()["version"] == 2
    same = client.put(f"/api/rules/{rule['id']}", json=cross(cooldown_sessions=3))
    assert same.json()["version"] == 2

    short = client.put(f"/api/rules/{rule['id']}", json=cross(book="short_term"))
    assert short.status_code == 422
    assert "cannot be switched on without a stop" in short.json()["detail"]
    with_stop = client.put(f"/api/rules/{rule['id']}", json=cross(book="short_term", stop="101.25"))
    assert with_stop.json()["stop"] == "101.25000000"

    bad = client.post(
        "/api/rules",
        json=cross(condition={"kind": "ema_cross", "fast": 21, "slow": 9, "direction": "up"}),
    )
    assert bad.status_code == 422
    assert client.post("/api/rules", json=cross(isin="INE999Z01019")).status_code == 404
    assert client.put("/api/rules/999", json=cross()).status_code == 404

    deleted = client.delete(f"/api/rules/{rule['id']}")
    assert deleted.json()["enabled"] is False
    assert client.get("/api/rules").json()["rules"] == []
    assert client.delete(f"/api/rules/{rule['id']}").status_code == 404

    with Session(clean_ops) as session:
        actions = session.scalars(
            select(AuditLog.action)
            .where(AuditLog.entity_type == "alert_rule")
            .order_by(AuditLog.id)
        ).all()
    assert actions == ["rule_create", "rule_edit", "rule_edit", "rule_delete"]


def test_tick_cadence_is_opt_in_and_requires_an_instrument_price_cross(client: TestClient) -> None:
    created = client.post("/api/rules", json=cross(cadence="tick"))
    assert created.status_code == 200, created.text
    assert created.json()["cadence"] == "tick"
    outside = client.post("/api/rules", json=cross(cadence="tick", scope="watchlist", isin=None))
    assert outside.status_code == 422
    wrong_condition = client.post(
        "/api/rules",
        json=cross(cadence="tick", condition={"kind": "drawdown", "threshold_percent": "20"}),
    )
    assert wrong_condition.status_code == 422
    assert client.post("/api/rules", json=cross()).json()["cadence"] == "end_of_day"
