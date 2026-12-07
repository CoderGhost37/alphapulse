"""`GET /api/overview`: every card's figures behind the portfolio lock, and the reason a card
gives when it cannot be worked out."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import (
    BUY,
    ELSS_CODE,
    NOW,
    RELIANCE,
    SELL,
    TCS,
    close,
    demat,
    entry,
    folio,
    fund,
    instrument,
    listed_action,
    nav,
    scheme,
    trade,
)
from picks_seed import groww, isin
from sqlalchemy import Engine, event, select, text
from sqlalchemy.orm import Session
from test_picks_api import World, october
from test_picks_plan import HOLDINGS, run, split, tick
from trendcalm_seed import artifact, market

from alphapulse import overview_api
from alphapulse.api import create_app
from alphapulse.holdings.valuation import portfolio
from alphapulse.ledger import accounts, actions
from alphapulse.models import Account, IndexBar, Instrument, TrendCalmRun
from alphapulse.models.enums import (
    AccountKind,
    CorporateActionType,
    ListedAction,
    SchemeTaxClass,
)
from alphapulse.overview import read
from alphapulse.overview_api import FAILED
from alphapulse.picks import plan_store
from alphapulse.settings import Settings
from alphapulse.tax.profile import set_tax_profile, tax_profile
from alphapulse.tax.rules import sync_tax_rules
from alphapulse.trendcalm import rule, store

D = Decimal


def client_at(engine: Engine, at: datetime = NOW) -> TestClient:
    return api_client(create_app(Settings(), clock=FakeClock(at, step=timedelta(0))))


def overview(engine: Engine, at: datetime = NOW) -> dict[str, Any]:
    with client_at(engine, at) as client:
        response = client.get("/api/overview")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def nifty(session: Session, closes: list[tuple[date, str]]) -> None:
    raw = artifact(session)
    for day, value in closes:
        price = D(value)
        session.add(
            IndexBar(
                index_code="NIFTY 50",
                day=day,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=0,
                raw_artifact_id=raw,
            )
        )
    session.flush()


@pytest.fixture
def book(clean_ops: Engine) -> Iterator[Engine]:
    """10 RELIANCE bought at 1,000 on 1 Oct 2026, closing at 1,250 on 19 Nov, and the Nifty 50
    at 20,000 then, 21,000 at October's end and 22,000 on 19 Nov.
    """
    with Session(clean_ops) as session:
        reliance = instrument(session, RELIANCE, "RELIANCE")
        trade(session, demat(session), RELIANCE, entry(BUY, date(2026, 10, 1), "10", "1000"))
        close(session, reliance, date(2026, 11, 19), "1250")
        nifty(
            session,
            [
                (date(2026, 10, 1), "20000"),
                (date(2026, 10, 30), "21000"),
                (date(2026, 11, 19), "22000"),
            ],
        )
        session.commit()
    yield clean_ops


def test_with_nothing_stored_every_card_says_why(clean_ops: Engine) -> None:
    body = overview(clean_ops)

    assert body["as_of"] == "2026-11-20"
    assert body["next_steps"]["month"] is None
    assert body["next_steps"]["has_plan"] is False
    assert body["index"]["reason"] == (
        "No trade is in the ledger yet, so there is nothing to compare."
    )
    assert body["index"]["left_out"] == {"count": 0, "value": "0.00", "unpriced": 0}
    assert body["allowance"]["reason"].startswith("No stored tax rule gives this year's allowance")
    assert (body["where"]["slices"], body["where"]["total"]) == ([], "0.00")
    assert body["largest"]["holdings"] == []
    assert body["fund_picks"]["reason"] == "No fund list is stored yet."
    assert body["trend_calm"]["reason"] == read.TREND_CALM_MISSING
    assert body["freshness"]["groww"] == {
        "day": None,
        "age_days": None,
        "fresh": False,
        "behind": 0,
    }


def test_the_route_is_behind_the_portfolio_lock(clean_ops: Engine) -> None:
    lock_portfolio(clean_ops)

    with client_at(clean_ops) as client:
        assert client.get("/api/overview").status_code == 423


def test_the_index_card_puts_the_same_rupees_in_the_nifty_50_on_the_same_days(
    book: Engine,
) -> None:
    index = overview(book)["index"]

    # 10,000 bought 0.5 of the index at 20,000, worth 11,000 at 22,000.
    assert {key: index[key] for key in ("reason", "value", "put_in", "gain")} == {
        "reason": None,
        "value": "12500.00",
        "put_in": "10000.00",
        "gain": "2500.00",
    }
    assert (index["twin_value"], index["twin_gain"], index["ahead"]) == (
        "11000.00",
        "1000.00",
        "1500.00",
    )
    assert index["twin_as_of"] == "2026-11-19"
    assert index["points"] == [
        {"day": "2026-10-30", "priced_on": "2026-10-30", "put_in": "10000.00", "twin": "10500.00"},
        {"day": "2026-11-19", "priced_on": "2026-11-19", "put_in": "10000.00", "twin": "11000.00"},
    ]
    assert index["stale_prices"] == []


def test_when_he_took_out_more_than_the_index_had_both_sides_count_what_they_paid_out(
    clean_ops: Engine,
) -> None:
    with Session(clean_ops) as session:
        reliance = instrument(session, RELIANCE, "RELIANCE")
        account = demat(session)
        trade(session, account, RELIANCE, entry(BUY, date(2026, 10, 1), "10", "1000"))
        trade(session, account, RELIANCE, entry(SELL, date(2026, 10, 30), "5", "3000"))
        close(session, reliance, date(2026, 11, 19), "2500")
        nifty(
            session,
            [
                (date(2026, 10, 1), "20000"),
                (date(2026, 10, 30), "21000"),
                (date(2026, 11, 19), "22000"),
            ],
        )
        session.commit()

    index = overview(clean_ops)["index"]

    # The twin's 0.5 units were worth 10,500 when he took out 15,000: it pays all and is out.
    assert (index["twin_value"], index["twin_paid_out"], index["twin_short"]) == (
        "0.00",
        "10500.00",
        "4500.00",
    )
    assert index["twin_short_since"] == "2026-10-30"
    # 12,500 held and 15,000 taken out, against nothing held and 10,500 paid out.
    assert (index["value"], index["taken_out"], index["ahead"]) == (
        "12500.00",
        "15000.00",
        "17000.00",
    )
    assert (index["gain"], index["twin_gain"]) == ("17500.00", "500.00")
    assert index["value_as_of"] == "2026-11-19"
    assert all(D(point["twin"]) >= 0 for point in index["points"])


def test_a_holding_priced_more_than_a_week_before_the_newest_price_is_named(
    book: Engine,
) -> None:
    with Session(book) as session:
        tcs = instrument(session, TCS, "TCS")
        account = session.scalars(select(Account).where(Account.institution == "Groww")).one()
        trade(session, account, TCS, entry(BUY, date(2026, 10, 1), "2", "3000"))
        close(session, tcs, date(2026, 11, 5), "3100")
        session.commit()

    index = overview(book)["index"]

    assert (index["value_as_of"], index["value_from"]) == ("2026-11-19", "2026-11-05")
    assert index["stale_prices"] == [{"label": "TCS", "day": "2026-11-05"}]


def test_a_groww_count_the_trades_do_not_match_withholds_the_comparison(book: Engine) -> None:
    with Session(book) as session:
        reliance = session.scalars(select(Instrument).where(Instrument.isin == RELIANCE)).one()
        groww(session, date(2026, 11, 19), [(reliance.id, "7", "1000")])
        session.commit()

    index = overview(book)["index"]

    assert index["reason"].startswith("Groww holds 7 of RELIANCE and your imported trades hold 10")
    assert (index["fix"], index["value"]) == ("portfolio", None)


def test_a_holding_groww_counts_differently_is_valued_at_growws_count_with_no_gain(
    book: Engine,
) -> None:
    with Session(book) as session:
        reliance = session.scalars(select(Instrument).where(Instrument.isin == RELIANCE)).one()
        groww(session, date(2026, 11, 19), [(reliance.id, "7", "1000")])
        session.commit()

    body = overview(book)

    flagged = [{"label": "RELIANCE", "fix": "portfolio", "doubt": "count_differs", "valued": True}]
    assert body["where"]["slices"] == [
        {"kind": "other_stock", "value": "8750.00", "percent": "100.00"}
    ]
    assert body["sectors"]["bars"][0]["value"] == "8750.00"
    (holding,) = body["largest"]["holdings"]
    assert (holding["value"], holding["gain"], holding["gain_percent"]) == ("8750.00", None, None)
    for card in ("where", "sectors", "largest", "allowance"):
        assert body[card]["unvouched"] == flagged, card


def test_a_split_waiting_comes_first_even_when_growws_count_differs_too(
    book: Engine, tmp_path: Path
) -> None:
    with Session(book) as session:
        reliance = session.scalars(select(Instrument).where(Instrument.isin == RELIANCE)).one()
        listed_action(session, tmp_path, reliance, ListedAction.SPLIT, date(2026, 11, 10), (1, 2))
        groww(session, date(2026, 11, 19), [(reliance.id, "20", "500")])
        session.commit()

    body = overview(book)

    assert body["index"]["reason"].startswith("A split or bonus of RELIANCE")
    assert body["index"]["fix"] == "alerts"
    flagged = [{"label": "RELIANCE", "fix": "alerts", "doubt": "split_pending", "valued": True}]
    assert body["where"]["unvouched"] == flagged
    # Valued at Groww's 20, the count after the split, with no gain.
    assert body["where"]["slices"][0]["value"] == "25000.00"
    (holding,) = body["largest"]["holdings"]
    assert (holding["gain"], holding["no_lots"]) == (None, False)


def test_a_holding_with_no_groww_count_to_fall_back_on_is_named_and_not_valued(
    clean_ops: Engine, tmp_path: Path
) -> None:
    with Session(clean_ops) as session:
        reliance = instrument(session, RELIANCE, "RELIANCE")
        for number in ("Z1", "Z2"):
            other = accounts.create_account(session, AccountKind.DEMAT, "Zerodha", number, now=NOW)
            trade(session, other, RELIANCE, entry(BUY, date(2025, 12, 1), "10", "1000"))
        close(session, reliance, date(2026, 11, 19), "1250")
        listed_action(session, tmp_path, reliance, ListedAction.SPLIT, date(2026, 11, 10), (1, 2))
        session.commit()

    body = overview(clean_ops)

    flagged = [{"label": "RELIANCE", "fix": "alerts", "doubt": "split_pending", "valued": False}]
    for card in ("where", "largest", "allowance"):
        assert body[card]["unvouched"] == flagged, card
    assert (body["where"]["slices"], body["where"]["unpriced"]) == ([], [])
    assert (body["largest"]["holdings"], body["largest"]["unpriced"]) == ([], 0)


def test_a_groww_snapshot_older_than_the_latest_trade_is_no_count_to_fall_back_on(
    book: Engine,
) -> None:
    with Session(book) as session:
        reliance = session.scalars(select(Instrument).where(Instrument.isin == RELIANCE)).one()
        groww(session, date(2026, 9, 30), [(reliance.id, "3", "1000")])
        session.commit()

    body = overview(book)

    assert body["where"]["unvouched"] == [
        {"label": "RELIANCE", "fix": "portfolio", "doubt": "count_differs", "valued": False}
    ]
    assert body["where"]["slices"] == []


def test_a_split_waiting_to_be_confirmed_withholds_the_comparison(
    book: Engine, tmp_path: Path
) -> None:
    with Session(book) as session:
        reliance = session.scalars(select(Instrument).where(Instrument.isin == RELIANCE)).one()
        listed_action(session, tmp_path, reliance, ListedAction.SPLIT, date(2026, 11, 10), (1, 2))
        session.commit()

    index = overview(book)["index"]

    assert index["reason"].startswith("A split or bonus of RELIANCE is waiting to be confirmed")
    assert index["fix"] == "alerts"


def test_a_split_entered_after_a_holding_was_sold_does_not_block_the_comparison(
    book: Engine,
) -> None:
    with Session(book) as session:
        tcs = instrument(session, TCS, "TCS")
        account = session.scalars(select(Account).where(Account.institution == "Groww")).one()
        trade(session, account, TCS, entry(BUY, date(2026, 10, 1), "2", "3000"))
        trade(session, account, TCS, entry(SELL, date(2026, 10, 15), "2", "3100"))
        nifty(session, [(date(2026, 10, 15), "20500")])
        actions.add_action(
            session, tcs, CorporateActionType.SPLIT, date(2026, 11, 2), 1, 2, now=NOW
        )
        session.commit()

    index = overview(book)["index"]

    assert index["reason"] is None
    assert index["put_in"] == "9800.00"


def test_the_book_cards_share_his_holdings(book: Engine) -> None:
    body = overview(book)

    assert body["where"]["slices"] == [
        {"kind": "other_stock", "value": "12500.00", "percent": "100.00"}
    ]
    assert (body["where"]["fund_list_known"], body["where"]["trend_calm_known"]) == (False, False)
    assert body["sectors"]["bars"] == [
        {"label": "No sector", "value": "12500.00", "percent": "100.00"}
    ]
    assert body["sectors"]["heavy"] is None
    assert body["largest"]["holdings"] == [
        {
            "key": RELIANCE,
            "label": "RELIANCE",
            "name": "RELIANCE Ltd",
            "value": "12500.00",
            "percent": "100.00",
            "gain": "2500.00",
            "gain_percent": "25.0000",
            "no_lots": False,
        }
    ]
    assert body["freshness"]["prices"] == {
        "day": "2026-11-19",
        "age_days": 1,
        "fresh": True,
        "behind": 0,
    }


def test_the_same_holding_in_two_accounts_is_one_of_the_largest(book: Engine) -> None:
    with Session(book) as session:
        other = demat(session, "Second")
        trade(session, other, RELIANCE, entry(BUY, date(2026, 10, 1), "5", "1100"))
        session.commit()

    holdings = overview(book)["largest"]["holdings"]

    # 15 shares at 1,250, which cost 10,000 and 5,500.
    assert [
        (h["key"], h["value"], h["percent"], h["gain"], h["gain_percent"]) for h in holdings
    ] == [(RELIANCE, "18750.00", "100.00", "3250.00", "20.9677")]


def test_a_groww_holding_at_none_is_not_counted_as_left_out_or_unmatched(book: Engine) -> None:
    with Session(book) as session:
        reliance = session.scalars(select(Instrument).where(Instrument.isin == RELIANCE)).one()
        tcs = instrument(session, TCS, "TCS")
        groww(session, date(2026, 11, 19), [(reliance.id, "10", "1000"), (tcs.id, "0", None)])
        session.commit()

    body = overview(book)

    assert body["index"]["left_out"] == {"count": 0, "value": "0.00", "unpriced": 0}
    assert body["freshness"]["trades"]["behind"] == 0


def test_portfolio_without_rates_works_out_no_xirr_and_values_the_same(book: Engine) -> None:
    with Session(book) as session:
        full = portfolio(session, NOW)
        quick = portfolio(session, NOW, rates=False)

    assert full.totals.xirr.percent is not None
    assert quick.totals.xirr.percent is None
    assert quick.totals.xirr.reason == "The rate was not worked out for this read."
    assert all(row.xirr.percent is None for group in quick.accounts for row in group.holdings)
    assert (quick.totals.value, quick.totals.invested) == (full.totals.value, full.totals.invested)


def test_a_holding_with_no_price_leaves_the_index_card_with_its_reason(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        instrument(session, TCS, "TCS")
        trade(session, demat(session), TCS, entry(BUY, date(2026, 10, 1), "1", "3000"))
        session.commit()

    body = overview(clean_ops)

    assert body["index"]["reason"].startswith("A holding in the ledger has no price yet")
    assert body["where"]["unpriced"] == ["TCS"]
    assert body["freshness"]["prices"]["behind"] == 1
    assert (body["sectors"]["unpriced"], body["largest"]["unpriced"]) == (1, 1)


def test_a_card_that_fails_says_so_and_the_others_still_show(
    book: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(read, "sectors", broken)

    body = overview(book)

    assert body["sectors"] == {
        "reason": FAILED,
        "bars": [],
        "stock_value": None,
        "heavy": None,
        "unpriced": 0,
        "unvouched": [],
    }
    assert body["index"]["value"] == "12500.00"
    assert body["largest"]["holdings"][0]["label"] == "RELIANCE"


def test_a_card_failing_on_a_sql_error_leaves_later_cards_reading(
    book: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(session: Session, *_: object) -> None:
        session.execute(text("SELECT * FROM no_such_table"))

    monkeypatch.setattr(read, "sectors", broken)

    body = overview(book)

    assert body["sectors"]["reason"] == FAILED
    assert body["largest"]["holdings"][0]["label"] == "RELIANCE"
    assert body["freshness"]["prices"]["day"] == "2026-11-19"
    assert body["trend_calm"]["reason"] == read.TREND_CALM_MISSING


def test_when_the_holdings_cannot_be_read_no_card_counts_him_as_holding_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(overview_api, "portfolio", broken)

    body = world_overview(world)

    assert (body["fund_picks"]["month"], body["fund_picks"]["held"]) == ("2026-10-01", None)
    for card in ("index", "allowance", "where", "sectors", "largest", "freshness"):
        assert body[card]["reason"] == FAILED, card


# The plan and the two rules, in test_picks_api's world: Groww holds 50 of stock 1, 10 of stock 30
# and 10 of stock 40, every stock closing at 100.


@pytest.fixture
def world(clean_ops: Engine, tmp_path: Path) -> World:
    found = World(clean_ops, tmp_path)
    found.stocks(40)
    october(found)
    found.holds(HOLDINGS)
    return found


def world_overview(world: World) -> dict[str, Any]:
    with world.client() as client:
        response = client.get("/api/overview")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_without_a_plan_next_steps_says_why(world: World) -> None:
    steps = world_overview(world)["next_steps"]

    assert (steps["month"], steps["has_plan"], steps["waiting"], steps["steps"]) == (
        "2026-10-01",
        False,
        "not_built",
        [],
    )


def test_next_steps_are_the_first_three_not_done_sales_first(world: World) -> None:
    run(world)

    steps = world_overview(world)["next_steps"]

    assert steps["has_plan"] is True
    first = steps["steps"]
    # Today's order: the plan's sales, then its buys, each as the plan lists them.
    assert [s["action"] for s in first] == ["sell", "trim", "buy"]
    assert first[0] == {
        "isin": isin(40),
        "name": "Stock 40 Limited",
        "symbol": "S40",
        "action": "sell",
        "shares": "10",
        "amount": "1000.00",
        "part_done": False,
        "check": False,
    }
    assert first[1]["isin"] == isin(1)
    assert steps["left"] == steps["total"]

    plan_id = world_plan_id(world)
    assert tick(world, plan_id, 40).status_code == 200
    after = world_overview(world)["next_steps"]
    assert isin(40) not in [s["isin"] for s in after["steps"]]
    assert after["left"] == steps["left"] - 1


def test_a_step_whose_count_groww_does_not_expect_shows_no_count(world: World) -> None:
    run(world)
    # Groww now shows 60 of stock 1, which the plan sized a trim of from 50.
    world.holds([(1, "60"), (30, "10"), (40, "10")], on=date(2026, 11, 23))

    steps = {s["isin"]: s for s in world_overview(world)["next_steps"]["steps"]}

    assert (steps[isin(1)]["check"], steps[isin(1)]["shares"], steps[isin(1)]["amount"]) == (
        True,
        None,
        None,
    )
    assert (steps[isin(40)]["check"], steps[isin(40)]["shares"]) == (False, "10")


def test_a_split_on_the_plan_flags_every_step_as_today_does(world: World) -> None:
    run(world)
    # Ex on the build day and recorded after it: Today warns about the whole plan.
    split(world, 40, date(2026, 11, 23))

    steps = world_overview(world)["next_steps"]["steps"]

    assert [(s["check"], s["shares"], s["amount"]) for s in steps] == [(True, None, None)] * 3


def statements(world: World) -> list[str]:
    """Every SQL statement one GET /api/overview sends."""
    sent: list[str] = []

    def record(_conn: object, _cursor: object, statement: str, *_: object) -> None:
        sent.append(statement)

    with world.client() as client:
        event.listen(Engine, "before_cursor_execute", record)
        try:
            assert client.get("/api/overview").status_code == 200
        finally:
            event.remove(Engine, "before_cursor_execute", record)
    return sent


def test_the_route_reads_each_shared_input_once(world: World) -> None:
    run(world)
    with Session(world.engine) as session:
        sync_tax_rules(session, now=NOW)
        session.commit()

    sent = statements(world)

    def count(table: str) -> int:
        return sum(
            1 for sql in sent if f"FROM {table}" in sql and sql.lstrip().startswith("SELECT")
        )

    assert count("tax_rule") == 1
    assert count("trendcalm_review") == 1
    # The plan's own reader and the lists each read the month once; freshness takes it from them.
    assert count("fund_month") == 2
    # Portfolio's closes and the plan's; freshness takes its prices from Portfolio's book.
    assert sum(1 for sql in sent if "DISTINCT ON (price_bar.instrument_id)" in sql) == 2
    # No news for Today's dialog.
    assert count("news_item") == 0


def world_plan_id(world: World) -> int:
    with world.client() as client:
        body = client.get("/api/picks/today").json()
    return int(body["plan"]["id"])


def test_the_money_by_kind_counts_groww_holdings_against_the_fund_list(world: World) -> None:
    body = world_overview(world)

    # Stock 1 is on the list; stocks 30 and 40 are below its 25.
    assert body["where"]["slices"] == [
        {"kind": "fund_list", "value": "5000.00", "percent": "71.43"},
        {"kind": "other_stock", "value": "2000.00", "percent": "28.57"},
    ]
    assert body["index"]["left_out"] == {"count": 3, "value": "7000.00", "unpriced": 0}
    # Groww lists them with no lots yet, which is not a gain withheld.
    assert [h["no_lots"] for h in body["largest"]["holdings"]] == [True, True, True]
    assert body["fund_picks"] == {
        "reason": None,
        "month": "2026-10-01",
        "next_due": "2026-12-12",
        "held": 1,
        "size": 25,
    }
    fresh = body["freshness"]
    assert (fresh["groww"]["day"], fresh["groww"]["fresh"]) == ("2026-11-21", True)
    assert (fresh["fund_list"]["day"], fresh["fund_list"]["fresh"]) == ("2026-10-01", True)
    assert (fresh["trades"]["fresh"], fresh["trades"]["behind"]) == (False, 3)


def broken(*_: object) -> None:
    raise RuntimeError("boom")


def test_a_fund_list_that_cannot_be_read_hides_neither_the_ring_nor_the_other_rule(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(read, "fund_list", broken)

    body = world_overview(world)

    assert body["fund_picks"]["reason"] == FAILED
    assert body["trend_calm"]["reason"] == read.TREND_CALM_MISSING
    assert body["where"]["reason"] is None
    assert body["where"]["fund_list_unreadable"] is True
    assert body["where"]["slices"] == [
        {"kind": "other_stock", "value": "7000.00", "percent": "100.00"}
    ]


def test_a_trend_and_calm_list_that_cannot_be_read_hides_neither_the_ring_nor_fund_picks(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(read, "trend_calm_list", broken)

    body = world_overview(world)

    assert body["fund_picks"]["held"] == 1
    assert (body["where"]["trend_calm_unreadable"], body["where"]["fund_list_unreadable"]) == (
        True,
        False,
    )
    assert body["where"]["slices"][0]["kind"] == "fund_list"


def test_a_plan_that_cannot_be_read_says_the_stated_cash_is_not_known(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plan_store, "today", broken)

    body = world_overview(world)

    assert body["next_steps"]["reason"] == FAILED
    assert (body["where"]["cash_unknown"], body["where"]["cash"]) == (True, None)


TRADE = datetime(2025, 6, 2, 9, 0, tzinfo=UTC)


def test_the_trend_and_calm_card_reads_the_stored_review_and_record(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        market(session)
        session.commit()
    store.take(clean_ops, TRADE, [rule.TREND20])

    card = overview(clean_ops, TRADE)["trend_calm"]

    assert card["reason"] is None
    assert (card["latest_trade"], card["next_trade"]) == ("2025-06-02", "2025-12-01")
    # The review of 2 Jun 2025 waits for its closes; the first stored, of 2 Dec 2024, is where
    # following the rule here began.
    assert (card["review_open"], card["started"], card["waiting"]) == (True, "2024-12-02", None)
    assert (card["size"], card["held"]) == (20, 0)
    assert card["rule_a_year"] is not None
    assert card["rule_worst_fall"] is not None
    assert len(card["chart"]) >= 2


def test_the_trend_and_calm_card_names_a_review_waiting_for_its_closes(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        market(session)
        session.commit()
    store.take(clean_ops, TRADE, [rule.TREND20])
    with Session(clean_ops) as session:
        run = store.latest_run(session, rule.TREND20)
        assert run is not None
        waiting = {
            "signal_date": "2025-11-28",
            "trade_date": "2025-12-01",
            "prices_of": "2025-11-28",
        }
        run.record = {**run.record, "waiting": waiting}
        session.commit()

    card = overview(clean_ops, TRADE)["trend_calm"]

    assert card["waiting"] == waiting


def test_with_only_a_waiting_record_the_trend_and_calm_card_says_what_it_waits_for(
    clean_ops: Engine,
) -> None:
    with Session(clean_ops) as session:
        session.add(
            TrendCalmRun(
                fingerprint="0" * 64,
                last_session=date(2025, 11, 27),
                taken_at=NOW,
                record={
                    "waiting": {
                        "signal_date": "2025-11-28",
                        "trade_date": "2025-12-01",
                        "prices_of": "2025-11-28",
                    }
                },
                restated=False,
            )
        )
        session.commit()

    card = overview(clean_ops)["trend_calm"]

    assert card["reason"] == (
        "The first review, trading on 2025-12-01, waits for the closes of 2025-11-28."
    )


# The tax-free allowance, worked from Portfolio's book on 20 Nov 2026, in FY 2026-27.


def allowance(session: Session) -> read.AllowanceCard:
    book = portfolio(session, NOW)
    return read.allowance_card(session, book, read.shared(session, book))


def soon(session: Session) -> "read.Soon":
    book = portfolio(session, NOW)
    return read.turning_soon(book, read.shared(session, book))


@pytest.fixture
def ruled(session: Session) -> Session:
    sync_tax_rules(session, now=NOW)
    return session


def test_with_nothing_realised_the_whole_allowance_is_left(ruled: Session) -> None:
    found = allowance(ruled)

    assert found.figures is not None
    assert (found.financial_year, found.figures.used, found.figures.left) == (
        2026,
        D(0),
        D("125000.00"),
    )


def test_a_long_term_gain_uses_part_and_a_short_term_loss_is_set_off(ruled: Session) -> None:
    account = demat(ruled)
    reliance = instrument(ruled, RELIANCE, "RELIANCE")
    tcs = instrument(ruled, TCS, "TCS")
    close(ruled, reliance, date(2026, 11, 19), "1500")
    close(ruled, tcs, date(2026, 11, 19), "800")
    trade(ruled, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000"))
    trade(ruled, account, RELIANCE, entry(SELL, date(2026, 6, 1), "10", "1500"))

    part = allowance(ruled).figures
    assert part is not None
    assert (part.used, part.left) == (D("5000.00"), D("120000.00"))

    trade(ruled, account, TCS, entry(BUY, date(2026, 5, 1), "10", "1000"))
    trade(ruled, account, TCS, entry(SELL, date(2026, 7, 1), "10", "800"))

    set_off = allowance(ruled).figures
    assert set_off is not None
    assert (set_off.used, set_off.left) == (D("3000.00"), D("122000.00"))


def test_gains_beyond_the_allowance_use_all_of_it(ruled: Session) -> None:
    account = demat(ruled)
    reliance = instrument(ruled, RELIANCE, "RELIANCE")
    close(ruled, reliance, date(2026, 11, 19), "3000")
    trade(ruled, account, RELIANCE, entry(BUY, date(2025, 1, 10), "100", "1000"))
    trade(ruled, account, RELIANCE, entry(SELL, date(2026, 6, 1), "100", "3000"))

    found = allowance(ruled).figures

    assert found is not None
    assert (found.used, found.left, found.above) == (D("125000.00"), D(0), D("75000.00"))


def test_lots_turning_long_term_inside_sixty_days_are_listed_and_later_ones_are_not(
    ruled: Session,
) -> None:
    account = demat(ruled)
    reliance = instrument(ruled, RELIANCE, "RELIANCE")
    tcs = instrument(ruled, TCS, "TCS")
    close(ruled, reliance, date(2026, 11, 19), "1250")
    close(ruled, tcs, date(2026, 11, 19), "900")
    trade(ruled, account, RELIANCE, entry(BUY, date(2025, 12, 1), "10", "1000"))
    trade(ruled, account, RELIANCE, entry(BUY, date(2026, 3, 1), "10", "1000"))
    trade(ruled, account, TCS, entry(BUY, date(2025, 12, 5), "10", "1000"))

    found = soon(ruled).lots

    # RELIANCE's March lot is long-term only in 2027, and TCS is at a loss.
    assert [(lot.name, lot.quantity, lot.gain) for lot in found] == [
        ("RELIANCE", D(10), D("2500.00"))
    ]
    assert date(2026, 12, 1) < found[0].long_term_on <= date(2026, 12, 3)


def test_a_sale_groww_shows_but_the_trades_lack_is_counted_as_missing(ruled: Session) -> None:
    account = demat(ruled)
    reliance = instrument(ruled, RELIANCE, "RELIANCE")
    close(ruled, reliance, date(2026, 11, 19), "1250")
    trade(ruled, account, RELIANCE, entry(BUY, date(2026, 1, 10), "10", "1000"))
    groww(ruled, date(2026, 11, 19), [(reliance.id, "4", "1000")])

    found = allowance(ruled)

    assert found.missing_sales == 1


def test_the_realised_reports_profile_note_is_kept(ruled: Session) -> None:
    profile, _ = tax_profile(ruled)
    set_tax_profile(ruled, replace(profile, financial_year=2025), now=NOW)

    found = allowance(ruled)

    assert found.profile_note is not None
    assert "FY 2025-26, not FY 2026-27" in found.profile_note


def test_a_holding_with_a_split_waiting_and_a_locked_elss_lot_are_not_listed(
    ruled: Session, tmp_path: Path
) -> None:
    account, units = demat(ruled), folio(ruled)
    reliance = instrument(ruled, RELIANCE, "RELIANCE")
    close(ruled, reliance, date(2026, 11, 19), "1250")
    trade(ruled, account, RELIANCE, entry(BUY, date(2025, 12, 1), "10", "1000"))
    listed_action(ruled, tmp_path, reliance, ListedAction.SPLIT, date(2026, 11, 10), (1, 2))
    elss = scheme(ruled, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
    flexi = scheme(
        ruled, 120504, "Flexi Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, None, "Flexi Cap"
    )
    fund(ruled, units, ELSS_CODE, entry(BUY, date(2025, 12, 2), "100", "40"))
    fund(ruled, units, 120504, entry(BUY, date(2025, 12, 3), "12.345", "40"))
    nav(ruled, elss, date(2026, 11, 19), "50")
    nav(ruled, flexi, date(2026, 11, 19), "50")

    found = soon(ruled).lots

    # Only the flexi fund's lot: RELIANCE waits on a split and the ELSS lot is locked to 2028.
    assert [(lot.name, lot.quantity, lot.units) for lot in found] == [
        ("Flexi Fund", D("12.345"), True)
    ]


def test_lots_that_cannot_be_read_say_so_and_the_allowance_still_shows(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(read, "term_of", broken)
    with Session(clean_ops) as session:
        sync_tax_rules(session, now=NOW)
        reliance = instrument(session, RELIANCE, "RELIANCE")
        close(session, reliance, date(2026, 11, 19), "1250")
        trade(session, demat(session), RELIANCE, entry(BUY, date(2025, 12, 1), "10", "1000"))
        session.commit()

    card = overview(clean_ops)["allowance"]

    assert card["soon"] is None
    assert card["soon_reason"] == (
        "The lots could not be read, so lots turning long-term are not shown."
    )
    assert card["used"] == "0.00"


def test_lots_of_a_holding_groww_counts_differently_are_not_listed(ruled: Session) -> None:
    account = demat(ruled)
    reliance = instrument(ruled, RELIANCE, "RELIANCE")
    close(ruled, reliance, date(2026, 11, 19), "1250")
    trade(ruled, account, RELIANCE, entry(BUY, date(2025, 12, 1), "10", "1000"))
    groww(ruled, date(2026, 11, 19), [(reliance.id, "4", "1000")])

    assert soon(ruled).lots == ()


def test_a_sale_this_year_with_no_tax_rule_gives_the_allowance_its_reason(
    ruled: Session,
) -> None:
    units = folio(ruled)
    scheme(ruled, ELSS_CODE, "Unsettled Fund", SchemeTaxClass.NEEDS_REVIEW, None, "Other")
    fund(ruled, units, ELSS_CODE, entry(BUY, date(2025, 1, 10), "100", "40"))
    fund(ruled, units, ELSS_CODE, entry(SELL, date(2026, 6, 1), "100", "50"))

    found = allowance(ruled)

    assert found.figures is None
    assert found.reason is not None
    assert found.reason.startswith("What this year's sales used is not known:")
