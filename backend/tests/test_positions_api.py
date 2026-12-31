"""`GET /api/positions`: each Groww holding against what he paid, with live quotes as a note.

The market is `test_daily_store`'s: 40 stocks with sessions to Friday 30 May 2025, and Today's
calls built on Monday 2 Jun 2025 from Friday's closes. He holds stock 3, bought in two lots.
"""

from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from ledger_seed import (
    BUY,
    GOLDBEES,
    NOW,
    SELL,
    close,
    demat,
    entry,
    instrument,
    listed_action,
    trade,
)
from redis import Redis
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session
from test_daily_store import MONDAY, at, close_of, ids, run, sync
from trendcalm_seed import SIGNAL, isin, weekdays

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.daily.store import NIFTY500
from alphapulse.holdings.broker import groww_account
from alphapulse.holdings.day_change import closes_before
from alphapulse.ledger.accounts import create_account
from alphapulse.ledger.actions import add_action
from alphapulse.ledger.rebuild import rebuild_with_dependents
from alphapulse.live import Backoff, FeedStatus, Live, LiveWriter, Phase, Quote, Symbol
from alphapulse.lots.engine import FromTransaction, Lot, TransactionId
from alphapulse.lots.store import InstrumentHolding
from alphapulse.market_calendar import Calendar
from alphapulse.models import CorporateAction, IndexBar, Instrument, PriceBar, ProviderStatus
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    CorporateActionType,
    ListedAction,
    Provider,
    Source,
)
from alphapulse.overview.twin import Close
from alphapulse.positions import read
from alphapulse.positions.read import INDICES, NoVersus, Versus, versus
from alphapulse.settings import Settings
from alphapulse.tax.plan import PlannedSale, SellAllTax, plan_tax, sell_all_tax
from alphapulse.tax.rules import sync_tax_rules
from alphapulse.upstox.feed_wire import SegmentStatus

__all__ = ["ids"]

HELD = 3
THURSDAY = date(2025, 5, 29)
FIRST_BUY, SECOND_BUY = date(2024, 1, 15), date(2024, 11, 1)
INDEX_START = date(2023, 10, 2)
CODES = [code for code, _ in INDICES]


def nifty50_close(day: date) -> Decimal:
    # `trendcalm_seed.sessions`.
    return Decimal(20_000 + weekdays(INDEX_START, day).index(day))


def nifty500_close(day: date) -> Decimal:
    # `test_daily_store.nifty500` with its step of 1.
    return Decimal(30_000 + weekdays(INDEX_START, day).index(day))


@pytest.fixture
def held(clean_ops: Engine, ids: dict[int, int]) -> int:
    """Stock 3 in the Groww demat: 4 shares at ₹100 on 15 Jan 2024 and 6 at ₹120 on 1 Nov 2024."""
    with Session(clean_ops) as session:
        sync_tax_rules(session, now=NOW)
        account = demat(session)
        trade(session, account, isin(HELD), entry(BUY, FIRST_BUY, "4", "100"))
        trade(session, account, isin(HELD), entry(BUY, SECOND_BUY, "6", "120"))
        session.commit()
    return ids[HELD]


@pytest.fixture
def writer(redis: Redis) -> Iterator[LiveWriter]:
    yield LiveWriter(redis)


def status(writer: LiveWriter, phase: Phase, when: datetime) -> None:
    writer.write_status(
        # Validated from a dict, so it holds with and without the `today` count of PR #159.
        FeedStatus.model_validate(
            {
                "phase": phase,
                "since": when,
                "written_at": when,
                "indices": 1,
                "held": 1,
                "watched": 0,
                "today": 0,
                "left_out": 0,
                "nse": SegmentStatus.NORMAL_OPEN,
                "last_frame_at": when,
                "quotes_last_minute": 10,
                "reconnects": 0,
            }
        )
    )


def get(when: datetime) -> Any:
    clock = FakeClock(when, step=timedelta(0))
    with api_client(create_app(Settings(), clock=clock)) as client:
        response = client.get("/api/positions")
        assert response.status_code == 200, response.text
        return response.json()


def pct(part: Decimal, whole: Decimal) -> Decimal:
    with localcontext() as context:
        context.prec = 60
        return (part * 100 / whole).quantize(Decimal("0.01"), ROUND_HALF_EVEN)


def paisa(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), ROUND_HALF_EVEN))


def planned(engine: Engine, sales: dict[int, tuple[str, Decimal]]) -> Decimal | None:
    """The tax of `sales` together on Monday, as Fund picks' plan works it."""
    with Session(engine) as session:
        account = groww_account(session)
        assert account is not None
        found = [PlannedSale(i, Decimal(q), price) for i, (q, price) in sales.items()]
        tax = plan_tax(session, account, found, MONDAY).tax
        return None if tax is None else tax.quantize(Decimal("0.01"))


def bought(engine: Engine, k: int, on: date, quantity: str, price: str) -> None:
    with Session(engine) as session:
        account = groww_account(session)
        assert account is not None
        trade(session, account, isin(k), entry(BUY, on, quantity, price))
        session.commit()


def quoted(
    writer: LiveWriter, k: int, price: str | Decimal, previous: str | Decimal | None, when: datetime
) -> None:
    quote = Quote(
        price=Decimal(price),
        previous_close=None if previous is None else Decimal(previous),
        traded_at=when,
        quantity=1,
    )
    writer.write_quotes({Symbol("isin", isin(k)): quote}, snapshot=False)
    status(writer, Live(), when)


def row(body: Any, k: int) -> Any:
    return next(p for p in body["positions"] if p["isin"] == isin(k))


def built(engine: Engine, groww_count: str = "10") -> None:
    with Session(engine) as session:
        iid = session.scalars(select(Instrument.id).where(Instrument.isin == isin(HELD))).one()
    sync(engine, at(MONDAY, 8, 52), {iid: groww_count})
    run(engine, at(MONDAY, 9))


def test_positions_need_the_portfolio_unlock(clean_ops: Engine) -> None:
    lock_portfolio(clean_ops)
    clock = FakeClock(at(MONDAY, 10), step=timedelta(0))
    with api_client(create_app(Settings(), clock=clock)) as client:
        assert client.get("/api/positions").status_code == 423


def test_without_a_groww_sync_nothing_is_tracked(clean_ops: Engine, redis: Redis) -> None:
    body = get(at(MONDAY, 10))
    assert body["positions"] == []
    assert body["groww_synced_at"] is None
    assert body["totals"]["value"] is None and body["totals"]["tax"]["tax"] is None


def test_a_reconciled_holding_shows_its_entry_gain_index_stop_call_and_tax(
    clean_ops: Engine, held: int, ids: dict[int, int], redis: Redis
) -> None:
    built(clean_ops)
    body = get(at(MONDAY, 10))
    assert body["market"]["open"] is True
    assert body["today_waiting"] is None and body["calls_from"] == "2025-06-02"
    (position,) = body["positions"]
    last = close_of(ids, held, SIGNAL)
    previous = close_of(ids, held, THURSDAY)

    assert position["reconciliation"] == "reconciled"
    assert position["entry"] == {
        "quantity": "10",
        "average_price": "112.0000",
        "buys": [
            {"on": "2024-01-15", "quantity": "4"},
            {"on": "2024-11-01", "quantity": "6"},
        ],
    }
    assert position["price"]["basis"] == "close"
    assert position["price"]["day"] == "2025-05-30"
    assert Decimal(position["price"]["price"]) == last
    value = 10 * last
    assert position["value"] == paisa(value)
    assert position["gain"] == paisa(value - 1120)
    assert Decimal(position["gain_pct"]) == pct(value - 1120, Decimal(1120))
    # The session has opened with no trade yet, so Friday's move is not the day's.
    assert position["day_change"] is None and body["totals"]["day_change"] is None
    early = get(at(MONDAY, 9, 5))
    assert early["positions"][0]["day_change"] == paisa(10 * (last - previous))
    assert early["totals"]["day_change"] == early["positions"][0]["day_change"]
    assert early["totals"]["day_change_of"] == "2025-05-30"

    # Six shares bought on 1 Nov 2024 turn long-term on 2 Nov 2025, 153 days on.
    assert position["turning"] == [{"on": "2025-11-02", "days": 153, "quantity": "6"}]

    nifty50, nifty500 = position["versus"]
    for found, of in ((nifty50, nifty50_close), (nifty500, nifty500_close)):
        twin = (
            Decimal(400) * of(SIGNAL) / of(FIRST_BUY) + Decimal(720) * of(SIGNAL) / of(SECOND_BUY)
        ).quantize(Decimal("0.01"), ROUND_HALF_EVEN)
        assert found["as_of"] == "2025-05-30"
        assert Decimal(found["excess_pct"]) == pct(value - twin, Decimal(1120))
    assert (nifty50["index"], nifty500["index"]) == ("Nifty 50", "Nifty 500")

    # The call and the stop line are Today's own, read from the stored day.
    clock = FakeClock(at(MONDAY, 10), step=timedelta(0))
    with api_client(create_app(Settings(), clock=clock)) as client:
        today = client.get("/api/today").json()["day"]
    call = next(c for c in today["calls"] if c["stock"]["isin"] == isin(HELD))
    assert position["call"]["verb"] == call["verb"]
    assert position["call"]["rank"] == call["facts"]["rank"]
    assert position["stop"]["line"] == call["facts"]["exit_line"]
    line = Decimal(call["facts"]["exit_line"])
    assert position["stop"]["distance"] == paisa(last - line)
    assert position["stop"]["met"] is (call["facts"]["trend"] == -1)

    tax = position["tax"]
    assert tax["refused"] is None and tax["tax"] is not None
    assert Decimal(tax["tax"]) == planned(clean_ops, {held: ("10", last)})
    totals = body["totals"]
    assert (totals["value"], totals["gain"], totals["invested"]) == (
        position["value"],
        position["gain"],
        "1120.00",
    )
    assert totals["tax"]["tax"] == tax["tax"] and totals["tax_left_out"] == 0
    assert totals["stops_met"] == (1 if position["stop"]["met"] else 0)


def test_an_unreconciled_holding_shows_its_value_and_withholds_its_cost(
    clean_ops: Engine, held: int, ids: dict[int, int], redis: Redis
) -> None:
    built(clean_ops, groww_count="12")
    (position,) = get(at(MONDAY, 10))["positions"]
    assert position["reconciliation"] == "unreconciled"
    assert position["entry"] is None
    assert "Groww shows 12 and the lots hold 10" in position["entry_missing"]
    assert position["value"] == paisa(12 * close_of(ids, held, SIGNAL))
    assert position["gain"] is None and position["versus"] == []
    assert position["turning"] is None
    assert position["tax"]["tax"] is None and position["tax"]["refused"]
    totals = get(at(MONDAY, 10))["totals"]
    assert (totals["gain_left_out"], totals["gain"], totals["invested"]) == (1, None, None)
    assert (totals["tax_left_out"], totals["tax"]["tax"]) == (1, None)


def test_a_live_quote_prices_the_holding_and_changes_no_call(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    built(clean_ops)
    before = get(at(MONDAY, 10))["positions"][0]
    traded = at(MONDAY, 10, 1)
    previous = close_of(ids, held, SIGNAL)
    price = previous + Decimal("1.25")
    quote = Quote(price=price, previous_close=previous, traded_at=traded, quantity=5)
    writer.write_quotes({Symbol("isin", isin(HELD)): quote}, snapshot=True)
    status(writer, Live(), traded)

    after = get(at(MONDAY, 10, 2))["positions"][0]
    assert after["price"]["basis"] == "live"
    assert Decimal(after["price"]["price"]) == price
    assert after["price"]["traded_at"] == traded.isoformat()
    assert after["quote_left_out"] is None
    assert after["value"] == paisa(10 * price) and after["gain"] == paisa(10 * price - 1120)
    assert after["day_change"] == "12.50"
    assert after["call"] == before["call"]
    assert after["stop"]["met"] == before["stop"]["met"]
    assert after["stop"]["line"] == before["stop"]["line"]
    assert after["stop"]["distance"] == paisa(price - Decimal(before["stop"]["line"]))
    # The index comparison stays at the stored close.
    assert after["versus"] == before["versus"]

    status(writer, Backoff(retry_at=traded + timedelta(seconds=30), detail="lost"), traded)
    stale = get(at(MONDAY, 10, 2))["positions"][0]
    assert stale["price"]["basis"] == "last_trade"
    assert Decimal(stale["price"]["price"]) == price

    # After the close, before the day's bar is stored, the last trade stays the price.
    status(writer, Live(), at(MONDAY, 16))
    evening = get(at(MONDAY, 16))
    assert evening["market"]["open"] is False
    assert evening["positions"][0]["price"]["basis"] == "last_trade"
    assert evening["positions"][0]["day_change"] == "12.50"


def test_a_quote_no_newer_than_the_close_is_ignored_on_a_weekend(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    built(clean_ops)
    friday = datetime(2025, 5, 30, 15, 29, tzinfo=IST)
    old = Quote(price=Decimal("1"), previous_close=None, traded_at=friday, quantity=1)
    writer.write_quotes({Symbol("isin", isin(HELD)): old}, snapshot=True)
    saturday = datetime(2025, 6, 7, 11, 0, tzinfo=IST)
    status(writer, Live(), saturday)

    body = get(saturday)
    assert body["market"]["open"] is False and body["market"]["trading_day"] is False
    assert body["market"]["next_opens_at"] == "2025-06-09T09:15:00+05:30"
    (position,) = body["positions"]
    assert position["price"]["basis"] == "close"
    assert Decimal(position["price"]["price"]) == close_of(ids, held, SIGNAL)
    # Monday's calls are the newest stored; the weekend builds none.
    assert body["today_waiting"] == "not_trading_day"
    assert body["calls_from"] == "2025-06-02"


def test_a_buy_after_groww_synced_withholds_the_cost_until_the_next_sync(
    clean_ops: Engine, held: int, redis: Redis
) -> None:
    built(clean_ops)
    bought(clean_ops, HELD, date(2025, 6, 3), "5", "120")
    (position,) = get(datetime(2025, 6, 3, 8, 0, tzinfo=IST))["positions"]
    assert position["reconciliation"] == "reconciled"
    assert position["entry"] is None and position["gain"] is None
    assert "The lots hold 15 today and Groww's latest sync shows 10" in position["entry_missing"]
    assert position["tax"]["tax"] is None


def test_a_split_waiting_to_be_confirmed_withholds_every_figure_but_the_price(
    clean_ops: Engine, held: int, redis: Redis, tmp_path: Path
) -> None:
    built(clean_ops)
    with Session(clean_ops) as session:
        stock = session.get_one(Instrument, held)
        listed_action(session, tmp_path, stock, ListedAction.SPLIT, MONDAY, (1, 10))
        session.commit()
    body = get(at(MONDAY, 10))
    (position,) = body["positions"]
    assert position["price"] is not None and position["unsettled"]
    assert (position["value"], position["gain"], position["entry"]) == (None, None, None)
    assert position["stop"] is None and position["tax"]["tax"] is None
    assert body["totals"]["value"] is None and body["totals"]["value_left_out"] == 1


def test_a_buy_waits_for_a_close_of_its_own_day_before_the_index_comparison(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    bought(clean_ops, 5, MONDAY, "10", "150")
    sync(clean_ops, at(MONDAY, 16), {held: "10", ids[5]: "10"})
    last = close_of(ids, ids[5], SIGNAL)
    quoted(writer, 5, last + 2, last, at(MONDAY, 15, 29))
    body = get(at(MONDAY, 17))
    new = row(body, 5)
    assert new["gain"] == paisa(10 * (last + 2) - 1500)
    assert [v["excess_pct"] for v in new["versus"]] == [None, None]
    assert "waits for the close" in new["versus"][0]["reason"]
    # The total compares the other holding alone, and says one is left out.
    assert body["totals"]["versus"] == row(body, HELD)["versus"]
    assert body["totals"]["versus_left_out"] == 1
    # Only the new one traded on Monday, so the total is Monday's change alone.
    assert body["totals"]["day_change"] == "20.00"
    assert body["totals"]["day_change_left_out"] == 1


def test_the_index_total_leaves_out_a_holding_priced_at_an_older_close(
    clean_ops: Engine, held: int, ids: dict[int, int], redis: Redis
) -> None:
    bought(clean_ops, 5, FIRST_BUY, "10", "100")
    with Session(clean_ops) as session:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == ids[5],
                PriceBar.starts_at >= datetime(2025, 5, 28, tzinfo=IST),
            )
        )
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), {held: "10", ids[5]: "10"})
    body = get(at(MONDAY, 9, 5))
    assert row(body, 5)["versus"][0]["as_of"] == "2025-05-27"
    assert body["totals"]["versus"] == row(body, HELD)["versus"]
    assert body["totals"]["versus_left_out"] == 1
    assert body["totals"]["day_change"] == row(body, HELD)["day_change"]


def test_selling_everything_uses_the_yearly_exemption_once(
    clean_ops: Engine, held: int, ids: dict[int, int], redis: Redis
) -> None:
    sales = {}
    for k in (5, 6):
        bought(clean_ops, k, FIRST_BUY, "10000", "20")
        sales[ids[k]] = ("10000", close_of(ids, ids[k], SIGNAL))
    sync(clean_ops, at(MONDAY, 8, 52), {ids[5]: "10000", ids[6]: "10000"})
    body = get(at(MONDAY, 10))
    alone = [Decimal(row(body, k)["tax"]["tax"]) for k in (5, 6)]
    assert alone == [planned(clean_ops, {i: sale}) for i, sale in sales.items()]
    together = Decimal(body["totals"]["tax"]["tax"])
    assert together == planned(clean_ops, sales)
    assert together > sum(alone) > 0


def test_gold_and_a_holding_with_no_trades_say_what_is_not_known(
    clean_ops: Engine, held: int, ids: dict[int, int], redis: Redis
) -> None:
    with Session(clean_ops) as session:
        gold = instrument(session, GOLDBEES, "GOLDBEES", AssetClass.GOLD)
        close(session, gold, SIGNAL, "60.5")
        # The same stock in another demat is not what Groww holds.
        other = create_account(session, AccountKind.DEMAT, "Zerodha", "2", now=NOW)
        trade(session, other, isin(5), entry(BUY, FIRST_BUY, "10", "100"))
        session.commit()
        gold_id = gold.id
    bought_gold = {gold_id: "100", ids[5]: "10"}
    with Session(clean_ops) as session:
        account = groww_account(session)
        assert account is not None
        trade(session, account, GOLDBEES, entry(BUY, FIRST_BUY, "100", "50", stt_paid=False))
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), bought_gold)
    run(clean_ops, at(MONDAY, 9))
    body = get(at(MONDAY, 10))
    metal = next(p for p in body["positions"] if p["isin"] == GOLDBEES)
    assert (metal["gain"], metal["call"], metal["stop"]) == ("1050.00", None, None)
    assert "hedge" in metal["call_missing"]
    assert metal["tax"]["tax"] is not None
    unknown = row(body, 5)
    assert unknown["reconciliation"] == "no_lots" and unknown["value"] is not None
    assert unknown["entry"] is None and "No trade" in unknown["entry_missing"]


def test_with_redis_down_and_no_day_stored_it_shows_the_closes(
    clean_ops: Engine, held: int, tmp_path: Path
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), {held: "10"})
    settings = Settings(redis_url=f"unix://{tmp_path}/absent.sock")
    clock = FakeClock(at(MONDAY, 10), step=timedelta(0))
    with api_client(create_app(settings, clock=clock)) as client:
        body = client.get("/api/positions").json()
    assert body["market"]["redis_unreachable"] is True and body["calls_from"] is None
    (position,) = body["positions"]
    assert position["price"]["basis"] == "close" and position["gain"] is not None
    assert position["call"] is None and position["stop"] is None


def test_a_finished_order_says_so(clean_ops: Engine, ids: dict[int, int], redis: Redis) -> None:
    everything = {i: "10" for k, i in ids.items() if k <= 20}
    sync(clean_ops, at(MONDAY, 8, 52), everything)
    run(clean_ops, at(MONDAY, 9))
    clock = FakeClock(at(MONDAY, 9, 5), step=timedelta(0))
    with api_client(create_app(Settings(), clock=clock)) as client:
        calls = client.get("/api/today").json()["day"]["calls"]
    buy = next(c for c in calls if c["verb"] == "buy" and c["order"] is not None)
    with Session(clean_ops) as session:
        stock = session.scalars(
            select(Instrument.id).where(Instrument.isin == buy["stock"]["isin"])
        ).one()
    count = Decimal(buy["held"]) + buy["order"]["shares"]
    sync(clean_ops, at(MONDAY, 16), everything | {stock: str(count)})
    found = get(at(MONDAY, 17))["positions"]
    position = next(p for p in found if p["isin"] == buy["stock"]["isin"])
    assert (position["call"]["verb"], position["call"]["state"]) == ("buy", "done")


def test_a_confirmed_split_waits_for_a_price_and_a_count_from_after_it(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter, tmp_path: Path
) -> None:
    with Session(clean_ops) as session:
        account = groww_account(session)
        assert account is not None
        session.add(
            CorporateAction(
                instrument_id=held,
                type=CorporateActionType.SPLIT,
                ex_date=MONDAY,
                ratio_from=1,
                ratio_to=10,
                confirmed_at=at(MONDAY, 9),
                source=Source.MANUAL,
            )
        )
        session.flush()
        rebuild_with_dependents(session, InstrumentHolding(account.id, held))
        session.commit()
    tuesday, thursday = date(2025, 6, 3), date(2025, 6, 5)

    # Groww and the lots agree on 100 shares, but Friday's close is from before the split.
    sync(clean_ops, at(tuesday, 8, 50), {held: "100"})
    body = get(at(tuesday, 9))
    (position,) = body["positions"]
    assert position["reconciliation"] == "reconciled" and position["unsettled"]
    assert (position["value"], position["gain"], position["versus"]) == (None, None, [])
    assert position["tax"]["tax"] is None and body["totals"]["value"] is None

    # A price from after the split does not settle a count Groww may not have credited yet.
    sync(clean_ops, at(tuesday, 8, 50), {held: "10"})
    quoted(writer, HELD, "15", "14.9", at(tuesday, 10))
    assert get(at(tuesday, 10))["positions"][0]["value"] is None

    # Two sessions on, the count is settled and a close from after the split is stored.
    with Session(clean_ops) as session:
        close(session, session.get_one(Instrument, held), date(2025, 6, 4), "14.90")
        session.commit()
    sync(clean_ops, at(thursday, 8, 50), {held: "100"})
    quoted(writer, HELD, "15", "14.9", at(thursday, 10))
    (position,) = get(at(thursday, 10))["positions"]
    assert (position["value"], position["gain"]) == ("1500.00", "380.00")


@pytest.mark.parametrize("sent", ["moved", "missing"])
def test_a_quote_on_another_basis_than_the_stored_close_reprices_nothing(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter, sent: str
) -> None:
    built(clean_ops)
    before = get(at(MONDAY, 10))
    last = close_of(ids, held, SIGNAL)
    # A tenth of the close, as on the ex-date of a split no source has listed yet.
    previous = (last / 10).quantize(Decimal("0.01")) if sent == "moved" else None
    quoted(writer, HELD, (last / 10).quantize(Decimal("0.01")) + 1, previous, at(MONDAY, 10, 1))
    after = get(at(MONDAY, 10, 2))
    (position,), (stored,) = after["positions"], before["positions"]
    assert position["quote_left_out"]
    assert position["price"]["basis"] == "close" and position["day_change"] is None
    for figure in ("price", "value", "gain", "stop", "tax", "versus", "call"):
        assert position[figure] == stored[figure]
    assert after["totals"] == before["totals"]

    # A count that does not match the lots may be from after the split: no value then.
    sync(clean_ops, at(MONDAY, 8, 52), {held: "100"})
    body = get(at(MONDAY, 10, 2))
    (counted,) = body["positions"]
    assert counted["value"] is None and counted["unsettled"]
    assert counted["day_change"] is None and counted["stop"] is None
    assert body["totals"]["value"] is None and body["totals"]["value_left_out"] == 1


def test_a_previous_close_a_rounding_away_from_the_stored_one_still_counts(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    built(clean_ops)
    last = close_of(ids, held, SIGNAL)
    quoted(writer, HELD, last + 1, last * Decimal("1.004"), at(MONDAY, 10, 1))
    assert get(at(MONDAY, 10, 2))["positions"][0]["price"]["basis"] == "live"
    quoted(writer, HELD, last + 1, last * Decimal("1.006"), at(MONDAY, 10, 1))
    assert get(at(MONDAY, 10, 2))["positions"][0]["price"]["basis"] == "close"


def adjusted_tenfold(engine: Engine, held: int, before: date) -> None:
    """The source restates every bar before `before` for a 1:10 split."""
    with Session(engine) as session:
        session.execute(
            update(PriceBar)
            .where(
                PriceBar.instrument_id == held,
                PriceBar.starts_at < datetime.combine(before, time(), IST),
            )
            .values({c: getattr(PriceBar, c) / 10 for c in ("open", "high", "low", "close")})
        )
        session.commit()


def withheld(body: Any) -> None:
    (position,) = body["positions"]
    assert position["reconciliation"] == "reconciled" and "adjusted" in position["unsettled"]
    for figure in ("value", "gain", "gain_pct", "day_change", "entry", "turning", "stop"):
        assert position[figure] is None, figure
    assert position["versus"] == [] and position["tax"]["tax"] is None
    totals = body["totals"]
    for figure in ("value", "invested", "gain", "gain_pct", "day_change"):
        assert totals[figure] is None, figure
    assert totals["tax"]["tax"] is None
    assert all(found["excess_pct"] is None for found in totals["versus"])
    assert totals["value_left_out"] == totals["gain_left_out"] == totals["tax_left_out"] == 1


def test_an_adjusted_history_withholds_every_figure_it_would_shrink(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    built(clean_ops)
    (before,) = get(at(MONDAY, 10))["positions"]
    assert before["value"] is not None and before["stop"] is not None
    adjusted_tenfold(clean_ops, held, MONDAY)
    # Groww and the lots still agree on ten shares, from before the split.
    withheld(get(at(MONDAY, 10)))
    # A live price on the new basis does not settle the count either.
    last = close_of(ids, held, SIGNAL)
    quoted(writer, HELD, last, last, at(MONDAY, 10, 1))
    withheld(get(at(MONDAY, 10, 2)))

    # Tuesday's calls are built from adjusted closes, and the count is still the old one.
    tuesday = date(2025, 6, 3)
    with Session(clean_ops) as session:
        for iid in ids.values():
            close(session, session.get_one(Instrument, iid), MONDAY, "15")
        session.commit()
    sync(clean_ops, at(tuesday, 8, 52), {held: "10"})
    run(clean_ops, at(tuesday, 9))
    withheld(get(at(tuesday, 9, 5)))


def test_a_close_from_after_an_unlisted_split_is_not_set_against_the_old_count(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    """The ex-day's close is stored before the older ones are adjusted."""
    built(clean_ops)
    tenth = (close_of(ids, held, SIGNAL) / 10).quantize(Decimal("0.01"))
    quoted(writer, HELD, tenth, tenth, at(MONDAY, 15, 29))
    with Session(clean_ops) as session:
        close(session, session.get_one(Instrument, held), MONDAY, str(tenth))
        session.commit()
    withheld(get(at(MONDAY, 18)))
    withheld(get(at(date(2025, 6, 3), 9)))

    # An ordinary day's own quote doubts nothing.
    with Session(clean_ops) as session:
        session.execute(
            update(PriceBar)
            .where(
                PriceBar.instrument_id == held,
                PriceBar.starts_at >= datetime.combine(MONDAY, time(), IST),
            )
            .values(dict.fromkeys(("open", "high", "low", "close"), tenth * 10))
        )
        session.commit()
    last = close_of(ids, held, SIGNAL)
    quoted(writer, HELD, last, last, at(MONDAY, 15, 29))
    assert get(at(MONDAY, 18))["positions"][0]["value"] is not None


def test_an_adjusted_history_of_a_stock_today_makes_no_call_on_is_withheld(
    clean_ops: Engine, held: int, redis: Redis
) -> None:
    # Under 200 sessions of prices, so Today keeps its close and no call.
    with Session(clean_ops) as session:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == held,
                PriceBar.starts_at < datetime(2025, 3, 3, tzinfo=IST),
            )
        )
        session.commit()
    built(clean_ops)
    (before,) = get(at(MONDAY, 10))["positions"]
    assert before["call"]["verb"] == "no_call" and before["value"] is not None
    adjusted_tenfold(clean_ops, held, MONDAY)
    withheld(get(at(MONDAY, 10)))


def test_an_adjusted_history_of_a_gold_etf_is_withheld(
    clean_ops: Engine, ids: dict[int, int], redis: Redis
) -> None:
    with Session(clean_ops) as session:
        sync_tax_rules(session, now=NOW)
        account = demat(session)
        gold = instrument(session, GOLDBEES, "GOLDBEES", AssetClass.GOLD)
        close(session, gold, THURSDAY, "60")
        close(session, gold, SIGNAL, "60.50")
        trade(session, account, GOLDBEES, entry(BUY, FIRST_BUY, "100", "50", stt_paid=False))
        session.commit()
        iid = gold.id
    sync(clean_ops, at(MONDAY, 8, 52), {iid: "100"})
    run(clean_ops, at(MONDAY, 9))
    assert get(at(MONDAY, 10))["positions"][0]["value"] == "6050.00"
    adjusted_tenfold(clean_ops, iid, MONDAY)
    withheld(get(at(MONDAY, 10)))


def test_a_split_on_file_settles_an_adjusted_history(
    clean_ops: Engine, held: int, redis: Redis
) -> None:
    built(clean_ops)
    adjusted_tenfold(clean_ops, held, MONDAY)
    thursday = date(2025, 6, 5)
    with Session(clean_ops) as session:
        stock = session.get_one(Instrument, held)
        add_action(session, stock, CorporateActionType.SPLIT, MONDAY, 1, 10, now=at(MONDAY, 12))
        close(session, stock, date(2025, 6, 4), "14.90")
        session.commit()
    # Groww still shows the ten shares from before it.
    sync(clean_ops, at(thursday, 8, 50), {held: "10"})
    (late,) = get(at(thursday, 9))["positions"]
    assert late["unsettled"] and (late["value"], late["day_change"]) == (None, None)
    sync(clean_ops, at(thursday, 8, 50), {held: "100"})
    (position,) = get(at(thursday, 9))["positions"]
    assert position["unsettled"] is None
    assert (position["value"], position["gain"]) == ("1490.00", "370.00")


def test_a_quote_from_an_older_session_is_never_the_price(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    """The feed's last quote of a stock he bought later, whose closes are not stored."""
    with Session(clean_ops) as session:
        session.execute(delete(PriceBar).where(PriceBar.instrument_id == ids[5]))
        session.commit()
    bought(clean_ops, 5, SIGNAL, "10", "100")
    sync(clean_ops, at(MONDAY, 8, 52), {held: "10", ids[5]: "10"})
    quoted(writer, 5, "200", "150", datetime(2025, 5, 7, 15, 29, tzinfo=IST))
    body = get(at(MONDAY, 10))
    old = row(body, 5)
    assert "too old" in old["quote_left_out"]
    assert (old["price"], old["value"], old["gain"], old["day_change"]) == (None,) * 4
    assert old["tax"]["tax"] is None and body["totals"]["value_left_out"] == 1

    # With nothing stored to check it against, even a trade of today is left out.
    quoted(writer, 5, "200", "150", at(MONDAY, 10))
    fresh = row(get(at(MONDAY, 10)), 5)
    assert fresh["price"] is None and "No close is stored" in fresh["quote_left_out"]


def test_an_old_quote_leaves_the_stored_close_and_its_figures(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    with Session(clean_ops) as session:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == held,
                PriceBar.starts_at >= datetime(2025, 5, 28, tzinfo=IST),
            )
        )
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), {held: "10"})
    last = close_of(ids, held, date(2025, 5, 27))
    # Newer than the close and on its basis, but of Thursday, two sessions before Monday.
    quoted(writer, HELD, last + 5, last, at(THURSDAY, 15, 29))
    (position,) = get(at(MONDAY, 9, 5))["positions"]
    assert position["price"]["day"] == "2025-05-27" and position["quote_left_out"]
    # Friday's is the session before, so it is the last trade.
    quoted(writer, HELD, last + 5, last, at(SIGNAL, 15, 29))
    (position,) = get(at(MONDAY, 9, 5))["positions"]
    assert position["price"]["basis"] == "last_trade" and position["day_change"] == "50.00"


@pytest.mark.parametrize("previous", ["same", "moved", "missing"])
def test_an_old_quote_decides_nothing_of_an_unreconciled_holding(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter, previous: str
) -> None:
    built(clean_ops, groww_count="12")
    before = get(at(MONDAY, 10))
    assert before["positions"][0]["value"] and before["positions"][0]["stop"]
    # Friday's close is missing, so a quote of Wednesday is newer than Tuesday's and too old.
    with Session(clean_ops) as session:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == held,
                PriceBar.starts_at >= datetime(2025, 5, 28, tzinfo=IST),
                PriceBar.starts_at < datetime(2025, 5, 31, tzinfo=IST),
            )
        )
        session.commit()
    without = get(at(MONDAY, 10))
    assert without["positions"][0]["value"] and without["positions"][0]["stop"]
    last = close_of(ids, held, date(2025, 5, 27))
    sent = {"same": last, "moved": last / 10, "missing": None}[previous]
    quoted(writer, HELD, last + 5, sent, at(date(2025, 5, 28), 15, 29))
    after = get(at(MONDAY, 10))
    assert "too old" in after["positions"][0].pop("quote_left_out")
    without["positions"][0].pop("quote_left_out")
    assert after["positions"] == without["positions"]
    assert after["totals"] == without["totals"]


@pytest.mark.parametrize(
    ("traded", "accepted"),
    [
        (at(date(2025, 5, 31), 11), False),  # Saturday
        (at(SIGNAL, 8, 1), False),
        (at(SIGNAL, 15, 29), True),
        (at(SIGNAL, 16, 0), True),  # the post-close session
        (at(SIGNAL, 17, 0), False),
        (at(MONDAY, 8, 1), False),
        (at(MONDAY, 9, 14), False),
        (at(MONDAY, 9, 15), True),
        (at(MONDAY, 10, 1), True),
        (at(MONDAY, 10, 1) + timedelta(seconds=3), True),  # two clocks apart
        (at(MONDAY, 10, 2), False),
        (at(MONDAY, 14, 1), False),
    ],
)
def test_a_trade_counts_only_in_market_hours_and_never_from_the_future(
    clean_ops: Engine,
    held: int,
    ids: dict[int, int],
    writer: LiveWriter,
    traded: datetime,
    accepted: bool,
) -> None:
    with Session(clean_ops) as session:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == held,
                PriceBar.starts_at >= datetime.combine(SIGNAL, time(), IST),
            )
        )
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), {held: "10"})
    last = close_of(ids, held, THURSDAY)
    quoted(writer, HELD, last + 5, last, traded)
    (position,) = get(at(MONDAY, 10, 1))["positions"]
    assert (position["price"]["basis"] != "close") is accepted
    assert (position["quote_left_out"] is None) is accepted


def test_a_change_from_before_an_unreconciled_buy_is_withheld(
    clean_ops: Engine, held: int, ids: dict[int, int], redis: Redis
) -> None:
    bought(clean_ops, 5, MONDAY, "10", "50")
    sync(clean_ops, at(MONDAY, 9, 5), {held: "10", ids[5]: "9"})
    body = get(at(MONDAY, 9, 10))
    new = row(body, 5)
    assert new["reconciliation"] == "unreconciled" and new["price"]["day"] == "2025-05-30"
    assert new["value"] is not None
    assert (new["day_change"], new["day_change_pct"]) == (None, None)
    totals = body["totals"]
    assert totals["day_change"] == row(body, HELD)["day_change"]
    assert totals["day_change_left_out"] == 1


def test_a_price_from_before_the_buy_makes_no_gain_day_change_or_tax(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    bought(clean_ops, 5, MONDAY, "10", "50")
    sync(clean_ops, at(MONDAY, 9, 5), {held: "10", ids[5]: "10"})
    body = get(at(MONDAY, 9, 10))
    new = row(body, 5)
    assert new["price"]["day"] == "2025-05-30" and new["value"] is not None
    assert (new["gain"], new["gain_pct"], new["day_change"]) == (None, None, None)
    assert "newest shares came" in new["gain_missing"]
    assert new["tax"] == {"tax": None, "refused": new["gain_missing"]}
    assert body["totals"]["gain_left_out"] == 1 and body["totals"]["tax_left_out"] == 1

    last = close_of(ids, ids[5], SIGNAL)
    quoted(writer, 5, last, last, at(MONDAY, 10))
    now = row(get(at(MONDAY, 10)), 5)
    assert now["gain_missing"] is None and now["gain"] == paisa(10 * last - 500)
    assert now["tax"]["tax"] is not None


def test_a_close_over_a_week_old_estimates_no_tax(
    clean_ops: Engine, held: int, redis: Redis
) -> None:
    late = date(2025, 6, 9)
    sync(clean_ops, at(late, 8, 52), {held: "10"})
    (position,) = get(at(late, 9))["positions"]
    assert position["tax"]["tax"] is None and "more than" in position["tax"]["refused"]


def test_shares_of_a_demerged_company_wait_for_their_price_and_their_credit(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    """Stock 3 demerges on Monday and allots a share of stock 5 for each of its 10."""
    child, tuesday = ids[5], date(2025, 6, 3)
    with Session(clean_ops) as session:
        add_action(
            session,
            session.get_one(Instrument, held),
            CorporateActionType.DEMERGER,
            MONDAY,
            1,
            1,
            now=at(MONDAY, 9),
            child=session.get_one(Instrument, child),
            cost_share_percent=Decimal(30),
        )
        session.commit()

    # Groww has credited the shares, but the only price is from before they existed.
    sync(clean_ops, at(MONDAY, 16), {held: "10", child: "10"})
    body = get(at(MONDAY, 17))
    for position in body["positions"]:
        assert position["reconciliation"] == "reconciled" and position["unsettled"]
        assert (position["value"], position["gain"], position["entry"]) == (None, None, None)
        assert position["stop"] is None and position["tax"]["tax"] is None
        assert position["versus"] == [] and position["turning"] is None
    assert body["totals"]["value"] is None and body["totals"]["tax"]["tax"] is None

    # A price from the ex-date on settles the child while Groww's count equals its lots.
    last = close_of(ids, child, SIGNAL)
    quoted(writer, 5, last, last, at(MONDAY, 15))
    settled = row(get(at(MONDAY, 17)), 5)
    # 30% of the ₹1,120 paid for the parent went with the shares.
    assert settled["unsettled"] is None and settled["gain"] == paisa(10 * last - 336)

    # A count Groww has not finished crediting is not valued.
    sync(clean_ops, at(tuesday, 8, 50), {held: "10", child: "4"})
    short = row(get(at(tuesday, 9)), 5)
    assert short["value"] is None and short["unsettled"]


def test_a_live_quote_leaves_the_long_term_dates_as_they_are(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    built(clean_ops)
    before = get(at(MONDAY, 10))["positions"][0]
    assert before["turning"] == [{"on": "2025-11-02", "days": 153, "quantity": "6"}]
    last = close_of(ids, held, SIGNAL)
    for price in (last * 2, last / 2):
        quoted(writer, HELD, price.quantize(Decimal("0.01")), last, at(MONDAY, 10, 1))
        after = get(at(MONDAY, 10, 2))["positions"][0]
        assert after["price"]["basis"] == "live"
        for fixed in ("turning", "call", "entry"):
            assert after[fixed] == before[fixed]
        assert (after["stop"]["line"], after["stop"]["met"]) == (
            before["stop"]["line"],
            before["stop"]["met"],
        )


def test_a_trade_committed_during_the_read_changes_none_of_it(
    clean_ops: Engine, held: int, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    built(clean_ops)
    expected = get(at(MONDAY, 10))

    def interrupted(*args: Any) -> SellAllTax:
        # The lots are read; the tax is not yet.
        bought(clean_ops, HELD, date(2023, 11, 1), "5", "10")
        return sell_all_tax(*args)

    monkeypatch.setattr(read, "sell_all_tax", interrupted)
    assert get(at(MONDAY, 10)) == expected
    monkeypatch.undo()
    assert get(at(MONDAY, 10)) != expected


def test_a_buy_on_a_day_with_no_index_close_has_no_comparison(
    clean_ops: Engine, held: int, redis: Redis
) -> None:
    with Session(clean_ops) as session:
        session.execute(
            delete(IndexBar).where(IndexBar.index_code == NIFTY500, IndexBar.day == SECOND_BUY)
        )
        session.commit()
    built(clean_ops)
    nifty50, nifty500 = get(at(MONDAY, 10))["positions"][0]["versus"]
    assert nifty50["excess_pct"] is not None and nifty500["excess_pct"] is None
    assert "a buy's day" in nifty500["reason"]


def test_a_close_with_a_gap_before_it_has_no_day_change(
    clean_ops: Engine, held: int, redis: Redis
) -> None:
    with Session(clean_ops) as session:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == held,
                PriceBar.starts_at >= datetime.combine(THURSDAY, time(), IST),
                PriceBar.starts_at < datetime.combine(SIGNAL, time(), IST),
            )
        )
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), {held: "10"})
    body = get(at(MONDAY, 9, 5))
    assert body["positions"][0]["price"]["day"] == "2025-05-30"
    assert body["positions"][0]["day_change"] is None and body["totals"]["day_change"] is None


def test_a_sync_that_left_a_holding_unsaved_says_so(
    clean_ops: Engine, held: int, redis: Redis
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), {held: "10"})
    assert get(at(MONDAY, 10))["incomplete_sync"] is False
    with Session(clean_ops) as session:
        session.get_one(ProviderStatus, Provider.GROWW).holdings = 2
        session.commit()
    body = get(at(MONDAY, 10))
    assert body["incomplete_sync"] is True
    # No day is stored, so no stop line was read.
    assert (body["totals"]["stops_met"], body["totals"]["stops_left_out"]) == (None, 1)


def test_the_close_before_is_found_on_a_leap_day(session: Session) -> None:
    stock = instrument(session, "INE002A01018", "RELIANCE")
    close(session, stock, date(2028, 2, 28), "100")
    close(session, stock, date(2028, 2, 29), "101")
    found = closes_before(session, {stock.id: date(2028, 2, 29)})
    assert found == {stock.id: (date(2028, 2, 28), Decimal(100))}


def test_lots_that_do_not_add_up_say_why_and_not_that_the_counts_differ(
    clean_ops: Engine, held: int, redis: Redis
) -> None:
    with Session(clean_ops) as session:
        account = groww_account(session)
        assert account is not None
        # A sale from before anything was bought, which the ledger itself refuses to add.
        sale = trade(session, account, isin(HELD), entry(SELL, SECOND_BUY, "5", "90"))
        sale.trade_date = date(2024, 1, 2)
        session.commit()
    built(clean_ops)
    (position,) = get(at(MONDAY, 10))["positions"]
    assert position["entry"] is None
    assert position["entry_missing"].startswith("The holding's lots do not add up.")


def lot(acquired_on: date, available_from: date, cost: str) -> Lot:
    paid = Decimal(cost)
    return Lot(
        origin=FromTransaction(TransactionId(1)),
        acquired_on=acquired_on,
        available_from=available_from,
        original_quantity=Decimal(10),
        remaining_quantity=Decimal(10),
        cost=paid,
        fees=Decimal(0),
        remaining_cost=paid,
        remaining_fees=Decimal(0),
        locked_until=None,
    )


def test_shares_of_a_demerged_company_wait_for_a_close_from_when_they_came() -> None:
    closes = {code: [Close(FIRST_BUY, Decimal(100)), Close(SIGNAL, Decimal(100))] for code in CODES}
    child = lot(FIRST_BUY, MONDAY, "100")
    found = versus([child], Decimal(200), SIGNAL, closes, Calendar.of())
    assert all(isinstance(v, NoVersus) and "newest shares came" in v.reason for v in found)


def test_bonus_shares_need_no_index_close_of_their_own_day() -> None:
    closes = {code: [Close(FIRST_BUY, Decimal(100)), Close(SIGNAL, Decimal(110))] for code in CODES}
    lots = [lot(FIRST_BUY, FIRST_BUY, "100"), lot(SECOND_BUY, SECOND_BUY, "0")]
    found = versus(lots, Decimal(120), SIGNAL, closes, Calendar.of())
    assert [v.excess_pct for v in found if isinstance(v, Versus)] == [Decimal("10.00")] * 2
