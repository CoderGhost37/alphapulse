"""`GET /api/picks/today` and `GET /api/picks`, over a month stored by the ingest."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from fastapi.testclient import TestClient
from picks_seed import bar, groww, ingest, instrument, isin, month, row, standard_rows
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.models import (
    InstrumentSector,
    NewsItem,
    NewsItemInstrument,
    RawArtifact,
    ResearchRun,
    Sector,
    SectorScore,
)
from alphapulse.models.enums import AssetClass, NewsSource, SectorBasis, SectorStage, Source
from alphapulse.settings import Settings

NOW = datetime(2026, 11, 23, 10, 0, tzinfo=IST)
IMPORTED = datetime(2026, 11, 12, 7, 10, tzinfo=IST)
SYNC_DAY = date(2026, 11, 21)
CLOSE_DAY = date(2026, 11, 20)
OCTOBER = [date(2026, 10, 1), date(2026, 10, 15), date(2026, 10, 30)]
GOLD = 91


class World:
    def __init__(self, engine: Engine, store: Path) -> None:
        self.engine = engine
        self.store = store
        self.ids: dict[int, int] = {}

    def stocks(self, count: int, *, unpriced: tuple[int, ...] = ()) -> None:
        """Instruments 1 to `count`, each closing at 100 with October between 80 and 120."""
        with Session(self.engine) as session:
            for i in range(1, count + 1):
                self.ids[i] = instrument(session, i).id
                if i in unpriced:
                    continue
                for day, (low, high) in zip(
                    OCTOBER, [("90", "110"), ("80", "100"), ("95", "120")], strict=True
                ):
                    bar(session, self.ids[i], day, "100", low, high)
                bar(session, self.ids[i], CLOSE_DAY, "100", "99", "101")
            session.commit()

    def month(self, document: dict[str, Any]) -> None:
        ingest(self.engine, self.store, document, IMPORTED)

    def holds(self, holdings: list[tuple[int, str]], on: date = SYNC_DAY) -> None:
        with Session(self.engine) as session:
            groww(session, on, [(self.ids[i], quantity, "90") for i, quantity in holdings])
            session.commit()

    def client(self) -> TestClient:
        clock = FakeClock(NOW, step=timedelta(0))
        return api_client(create_app(Settings(raw_data_dir=self.store), clock=clock))


@pytest.fixture
def world(clean_ops: Engine, tmp_path: Path) -> World:
    return World(clean_ops, tmp_path)


def get(world: World, path: str, **params: Any) -> dict[str, Any]:
    with world.client() as client:
        response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def today(world: World) -> dict[str, Any]:
    return get(world, "/api/picks/today")


def by_isin(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {a["isin"]: a for a in body["actions"]}


def october(world: World, count: int = 40) -> None:
    world.month(month("2026-10", standard_rows(count), previous="2026-09"))


def test_today_says_no_fund_data_before_any_month_is_stored(world: World) -> None:
    body = today(world)

    assert (body["status"], body["month"], body["portfolio"], body["actions"]) == (
        "no_fund_data",
        None,
        None,
        [],
    )
    assert set(body["counts"].values()) == {0}
    assert len(body["method"]) == 4


def test_today_gives_each_holding_and_each_pick_exactly_one_action(world: World) -> None:
    world.stocks(40)
    with Session(world.engine) as session:
        world.ids[90] = instrument(session, 90).id
        bar(session, world.ids[90], CLOSE_DAY, "100", "99", "101")
        session.commit()
    october(world)
    world.holds([(1, "50"), (30, "10"), (40, "10"), (90, "10")])

    body = today(world)

    assert body["status"] == "ready"
    assert body["month"] == {
        "month": "2026-10",
        "previous_month": "2026-09",
        "schemes_read": 330,
        "schemes_expected": 333,
        "schemes_compared": 327,
        "imported_at": "2026-11-12T07:10:00+05:30",
    }
    isins = [a["isin"] for a in body["actions"]]
    assert sorted(isins) == sorted({*(isin(i) for i in range(1, 26)), isin(30), isin(40), isin(90)})
    actions = by_isin(body)
    assert [actions[isin(i)]["action"] for i in (30, 40, 90)] == ["keep", "sell", "sell"]
    assert actions[isin(30)]["exit_rank"] == 35
    assert actions[isin(40)]["standing"]["rank"] == 40
    assert actions[isin(90)]["standing"] is None
    assert actions[isin(90)]["shares"] == "10.000000"
    # Each sold holding is 1,000 of the 8,000 priced.
    assert [
        (actions[isin(i)]["current_weight_pct"], actions[isin(i)]["exit_rank"]) for i in (40, 90)
    ] == [("12.50", 35), ("12.50", 35)]
    assert sum(body["counts"].values()) == len(isins)
    assert body["counts"]["buy"] == 24
    # Stocks 1, 40 and 90 at 100 each make the budget; stock 30 is kept outside it.
    assert body["portfolio"] == {
        "holdings_as_of": "2026-11-21",
        "groww_synced_at": "2026-11-21T16:30:00+05:30",
        "stock_value": "8000.0000",
        "budget": "7000.0000",
        "kept_value": "1000.0000",
        "unpriced": [],
        "left_alone": [],
    }


def test_today_uses_the_latest_groww_snapshot_date_only(world: World) -> None:
    world.stocks(40)
    october(world)
    world.holds([(40, "10")], on=SYNC_DAY - timedelta(days=3))
    world.holds([(1, "10")])

    actions = by_isin(today(world))

    assert isin(40) not in actions
    assert actions[isin(1)]["held"]["quantity"] == "10.000000"


def test_today_leaves_gold_and_silver_etfs_alone_and_names_them(world: World) -> None:
    world.stocks(40)
    with Session(world.engine) as session:
        world.ids[GOLD] = instrument(
            session, GOLD, AssetClass.GOLD, "Nippon India ETF Gold BeES"
        ).id
        session.commit()
    october(world)
    world.holds([(1, "10"), (GOLD, "100")])

    body = today(world)

    assert body["portfolio"]["left_alone"] == ["Nippon India ETF Gold BeES"]
    assert body["portfolio"]["stock_value"] == "1000.0000"
    assert all(a["symbol"] != f"S{GOLD}" for a in body["actions"])


def test_today_without_a_groww_snapshot_lists_buys_with_no_budget(world: World) -> None:
    world.stocks(40)
    october(world)

    body = today(world)

    assert body["portfolio"]["holdings_as_of"] is None
    assert body["portfolio"]["budget"] == "0.0000"
    assert {(a["action"], a["sizing"]["kind"], a["target_value"]) for a in body["actions"]} == {
        ("buy", "no_budget", None)
    }
    assert len(body["actions"]) == 25


def test_a_stock_with_no_daily_bar_has_no_price_and_no_share_count(world: World) -> None:
    world.stocks(40, unpriced=(5, 6))
    october(world)
    world.holds([(6, "10"), (40, "100")])

    body = today(world)

    actions = by_isin(body)
    buy, held = actions[isin(5)], actions[isin(6)]
    assert (buy["action"], buy["price"], buy["sizing"], buy["target_value"]) == (
        "buy",
        None,
        {"kind": "no_price"},
        buy["target_value"],
    )
    assert Decimal(buy["target_value"]) == Decimal(buy["target_weight_pct"]) * 100
    assert (held["action"], held["why"], held["current_weight_pct"], held["price"]) == (
        "hold",
        "no_price",
        None,
        None,
    )
    assert body["portfolio"]["unpriced"] == ["Stock 6 Limited"]


def test_price_carries_the_last_close_and_the_fund_months_low_and_high(world: World) -> None:
    world.stocks(40)
    with Session(world.engine) as session:
        bar(session, world.ids[3], CLOSE_DAY + timedelta(days=1), "130", "125", "131")
        session.commit()
    october(world)
    world.holds([(40, "1000")])

    actions = by_isin(today(world))

    assert actions[isin(2)]["price"] == {
        "close": "100.00000000",
        "close_date": "2026-11-20",
        "month_low": "80.00000000",
        "month_high": "120.00000000",
    }
    buy = actions[isin(2)]
    assert isinstance(buy["target_value"], str) and isinstance(buy["sizing"]["amount"], str)
    assert buy["sizing"]["shares"] == int(Decimal(buy["target_value"]) // 100)


def test_a_pick_far_above_its_fund_months_high_is_a_buy_at_the_last_close(world: World) -> None:
    world.stocks(40)
    with Session(world.engine) as session:
        bar(session, world.ids[3], CLOSE_DAY + timedelta(days=1), "130", "125", "131")
        session.commit()
    october(world)
    world.holds([(40, "1000")])
    above = {
        "close": "130.00000000",
        "close_date": "2026-11-21",
        "month_low": "80.00000000",
        "month_high": "120.00000000",
    }

    buy = by_isin(today(world))[isin(3)]
    (listed,) = [p for p in get(world, "/api/picks")["picks"] if p["isin"] == isin(3)]

    assert (buy["action"], buy["price"], listed["price"]) == ("buy", above, above)
    assert buy["sizing"] == {
        "kind": "shares",
        "shares": int(Decimal(buy["target_value"]) // 130),
        "amount": buy["sizing"]["amount"],
    }
    assert Decimal(buy["sizing"]["amount"]) == buy["sizing"]["shares"] * 130


def test_an_action_carries_its_news_and_its_sectors_reading(world: World) -> None:
    world.stocks(40)
    with Session(world.engine) as session:
        artifact = RawArtifact(
            source=Source.UPSTOX, name="news", sha256="d" * 64, content_type="x", size_bytes=0
        )
        session.add(artifact)
        session.flush()
        for n, days in enumerate([1, 2, 3, 4, 20]):
            item = NewsItem(
                source=NewsSource.UPSTOX,
                external_id=f"n{n}",
                heading=f"Story {n}",
                link=f"https://upstox.com/news/{n}",
                published_at=NOW - timedelta(days=days),
                published_sent=True,
                fetched_at=NOW,
                raw_artifact_id=artifact.id,
            )
            session.add(item)
            session.flush()
            session.add(NewsItemInstrument(news_item_id=item.id, instrument_id=world.ids[1]))
        session.add(
            Sector(code="banks", name="Banks", nse_industry="Financial Services", sort_order=1)
        )
        old = ResearchRun(taken_at=NOW - timedelta(days=40), method="m", fingerprint="1" * 64)
        latest = ResearchRun(taken_at=NOW - timedelta(days=5), method="m", fingerprint="2" * 64)
        session.add_all([old, latest])
        session.flush()
        for run, stage in ((old, SectorStage.UNDERWAY), (latest, SectorStage.FADING)):
            session.add(
                SectorScore(
                    run_id=run.id,
                    sector_code="banks",
                    composite=Decimal("-0.4200"),
                    weight_used=Decimal(1),
                    factors_used=3,
                    stage=stage,
                    stage_week=date(2026, 11, 13),
                    rs_trend=Decimal("0.9500"),
                    rs_trend_before=Decimal("1.0000"),
                    rs_momentum=Decimal("-0.0500"),
                    weeks_above=4,
                )
            )
        session.add(
            InstrumentSector(
                instrument_id=world.ids[1],
                sector_code="banks",
                basis=SectorBasis.INDUSTRY,
                reason="NSE industry",
                nse_industry="Banks",
                updated_at=NOW,
            )
        )
        session.commit()
    october(world)

    actions = by_isin(today(world))

    first = actions[isin(1)]
    assert [n["heading"] for n in first["news"]] == ["Story 0", "Story 1", "Story 2"]
    assert first["news"][0]["published_at"] == "2026-11-22T10:00:00+05:30"
    assert first["sector"]["code"] == "banks"
    assert (first["sector"]["stage"], first["sector"]["composite"]) == ("fading", "-0.4200")
    assert (actions[isin(2)]["news"], actions[isin(2)]["sector"]) == ([], None)


def test_a_month_under_the_coverage_floor_is_shown_as_newer_and_drives_nothing(
    world: World,
) -> None:
    world.stocks(40)
    october(world)
    world.month(month("2026-11", standard_rows(40), previous="2026-10", read=100))

    assert today(world)["month"]["month"] == "2026-10"
    body = get(world, "/api/picks")
    assert body["month"]["month"] == "2026-10"
    assert body["newer_month"]["month"] == "2026-11"
    assert body["newer_month"]["schemes_read"] == 100
    assert body["months"] == ["2026-11", "2026-10"]
    assert get(world, "/api/picks", month="2026-11")["month"]["schemes_read"] == 100


def test_fund_picks_lists_entered_left_most_bought_and_most_sold(world: World) -> None:
    world.stocks(40)
    rows = standard_rows(40)
    # Every stock held 100 last month, so last month ranked them in ISIN order.
    rows[29] = row(30, "995.0000", schemes=20, changes=(10, 5, 0, 0))
    rows[6] = row(7, "930.0000", changes=(0, 0, 8, 4))
    world.month(month("2026-10", rows, previous="2026-09"))
    world.holds([(2, "10")])

    body = get(world, "/api/picks")

    picks = body["picks"]
    assert [p["isin"] for p in picks[:2]] == [isin(30), isin(1)]
    assert (picks[0]["rank"], picks[0]["previous_rank"]) == (1, 30)
    assert [p["held"] for p in picks[:3]] == [False, False, True]
    assert sum(Decimal(p["target_weight_pct"]) for p in picks) == Decimal(100)
    assert picks[2]["price"]["close"] == "100.00000000"
    assert [m["isin"] for m in body["entered"]] == [isin(30)]
    assert [(m["isin"], m["rank"], m["previous_rank"]) for m in body["left"]] == [
        (isin(25), 26, 25)
    ]
    assert body["most_bought"][0] == {
        "isin": isin(30),
        "name": "Stock 30 Limited",
        "symbol": "S30",
        "rank": 1,
        "previous_rank": 30,
        "net_buyers": 15,
        "added": 10,
        "increased": 5,
        "reduced": 0,
        "removed": 0,
    }
    assert [(m["isin"], m["net_buyers"]) for m in body["most_sold"]] == [(isin(7), -12)]


def test_fund_picks_for_an_unknown_month_is_404(world: World) -> None:
    with world.client() as client:
        assert client.get("/api/picks").status_code == 404
    world.stocks(40)
    october(world)
    with world.client() as client:
        assert client.get("/api/picks", params={"month": "2025-01"}).status_code == 404
        assert client.get("/api/picks", params={"month": "2026-10"}).status_code == 200


def test_today_costs_the_same_queries_for_5_and_for_50_holdings(world: World) -> None:
    world.stocks(60)
    october(world, 60)

    def count(holdings: int) -> int:
        on = SYNC_DAY + timedelta(days=holdings)
        world.holds([(i, "10") for i in range(1, holdings + 1)], on=on)
        app = create_app(Settings(raw_data_dir=world.store), clock=FakeClock(NOW, timedelta(0)))
        seen: list[str] = []
        event.listen(app.state.engine, "before_cursor_execute", lambda *args: seen.append(args[2]))
        with api_client(app) as client:
            response = client.get("/api/picks/today")
        assert response.status_code == 200
        assert len(response.json()["actions"]) == max(25, holdings)
        return len(seen)

    assert count(5) == count(50)


def test_a_locked_portfolio_keeps_the_fund_list_and_leaves_out_what_he_holds(
    world: World,
) -> None:
    world.stocks(40)
    october(world)
    world.holds([(1, "50"), (2, "10"), (40, "10")])
    held = {p["isin"] for p in get(world, "/api/picks")["picks"] if p["held"]}
    assert held == {isin(1), isin(2)}

    lock_portfolio(world.engine)

    body = get(world, "/api/picks")
    assert [p["rank"] for p in body["picks"]] == list(range(1, 26))
    assert {p["held"] for p in body["picks"]} == {None}
    with world.client() as client:
        assert client.get("/api/picks/today").status_code == 423
