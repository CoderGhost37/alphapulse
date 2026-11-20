from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from scoring_seed import NOW, add_all_activity, add_themes
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.models import AuditLog, Theme
from alphapulse.models.enums import Factor, ThemeStatus
from alphapulse.settings import Settings

EQUAL = {factor.value: "1" for factor in Factor}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW, step=timedelta(0))


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        add_themes(session)
        add_all_activity(session)
        session.commit()
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def sector(body: dict[str, Any], code: str) -> Any:
    (found,) = [item for item in body["sectors"] if item["sector_code"] == code]
    return found


def retire(engine: Engine, title: str) -> None:
    with Session(engine) as session:
        theme = session.scalars(select(Theme).where(Theme.title == title)).one()
        theme.status = ThemeStatus.RETIRED
        session.commit()


def audited(engine: Engine) -> list[str]:
    with Session(engine) as session:
        return [row.action for row in session.scalars(select(AuditLog).order_by(AuditLog.id))]


def test_weights_start_equal_and_are_saved_as_text(client: TestClient, clean_ops: Engine) -> None:
    before = client.get("/api/sectors/factor-weights").json()["factors"]
    assert [(item["factor"], item["built"], item["weight"]) for item in before[:3]] == [
        ("macro_tailwind", True, "1.00"),
        ("activity_acceleration", True, "1.00"),
        ("earnings_momentum", True, "1.00"),
    ]

    response = client.put(
        "/api/sectors/factor-weights", json={"weights": EQUAL | {"macro_tailwind": "2.5"}}
    )

    assert response.status_code == 200
    assert response.json()["factors"][0] == {
        "factor": "macro_tailwind",
        "name": "Macro tailwind",
        "built": True,
        "weight": "2.50",
    }
    assert client.get("/api/sectors/factor-weights").json() == response.json()
    assert audited(clean_ops) == ["set_factor_weights"]


@pytest.mark.parametrize(
    "weights",
    [
        EQUAL | {"macro_tailwind": "11"},
        EQUAL
        | {
            "macro_tailwind": "0",
            "activity_acceleration": "0",
            "earnings_momentum": "0",
            "relative_strength": "0",
            "valuation": "0",
            "breadth": "0",
        },
        {key: value for key, value in EQUAL.items() if key != "breadth"},
        EQUAL | {"momentum": "1"},
    ],
)
def test_refused_weights_change_nothing(
    client: TestClient, clean_ops: Engine, weights: dict[str, str]
) -> None:
    response = client.put("/api/sectors/factor-weights", json={"weights": weights})

    assert response.status_code == 422
    assert audited(clean_ops) == []


def test_taking_a_run_twice_gives_it_once(client: TestClient) -> None:
    taken = client.post("/api/sectors/runs")
    again = client.post("/api/sectors/runs")

    assert taken.status_code == 201
    body = taken.json()
    assert body["outcome"] == "taken"
    run = body["result"]["run"]
    assert (run["taken_at"], run["by_schedule"], run["method"]) == (
        "2026-11-19T10:00:00+05:30",
        False,
        "sector-z/1",
    )
    assert (run["factors_total"], run["factors_built"], run["factors_weighted"]) == (7, 6, 2)
    assert body["result"]["against"] is None
    factors = body["result"]["factors"]
    assert [(f["factor"], f["built"], f["status"]) for f in factors[:3]] == [
        ("macro_tailwind", True, "scored"),
        ("activity_acceleration", True, "scored"),
        ("earnings_momentum", True, "too_few"),
    ]
    assert (factors[0]["raw_unit"], factors[1]["raw_unit"]) == ("strength", "percentage_points")

    capital_goods = sector(body["result"], "capital_goods")
    assert (capital_goods["composite"], capital_goods["partial"]) == ("2.2869", False)
    tailwind, activity, *_ = capital_goods["values"]
    assert (tailwind["raw"], tailwind["z"], tailwind["clipped_from"]) == (
        "4.000000000000",
        "3.0000",
        "3.8298",
    )
    assert tailwind["inputs"]["kind"] == "macro_tailwind"
    assert [term["title"] for term in tailwind["inputs"]["terms"]] == ["Capex cycle"]
    assert activity["inputs"]["series"]["code"] == "iip:test:capital_goods:index"
    assert activity["inputs"]["series"]["year_start_month"] == 1
    assert activity["inputs"]["terms"][0]["growth"] == "18.0000"

    assert again.status_code == 200
    assert again.json()["outcome"] == "unchanged"
    assert again.json()["result"]["run"]["id"] == run["id"]
    listed = client.get("/api/sectors/runs").json()["runs"]
    assert [item["id"] for item in listed] == [run["id"]]


def test_a_new_run_is_compared_with_the_one_before(
    client: TestClient, clean_ops: Engine, clock: FakeClock
) -> None:
    first = client.post("/api/sectors/runs").json()["result"]["run"]["id"]
    retire(clean_ops, "Capex cycle")
    clock.now = NOW + timedelta(days=1)

    response = client.post("/api/sectors/runs")

    assert response.status_code == 201
    result = response.json()["result"]
    assert result["against"]["id"] == first
    power = sector(result, "power")
    assert (power["previous_composite"], power["composite"], power["composite_change"]) == (
        "1.3876",
        "-0.1124",
        "-1.5000",
    )
    assert power["values"][0]["z_change"] == "-3.0000"

    second = result["run"]["id"]
    alone = client.get(f"/api/sectors/runs/{first}").json()
    assert alone["against"] is None
    assert sector(alone, "power")["composite"] == "1.3876"
    assert sector(alone, "power")["values"][0]["inputs"]["terms"][0]["title"] == "Capex cycle"
    compared = client.get(f"/api/sectors/runs/{second}", params={"against": first}).json()
    assert compared == result
    listed = client.get("/api/sectors/runs").json()["runs"]
    assert [item["id"] for item in listed] == [second, first]


def test_an_unknown_run_is_not_found(client: TestClient) -> None:
    run = client.post("/api/sectors/runs").json()["result"]["run"]["id"]

    assert client.get("/api/sectors/runs/999999").status_code == 404
    assert client.get(f"/api/sectors/runs/{run}", params={"against": 999999}).status_code == 404


def test_a_run_gives_each_sector_its_trend_since_the_run_a_month_before(
    client: TestClient, clean_ops: Engine, clock: FakeClock
) -> None:
    clock.now = NOW - timedelta(days=31)
    month = client.post("/api/sectors/runs").json()["result"]["run"]["id"]
    retire(clean_ops, "Capex cycle")
    clock.now = NOW
    now = client.post("/api/sectors/runs").json()["result"]["run"]["id"]

    body = client.get(f"/api/sectors/runs/{now}").json()

    assert body["trend_base_1m"] == {
        "months": 1,
        "run": {"id": month, "taken_at": "2026-10-19T10:00:00+05:30"},
        "detail": None,
    }
    assert body["trend_base_3m"] == {
        "months": 3,
        "run": None,
        "detail": "No run three months before.",
    }
    # Activity is known only from 20 Oct, so a month before power's composite is its clipped
    # tailwind Z alone.
    power = sector(body, "power")
    before = sector(client.get(f"/api/sectors/runs/{month}").json(), "power")["composite"]
    assert (before, power["composite"]) == ("3.0000", "-0.1124")
    assert power["trend_1m"] == {"value": "-3.1124", "detail": None}
    assert power["trend_3m"] == {"value": None, "detail": "No run three months before."}
