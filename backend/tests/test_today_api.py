"""`GET /api/today`: the newest stored day behind the portfolio lock, each order's progress,
what changed since the day before, and why today's calls are not built yet."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from api_client import api_client, lock_portfolio
from conftest import FakeClock
from ledger_seed import listed_action
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session
from test_daily_rule import SESSION, TODAY, held, holds
from test_daily_store import (
    MONDAY,
    SHARES,
    TUESDAY,
    at,
    everything,
    ids,
    next_session,
    run,
    sync,
)
from trendcalm_seed import SIGNAL

from alphapulse.api import create_app
from alphapulse.daily import rule
from alphapulse.models import Instrument, PriceBar
from alphapulse.models.enums import AssetClass, ListedAction, Timeframe
from alphapulse.settings import Settings
from alphapulse.today_api import TodayBuyOut

__all__ = ["ids"]


def instrument_id(engine: Engine, isin: str) -> int:
    with Session(engine) as session:
        return session.scalars(select(Instrument.id).where(Instrument.isin == isin)).one()


def get(engine: Engine, when: datetime) -> Any:
    clock = FakeClock(when, step=timedelta(0))
    with api_client(create_app(Settings(), clock=clock)) as client:
        response = client.get("/api/today")
        assert response.status_code == 200, response.text
        return response.json()


def test_today_needs_the_portfolio_unlock(clean_ops: Engine) -> None:
    lock_portfolio(clean_ops)
    clock = FakeClock(at(MONDAY, 9), step=timedelta(0))
    with api_client(create_app(Settings(), clock=clock)) as client:
        assert client.get("/api/today").status_code == 423


def test_before_any_day_it_says_what_it_waits_for(clean_ops: Engine, ids: dict[int, int]) -> None:
    body = get(clean_ops, at(MONDAY, 9))
    assert body == {
        "waiting": "no_groww_sync",
        "groww_synced_at": None,
        "closed": False,
        "closes_at": "2025-06-02T15:30:00+05:30",
        "day": None,
    }


def test_a_built_day_lists_its_calls_with_orders_and_progress(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))

    body = get(clean_ops, at(MONDAY, 9, 5))
    assert body["waiting"] is None
    day = body["day"]
    assert (day["trade_date"], day["prices_session"]) == ("2025-06-02", "2025-05-30")
    assert day["groww_synced_at"] == "2025-06-02T08:52:00+05:30"
    assert (day["freed_cash"], day["pool"]) == ("0.00", 24)
    rule_numbers = ("slots", "order_slots", "most_slots", "trim_slots", "sector_cap", "buy_rank")
    assert tuple(day[k] for k in rule_numbers) == (20, 2, 2, "2.5", 5, 20)
    verbs = {c["verb"] for c in day["calls"]}
    assert {"sell", "buy", "hold"} <= verbs
    sale = next(c for c in day["calls"] if c["verb"] == "sell" and c["order"] is not None)
    shares = sale["order"]["shares"]
    assert sale["progress"] == {"state": "open", "filled": 0, "left": shares}
    assert sale["later"] is None
    assert set(sale["facts"]) >= {"rank", "close", "ema50", "ema200", "fund_rank"}
    waiting = next(c for c in day["calls"] if c["verb"] == "buy")
    assert (waiting["order"], waiting["later"], waiting["progress"]) == (None, "no_cash", None)
    # One share at the limit with its charges, so the page can say whether a slot buys one.
    assert Decimal(waiting["share_cost"]) > Decimal(waiting["facts"]["close"])
    assert day["since"] is None

    sold = everything(ids)
    del sold[instrument_id(clean_ops, sale["stock"]["isin"])]
    sync(clean_ops, at(MONDAY, 16, 30), sold)
    later = get(clean_ops, at(MONDAY, 17))
    again = next(c for c in later["day"]["calls"] if c["stock"] == sale["stock"])
    assert again["progress"] == {"state": "done", "filled": shares, "left": 0}


def test_a_part_filled_order_says_what_is_left_and_keeps_its_order(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    calls = get(clean_ops, at(MONDAY, 9, 5))["day"]["calls"]
    sale = next(c for c in calls if c["verb"] == "sell" and c["order"] is not None)
    assert sale["order"]["shares"] == int(SHARES)

    part = everything(ids) | {instrument_id(clean_ops, sale["stock"]["isin"]): "4"}
    sync(clean_ops, at(MONDAY, 11), part)
    calls = get(clean_ops, at(MONDAY, 11, 5))["day"]["calls"]
    again = next(c for c in calls if c["stock"] == sale["stock"])
    assert again["progress"] == {"state": "partly", "filled": 6, "left": 4}
    assert again["order"] == sale["order"]


def test_from_the_instant_the_session_closes_the_day_is_not_todays_to_place(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))

    before = get(clean_ops, at(MONDAY, 15, 29))
    assert (before["closed"], before["closes_at"]) == (False, "2025-06-02T15:30:00+05:30")
    body = get(clean_ops, at(MONDAY, 15, 30))
    assert (body["closed"], body["waiting"]) == (True, None)
    assert body["day"]["trade_date"] == MONDAY.isoformat()
    assert get(clean_ops, at(date(2025, 6, 7), 12))["closes_at"] is None


def test_next_morning_before_groww_syncs_the_last_day_shows_and_says_why(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    next_session(clean_ops, ids, MONDAY)

    body = get(clean_ops, at(TUESDAY, 8, 30))
    assert body["waiting"] == "groww_not_today"
    assert body["day"]["trade_date"] == MONDAY.isoformat()

    sync(clean_ops, at(TUESDAY, 8, 52), everything(ids))
    assert get(clean_ops, at(TUESDAY, 8, 55))["waiting"] == "not_built"
    run(clean_ops, at(TUESDAY, 9))
    body = get(clean_ops, at(TUESDAY, 9))
    assert body["waiting"] is None
    assert body["day"]["since"]["previous"] == MONDAY.isoformat()
    assert body["day"]["trade_date"] == date(2025, 6, 3).isoformat()


def test_a_no_call_for_a_corporate_action_has_no_value(
    clean_ops: Engine, ids: dict[int, int], tmp_path: Path
) -> None:
    with Session(clean_ops) as session:
        stock = session.get_one(Instrument, ids[1])
        listed_action(session, tmp_path, stock, ListedAction.BONUS, MONDAY, (1, 1))
        isin = stock.isin
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))

    calls = get(clean_ops, at(MONDAY, 9, 5))["day"]["calls"]
    (call,) = (c for c in calls if c["stock"]["isin"] == isin)
    assert (call["verb"], call["why"], call["value"]) == ("no_call", "corporate_action", None)


def test_a_no_call_without_the_sessions_close_has_no_value(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == ids[1], PriceBar.starts_at >= at(SIGNAL, 0)
            )
        )
        isin = session.get_one(Instrument, ids[1]).isin
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))

    calls = get(clean_ops, at(MONDAY, 9, 5))["day"]["calls"]
    (call,) = (c for c in calls if c["stock"]["isin"] == isin)
    assert (call["verb"], call["why"], call["value"]) == ("no_call", "no_close", None)


def test_gold_priced_only_before_the_session_has_no_value(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        gold = Instrument(
            isin="INF204KB17I5", symbol="GOLDBEES", name="Gold BeES", asset_class=AssetClass.GOLD
        )
        session.add(gold)
        session.flush()
        session.add(
            PriceBar(
                instrument_id=gold.id,
                timeframe=Timeframe.DAY,
                starts_at=at(SIGNAL - timedelta(days=5), 0),
                open=Decimal(60),
                high=Decimal(60),
                low=Decimal(60),
                close=Decimal(60),
                volume=1,
            )
        )
        session.commit()
        gold_id = gold.id
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids) | {gold_id: "100"})
    run(clean_ops, at(MONDAY, 9))

    (hedge,) = get(clean_ops, at(MONDAY, 9, 5))["day"]["hedge"]
    assert (hedge["symbol"], hedge["value"]) == ("GOLDBEES", None)


def test_a_top_up_says_whether_the_money_or_the_slot_set_its_shares() -> None:
    # 10 shares of a top-ranked stock, 1,000 of the slot: 2,000 freed buys 19 of the 88 more a
    # slot would take, and 50,000 buys all of them.
    part = held(1, 10, rank=5)
    for freed, by_money in ((2_000, True), (50_000, False)):
        day = rule.day(TODAY, SESSION, [part, *holds(20)], Decimal(freed))
        buy = next(c for c in day.calls if isinstance(c, rule.Buy))
        assert isinstance(buy.order, rule.LimitOrder)
        assert TodayBuyOut.of(buy, None, day.slot).by_money is by_money
