"""`GET /api/positions`: each Groww holding against what he paid, with live quotes as a note.

The market is `test_daily_store`'s: 40 stocks with sessions to Friday 30 May 2025, and Today's
calls built on Monday 2 Jun 2025 from Friday's closes. He holds stock 3, bought in two lots.
"""

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from ledger_seed import BUY, NOW, demat, entry, trade
from redis import Redis
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_daily_store import MONDAY, at, close_of, ids, run, sync
from trendcalm_seed import SIGNAL, isin, weekdays

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.live import Backoff, FeedStatus, Live, LiveWriter, Phase, Quote, Symbol
from alphapulse.models import Instrument
from alphapulse.settings import Settings
from alphapulse.tax.rules import sync_tax_rules
from alphapulse.upstox.feed_wire import SegmentStatus

__all__ = ["ids"]

HELD = 3
THURSDAY = date(2025, 5, 29)
FIRST_BUY, SECOND_BUY = date(2024, 1, 15), date(2024, 11, 1)
INDEX_START = date(2023, 10, 2)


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
        FeedStatus(
            phase=phase,
            since=when,
            written_at=when,
            indices=1,
            held=1,
            watched=0,
            left_out=0,
            nse=SegmentStatus.NORMAL_OPEN,
            last_frame_at=when,
            quotes_last_minute=10,
            reconnects=0,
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
    assert body["totals"]["value"] == "0.00"


def test_a_reconciled_holding_shows_its_entry_gain_index_stop_call_and_tax(
    clean_ops: Engine, held: int, ids: dict[int, int], redis: Redis
) -> None:
    built(clean_ops)
    body = get(at(MONDAY, 10))
    assert body["market"]["open"] is True
    assert body["today_waiting"] is None and body["calls_from"] == "2025-06-02"
    (position,) = body["positions"]
    close = close_of(ids, held, SIGNAL)
    previous = close_of(ids, held, THURSDAY)

    assert position["reconciliation"] == "reconciled"
    assert position["entry"] == {
        "quantity": "10",
        "average_price": "112.0000",
        "invested": "1120.00",
        "buys": [
            {"on": "2024-01-15", "quantity": "4", "unit_cost": "100.00"},
            {"on": "2024-11-01", "quantity": "6", "unit_cost": "120.00"},
        ],
    }
    assert position["price"]["basis"] == "close"
    assert position["price"]["day"] == "2025-05-30"
    assert Decimal(position["price"]["price"]) == close
    value = 10 * close
    assert position["value"] == paisa(value)
    assert position["gain"] == paisa(value - 1120)
    assert Decimal(position["gain_pct"]) == pct(value - 1120, Decimal(1120))
    assert position["day_change"] == paisa(10 * (close - previous))

    # Six shares bought on 1 Nov 2024 turn long-term on 2 Nov 2025, 153 days on.
    assert position["turning"] == [{"on": "2025-11-02", "days": 153, "quantity": "6"}]
    assert position["long_term"] == "4"

    nifty50, nifty500 = position["versus"]
    for found, of in ((nifty50, nifty50_close), (nifty500, nifty500_close)):
        twin = (
            Decimal(400) * of(SIGNAL) / of(FIRST_BUY) + Decimal(720) * of(SIGNAL) / of(SECOND_BUY)
        ).quantize(Decimal("0.01"), ROUND_HALF_EVEN)
        assert found["as_of"] == "2025-05-30"
        assert Decimal(found["index_pct"]) == pct(twin - 1120, Decimal(1120))
        assert Decimal(found["holding_pct"]) == pct(value - 1120, Decimal(1120))
        assert Decimal(found["excess_pct"]) == Decimal(found["holding_pct"]) - Decimal(
            found["index_pct"]
        )
        assert found["excess"] == paisa(value - twin)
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
    assert position["stop"]["distance"] == paisa(close - line)
    # The line is shown to the paisa; the whole holding's fall uses it unrounded.
    assert abs(Decimal(position["stop"]["to_line"]) - 10 * (close - line)) <= Decimal("0.05")
    assert position["stop"]["met"] is (call["facts"]["trend"] == -1)

    tax = position["tax"]
    assert tax["refused"] is None and tax["tax"] is not None
    gains = Decimal(tax["short_gain"]) + Decimal(tax["long_gain"])
    assert gains == Decimal(position["gain"])
    totals = body["totals"]
    assert (totals["value"], totals["gain"], totals["invested"]) == (
        position["value"],
        position["gain"],
        "1120.00",
    )
    assert totals["tax"]["tax"] == tax["tax"] and totals["tax_unestimated"] == 0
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
    assert (totals["without_entry"], totals["gain"], totals["invested"]) == (1, "0.00", "0.00")


def test_a_live_quote_prices_the_holding_and_changes_no_call(
    clean_ops: Engine, held: int, ids: dict[int, int], writer: LiveWriter
) -> None:
    built(clean_ops)
    before = get(at(MONDAY, 10))["positions"][0]
    traded = at(MONDAY, 10, 1)
    price, previous = Decimal("150.25"), Decimal("149.00")
    quote = Quote(price=price, previous_close=previous, traded_at=traded, quantity=5)
    writer.write_quotes({Symbol("isin", isin(HELD)): quote}, snapshot=True)
    status(writer, Live(), traded)

    after = get(at(MONDAY, 10, 2))["positions"][0]
    assert after["price"]["basis"] == "live"
    assert Decimal(after["price"]["price"]) == price
    assert after["price"]["traded_at"] == traded.isoformat()
    assert after["value"] == "1502.50" and after["gain"] == "382.50"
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
    assert body["market"]["open"] is False and body["market"]["session"] is None
    assert body["market"]["next_session"]["opens_at"] == "2025-06-09T09:15:00+05:30"
    (position,) = body["positions"]
    assert position["price"]["basis"] == "close"
    assert Decimal(position["price"]["price"]) == close_of(ids, held, SIGNAL)
    # Monday's calls are the newest stored; the weekend builds none.
    assert body["today_waiting"] == "not_trading_day"
    assert body["calls_from"] == "2025-06-02"
