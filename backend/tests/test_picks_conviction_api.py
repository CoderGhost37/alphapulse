"""`GET /api/picks/conviction` and `GET /api/picks/conviction/{isin}`, over change files stored
by the `fund_scheme_changes` job.
"""

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from fastapi.testclient import TestClient
from picks_seed import groww, instrument
from scheme_change_seed import change, change_file, ingest_changes, isin, scheme
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.settings import Settings

NOW = datetime(2026, 11, 23, 10, 0, tzinfo=IST)
IMPORTED = datetime(2026, 11, 12, 7, 20, tzinfo=IST)


class World:
    def __init__(self, engine: Engine, store: Path) -> None:
        self.engine = engine
        self.store = store

    def month(self, document: dict[str, Any]) -> None:
        ingest_changes(self.engine, self.store, document, IMPORTED)

    def holds(self, *stocks: int) -> None:
        with Session(self.engine) as session:
            ids = [instrument(session, i).id for i in stocks]
            groww(session, date(2026, 11, 21), [(i, "10", "90") for i in ids])
            session.commit()

    def client(self) -> TestClient:
        clock = FakeClock(NOW, step=timedelta(0))
        return api_client(create_app(Settings(raw_data_dir=self.store), clock=clock))

    def get(self, path: str, status: int = 200, **params: Any) -> dict[str, Any]:
        with self.client() as client:
            response = client.get(path, params=params)
        assert response.status_code == status, response.text
        body: dict[str, Any] = response.json()
        return body


@pytest.fixture
def world(clean_ops: Engine, tmp_path: Path) -> World:
    return World(clean_ops, tmp_path)


def october() -> dict[str, Any]:
    """Stock 1 bought by three fund houses for 9.29 points; stock 2 by three for 3 points;
    stock 3 by two houses only.
    """
    return change_file(
        "2026-10",
        [
            scheme(
                "Quant Multi Cap Fund",
                [change(1, "1.4900", "8.7800"), change(2, "1.0000", "2.0000")],
                amc="quant Mutual Fund",
                category="Multi Cap",
            ),
            scheme("B Flexi", [change(1, "2.0000", "3.0000"), change(2, "1.0000", "2.0000")]),
            scheme(
                "C Banking",
                [change(1, "2.0000", "3.0000"), change(3, "1.0000", "5.0000")],
                category="Sectoral & Thematic",
            ),
            scheme(
                "D Flexi",
                [
                    change(1, "3.0000", "2.0000", "reduced"),
                    change(2, "1.0000", "2.0000"),
                    change(3, "1.0000", "5.0000"),
                    change(4, None, "1.0000"),
                ],
            ),
            scheme("E Flexi", [change(1, "4.0000", None), change(4, "1.0000", "1.0000", "held")]),
        ],
        not_compared=("Carnelian Mutual Fund", "Choice Mutual Fund"),
    )


def test_the_list_ranks_stocks_by_points_added_and_shows_the_largest_buy(world: World) -> None:
    world.month(october())

    body = world.get("/api/picks/conviction")

    assert body["month"] == {
        "month": "2026-10",
        "previous_month": "2026-09",
        "schemes_compared": 5,
        "schemes_expected": 589,
        "amcs_not_compared": ["Carnelian Mutual Fund", "Choice Mutual Fund"],
        "imported_at": "2026-11-12T07:20:00+05:30",
    }
    first, second = body["stocks"]
    assert first == {
        "rank": 1,
        "isin": isin(1),
        "name": "Stock 1 Limited",
        "industry": "Banks",
        "rise_pct": "9.2900",
        "buying_schemes": 3,
        "buying_amcs": 3,
        "sectoral_buying": 1,
        "holders": 5,
        "cut": 2,
        "first_bought": 0,
        "repeat_buying": 0,
        "longest_streak": None,
        "largest": {
            "scheme": "Quant Multi Cap Fund",
            "amc": "quant Mutual Fund",
            "category": "Multi Cap",
            "previous_weight_pct": "1.4900",
            "weight_pct": "8.7800",
            "rise_pct": "7.2900",
            "shares_change_pct": "10.0000",
        },
        "held": False,
    }
    assert (second["isin"], second["rise_pct"], second["buying_schemes"]) == (isin(2), "3.0000", 3)
    assert any("3 or more fund houses" in line for line in body["rule"])


def test_a_locked_portfolio_keeps_the_list_and_leaves_out_what_he_holds(world: World) -> None:
    world.month(october())
    world.holds(2)
    assert [s["held"] for s in world.get("/api/picks/conviction")["stocks"]] == [False, True]

    lock_portfolio(world.engine)

    assert [s["held"] for s in world.get("/api/picks/conviction")["stocks"]] == [None, None]


def test_the_newest_month_is_shown_unless_another_is_asked_for(world: World) -> None:
    world.month(october())
    world.month(
        change_file(
            "2026-11",
            [scheme(n, [change(4, "1.0000", "2.0000")]) for n in ("X", "Y", "Z")],
            previous="2026-10",
        )
    )

    assert [s["isin"] for s in world.get("/api/picks/conviction")["stocks"]] == [isin(4)]
    asked = world.get("/api/picks/conviction", month="2026-10")
    assert [s["isin"] for s in asked["stocks"]] == [isin(1), isin(2)]


def test_a_month_with_no_change_file_is_not_found(world: World) -> None:
    body = world.get("/api/picks/conviction", 404)
    assert body["detail"] == "No month of fund scheme changes is stored."

    world.month(october())

    body = world.get("/api/picks/conviction", 404, month="2026-08")
    assert body["detail"] == "No fund scheme changes are stored for 2026-08."
    assert world.get(f"/api/picks/conviction/{isin(1)}", 404, month="2026-08")["detail"] == (
        "No fund scheme changes are stored for 2026-08."
    )


def test_a_stock_lists_every_compared_scheme_conviction_buys_first(world: World) -> None:
    world.month(october())

    body = world.get(f"/api/picks/conviction/{isin(1)}")

    assert (body["month"]["month"], body["isin"], body["name"]) == (
        "2026-10",
        isin(1),
        "Stock 1 Limited",
    )
    assert [
        (s["scheme"], s["status"], s["conviction"], s["weight_change_pct"]) for s in body["schemes"]
    ] == [
        ("Quant Multi Cap Fund", "increased", True, "7.2900"),
        ("B Flexi", "increased", True, "1.0000"),
        ("C Banking", "increased", True, "1.0000"),
        ("D Flexi", "reduced", False, "-1.0000"),
        ("E Flexi", "removed", False, None),
    ]
    removed = body["schemes"][-1]
    assert (removed["previous_weight_pct"], removed["weight_pct"], removed["diversified"]) == (
        "4.0000",
        None,
        True,
    )


def test_a_stock_no_compared_scheme_held_is_not_found(world: World) -> None:
    world.month(october())

    body = world.get("/api/picks/conviction/INE9999A0101", 404)

    assert body["detail"] == (
        "No compared fund scheme held INE9999A0101 in 2026-10 or the month before."
    )


def september(*, previous: str = "2026-08") -> dict[str, Any]:
    """Quant bought more of stock 1, B Flexi cut it, and C Banking was not compared."""
    return change_file(
        "2026-09",
        [
            scheme(
                "Quant Multi Cap Fund",
                [change(1, "1.0000", "1.4900")],
                amc="quant Mutual Fund",
                category="Multi Cap",
            ),
            scheme("B Flexi", [change(1, "3.0000", "2.0000", "reduced")]),
        ],
        previous=previous,
    )


def test_a_listed_stock_counts_its_buyers_that_also_bought_the_month_before(world: World) -> None:
    world.month(
        change_file(
            "2026-08",
            [
                scheme(
                    "Quant Multi Cap Fund",
                    [change(1, "1.0000", "1.0000", "held")],
                    amc="quant Mutual Fund",
                    category="Multi Cap",
                )
            ],
            previous="2026-07",
        )
    )
    world.month(september())
    world.month(october())

    first, second = world.get("/api/picks/conviction")["stocks"]

    assert (first["isin"], first["repeat_buying"], first["longest_streak"]) == (
        isin(1),
        1,
        {"months": 2, "may_be_longer": False},
    )
    assert (second["isin"], second["repeat_buying"], second["longest_streak"]) == (isin(2), 0, None)


def test_a_stock_shows_how_many_months_running_each_scheme_bought_it(world: World) -> None:
    world.month(september())
    world.month(october())

    body = world.get(f"/api/picks/conviction/{isin(1)}")

    assert [(s["scheme"], s["streak"]) for s in body["schemes"]] == [
        ("Quant Multi Cap Fund", {"months": 2, "may_be_longer": True}),
        ("B Flexi", {"months": 1, "may_be_longer": False}),
        ("C Banking", {"months": 1, "may_be_longer": True}),
        ("D Flexi", None),
        ("E Flexi", None),
    ]


def test_a_month_off_the_chain_does_not_extend_a_run(world: World) -> None:
    world.month(september(previous="2026-07"))
    world.month(october())
    world.month(
        change_file(
            "2026-08",
            [scheme("Quant Multi Cap Fund", [change(1, "0.5000", "1.0000")], category="Multi Cap")],
            previous="2026-07",
        )
    )

    body = world.get(f"/api/picks/conviction/{isin(1)}")

    assert body["schemes"][0]["streak"] == {"months": 2, "may_be_longer": True}
