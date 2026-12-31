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
from alphapulse.models import Instrument, MarketDay, PriceBar
from alphapulse.models.enums import AssetClass, ListedAction, MarketDayKind, Source, Timeframe
from alphapulse.settings import Settings
from alphapulse.today_api import (
    TodayFactsOut,
    TodayHoldOut,
    TodayMarketOut,
    TodayStockOut,
    TodayTaxOut,
)
from alphapulse.trendcalm.rule import OwnLot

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
        "opens_at": "2025-06-02T09:15:00+05:30",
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
    rule_numbers = ("rule_version", "slots", "buy_rank", "hold_rank", "sector_cap")
    assert tuple(day[k] for k in rule_numbers) == (2, 12, 15, 60, 3)
    assert 0 < day["kept"] <= 12
    market = day["market"]
    assert market["regime"] in {"green", "amber"}
    assert Decimal(market["nifty500"]) > Decimal(market["nifty500_ema200"])
    assert Decimal(market["nifty500_vs_ema_pct"]) > 0
    assert market["breadth_line"] == "50"
    verbs = {c["verb"] for c in day["calls"]}
    assert {"sell", "buy"} <= verbs
    sale = next(c for c in day["calls"] if c["verb"] == "sell" and c["order"] is not None)
    shares = sale["order"]["shares"]
    assert sale["progress"] == {"state": "open", "filled": 0, "left": shares}
    assert sale["later"] is None
    facts = sale["facts"]
    assert set(facts) >= {"rank", "close", "ema50", "ema200", "fund_rank", "atr", "exit_line"}
    assert facts["exit_line"] == facts["ema200"]
    exit_pct = (Decimal(facts["ema200"]) - Decimal(facts["close"])) / Decimal(facts["close"])
    assert Decimal(facts["exit_pct"]) == (exit_pct * 100).quantize(Decimal("0.01"))
    buy = next(c for c in day["calls"] if c["verb"] == "buy" and c["order"] is not None)
    assert buy["later"] is None and buy["order"]["limit"] == buy["limit"]
    # One share at the limit with its charges, so the page can size a buy from his money.
    assert Decimal(buy["share_cost"]) > Decimal(buy["limit"]) > Decimal(buy["facts"]["close"])
    assert Decimal(buy["target"]) == Decimal(day["slot"])
    assert Decimal(buy["exit_from_limit_pct"]) < Decimal(buy["facts"]["exit_pct"])
    # Shares bought on the day turn long-term a year and a day later.
    assert buy["long_term_from"] == "2026-06-03"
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
    assert before["opens_at"] == "2025-06-02T09:15:00+05:30"


def test_hours_come_from_the_stored_calendar_with_none_on_a_weekend_or_a_holiday(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    holiday, special = date(2025, 6, 3), date(2025, 6, 8)
    with Session(clean_ops) as session:
        session.add_all(
            [
                MarketDay(
                    day=holiday,
                    kind=MarketDayKind.HOLIDAY,
                    description="A holiday",
                    source=Source.MANUAL,
                ),
                MarketDay(
                    day=special,
                    kind=MarketDayKind.SPECIAL_SESSION,
                    description="A Sunday session",
                    opens_at=at(special, 18),
                    closes_at=at(special, 19),
                    source=Source.MANUAL,
                ),
            ]
        )
        session.commit()

    def hours(day: date) -> tuple[str | None, str | None]:
        body = get(clean_ops, at(day, 12))
        return body["opens_at"], body["closes_at"]

    assert hours(date(2025, 6, 7)) == hours(holiday) == (None, None)
    assert hours(special) == ("2025-06-08T18:00:00+05:30", "2025-06-08T19:00:00+05:30")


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
    assert (hedge["symbol"], hedge["close"], hedge["value"]) == ("GOLDBEES", None, None)


def test_a_hold_and_a_sale_carry_their_long_term_dates() -> None:
    lots = (
        OwnLot(date(2026, 6, 1), Decimal(30), Decimal(120)),
        OwnLot(date(2026, 9, 1), Decimal(20), Decimal(80)),
    )
    sold = held(1, 50, rank=150, up=False, lots=lots)
    kept = held(2, 50, lots=lots)
    day = rule.day(TODAY, SESSION, [sold, kept, *holds(5)], Decimal(0), None)
    calls = {c.stock.symbol: c for c in day.calls}
    sale, hold = calls["S1"], calls["S2"]
    assert isinstance(sale, rule.Sell) and isinstance(hold, rule.Hold)
    tax = TodayTaxOut.of(sale.tax)
    assert tax is not None
    assert [(w.quantity, w.long_term_from) for w in tax.short] == [("30", date(2027, 6, 2))]
    assert [(w.quantity, w.long_term_from) for w in tax.waits] == [("20", date(2027, 9, 2))]
    out = TodayHoldOut(
        stock=TodayStockOut.of(hold.stock),
        held="50",
        value="5000.00",
        facts=TodayFactsOut.of(hold.facts),
        short=None,
    )
    assert out.facts.exit_line == "90.00" and out.facts.exit_pct == "-10.00"
    assert TodayMarketOut.of(None) is None
    red = TodayMarketOut.of(rule.Market(Decimal(90), Decimal(100), Decimal(30)))
    assert red is not None and (red.regime, red.nifty500_vs_ema_pct) == ("red", "-10.00")
