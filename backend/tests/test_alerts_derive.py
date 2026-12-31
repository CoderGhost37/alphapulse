"""Which alerts a stored Today day and the live quotes raise."""

from datetime import date, datetime, time
from decimal import Decimal

import pytest
import test_daily_rule as daily

from alphapulse.alerts import derive, words
from alphapulse.alerts.derive import Holding, Stored
from alphapulse.alerts.detail import ALERT, key
from alphapulse.clock import IST
from alphapulse.daily import rule
from alphapulse.daily.rule import Buy, BuyLater, Facts, Hold, LimitOrder, MarketOrder, Sell, Stock
from alphapulse.live import CircuitSide, Quote
from alphapulse.market_calendar import Calendar, MarketSession
from alphapulse.picks.charges import Side, charges

D = Decimal
TODAY = date(2026, 12, 31)
SESSION = date(2026, 12, 30)


def market() -> MarketSession:
    found = Calendar.of().session(TODAY)
    assert found is not None
    return found


MARKET = market()


def stock(n: int) -> Stock:
    return Stock(f"INE{n:09d}", n, f"S{n}", f"Stock {n}", "Banks")


def facts(rank: int | None, close: str = "100", trend: int = 1) -> Facts:
    ema200 = D(close) * (D("1.1") if trend < 0 else D("0.9"))
    ema50 = ema200 * (D("0.95") if trend < 0 else D("1.05"))
    return Facts(rank, D(close), ema50, ema200, None, None, None, trend)


def day(*calls: rule.Call, slot: str = "50000", trade_date: date = TODAY) -> rule.Day:
    return rule.Day(trade_date, SESSION, D(600_000), D(0), D(slot), calls, None, 12, 2)


def stored(*calls: rule.Call, traded: dict[str, int] | None = None, pool: int = 200) -> Stored:
    return Stored(day(*calls), pool, traded or {})


def test_a_sale_for_a_down_trend_is_a_stop_and_one_for_rank_is_not() -> None:
    down = Sell(stock(1), D(10), facts(30, trend=-1), MarketOrder(10, D(1000)), None)
    ranked_out = Sell(stock(2), D(10), facts(70), MarketOrder(10, D(1000)), None)
    waits = Sell(stock(3), D(5), facts(20, trend=-1), rule.SaleLater.LONG_TERM, None)

    found = derive.stops(stored(down, ranked_out, waits))

    assert [(a.symbol, a.shares) for a in found] == [("S1", 10), ("S3", 0)]
    assert found[0].close == D(100) and found[0].ema200 > found[0].ema50 > found[0].close


def hold(n: int, rank: int) -> Hold:
    return Hold(stock(n), D(10), facts(rank))


def test_a_kept_holding_between_the_watch_and_sell_ranks_is_near_the_exit() -> None:
    found = derive.drop_outs(stored(hold(1, 50), hold(2, 51), hold(3, 60)))
    assert [(a.symbol, a.rank, a.near_rank) for a in found] == [("S2", 51, True), ("S3", 60, True)]


def test_a_holding_near_the_bottom_of_the_pool_is_at_risk_topped_up_or_not() -> None:
    topped_up = buy(2, 10, LimitOrder(5, D("1010.00"), D(5_050)), held="3")
    not_held = buy(3, 10, LimitOrder(5, D("1010.00"), D(5_050)))
    places = {stock(1).isin: 180, stock(2).isin: 181, stock(3).isin: 199}

    (found,) = derive.drop_outs(stored(hold(1, 10), topped_up, not_held, traded=places))

    assert (found.symbol, found.near_pool_edge, found.near_rank) == ("S2", True, False)
    assert (found.traded_place, found.pool) == (181, 200)


def buy(n: int, rank: int, order: LimitOrder | BuyLater, held: str = "0") -> Buy:
    return Buy(stock(n), D(held), facts(rank, "1000"), D("1010.00"), order, D(50_000))


@pytest.mark.parametrize(("kept", "waits"), [(11, False), (12, True)])
def test_a_strong_buy_waits_for_a_slot_and_never_for_cash(kept: int, waits: bool) -> None:
    """No process can read his cash, so the rule places the top buy whatever it is: with a free
    slot it is an order and no alert, even when no sale freed any money.
    """
    today = daily.today([*daily.holds(kept, value=60_000), daily.candidate(1, rank=1)])
    assert today.freed_cash == 0
    found = derive.blocked_buys(Stored(today, 200, {}))
    assert [f.why for f in found] == (["book_full"] if waits else [])


def test_a_top_buy_that_waits_for_a_slot_says_the_fresh_money_it_needs() -> None:
    today = stored(
        buy(1, 2, BuyLater.BOOK_FULL),
        buy(2, 9, BuyLater.BOOK_FULL),
        buy(3, 1, BuyLater.MARKET_DOWN),
        buy(4, 3, LimitOrder(49, D("1010.00"), D(49_490))),
    )

    (found,) = derive.blocked_buys(today)

    amount = 49 * D("1010.00")
    assert (found.symbol, found.rank, found.shares, found.why) == ("S1", 2, 49, "book_full")
    assert found.money_needed == (amount + charges(Side.BUY, amount).total).quantize(D("0.01"))
    assert found.money_needed <= D(50_000)


def quote(
    price: str,
    previous: str | None = "100",
    on: date = TODAY,
    circuit: CircuitSide | None = None,
    clock: time = time(11, 5),
) -> Quote:
    return Quote(
        price=D(price),
        previous_close=None if previous is None else D(previous),
        traded_at=datetime.combine(on, clock, IST),
        quantity=1,
        circuit=circuit,
    )


@pytest.mark.parametrize(
    ("price", "change"), [("92", D("-8.00")), ("108.5", D("8.50")), ("120", D("20.00"))]
)
def test_a_move_of_eight_percent_either_way_from_the_previous_close_is_big(
    price: str, change: Decimal
) -> None:
    held = [Holding("INE1", "S1", "One")]
    (found,) = derive.big_moves(held, {"INE1": quote(price)}, MARKET)
    assert (found.change_pct, found.previous_close, found.circuit) == (change, D(100), None)


def test_a_small_old_unbased_or_split_move_is_not_big() -> None:
    held = [Holding(f"INE{n}", f"S{n}", "x") for n in range(1, 6)]
    quotes = {
        "INE1": quote("107.995"),
        "INE2": quote("50", on=SESSION),
        "INE3": quote("50", previous=None),
        "INE4": quote("50"),
    }
    assert derive.big_moves(held, quotes, MARKET, frozenset({"INE4"})) == []


def test_a_holding_at_a_circuit_limit_is_told_whatever_its_move_and_apart_from_it() -> None:
    held = [Holding("INE1", "S1", "One")]
    (moved,) = derive.big_moves(held, {"INE1": quote("91")}, MARKET)
    (stuck,) = derive.big_moves(held, {"INE1": quote("95", circuit="lower")}, MARKET)
    assert (stuck.circuit, stuck.change_pct) == ("lower", D("-5.00"))
    assert (key(moved), key(stuck)) == (
        "alert:big_move:2026-12-31:INE1",
        "alert:big_move:2026-12-31:INE1:lower",
    )


@pytest.mark.parametrize("clock", [time(9, 8), time(15, 30), time(15, 45)])
def test_a_trade_outside_the_session_is_no_big_move(clock: time) -> None:
    held = [Holding("INE1", "S1", "One")]
    assert derive.big_moves(held, {"INE1": quote("90", clock=clock)}, MARKET) == []


def test_a_stock_locked_at_its_circuit_since_the_pre_open_is_told() -> None:
    held = [Holding("INE1", "S1", "One")]
    locked = quote("120", circuit="upper", clock=time(9, 8))
    (found,) = derive.big_moves(held, {"INE1": locked}, MARKET)
    assert (found.circuit, found.change_pct) == ("upper", D("20.00"))


@pytest.mark.parametrize("previous", [None, "0"])
def test_a_circuit_without_a_previous_close_is_told_without_its_change(
    previous: str | None,
) -> None:
    held = [Holding("INE1", "S1", "One")]
    (found,) = derive.big_moves(held, {"INE1": quote("95", previous, circuit="upper")}, MARKET)
    assert (found.previous_close, found.change_pct, found.circuit) == (None, None, "upper")
    assert words.headline(found) == "S1 hit its upper circuit"
    assert words.figures(found) == "31 Dec 2026. \u20b995.00. Its previous close is not known."
    assert ALERT.validate_json(ALERT.dump_json(found)) == found
