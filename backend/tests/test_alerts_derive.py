"""Which alerts a stored Today day and the live quotes raise."""

from datetime import date, datetime, time
from decimal import Decimal

import pytest

from alphapulse.alerts import derive
from alphapulse.alerts.derive import Holding, Stored
from alphapulse.clock import IST
from alphapulse.daily import rule
from alphapulse.daily.rule import Buy, BuyLater, Facts, Hold, LimitOrder, MarketOrder, Sell, Stock
from alphapulse.live import Quote
from alphapulse.picks.charges import Side, charges

D = Decimal
TODAY = date(2026, 12, 31)
SESSION = date(2026, 12, 30)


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


def test_a_holding_crossing_the_watch_rank_raises_one_alert_and_not_the_next_day() -> None:
    before = stored(hold(1, 48), hold(2, 55), hold(3, 30))
    today = stored(hold(1, 51), hold(2, 57), hold(3, 50))

    found = derive.drop_outs(today, before)

    assert [(a.symbol, a.rank, a.near_rank) for a in found] == [("S1", 51, True)]
    assert derive.drop_outs(stored(hold(1, 53)), today) == []


def test_with_no_day_before_every_holding_near_the_exit_is_new() -> None:
    assert [a.symbol for a in derive.drop_outs(stored(hold(1, 60), hold(2, 50)), None)] == ["S1"]


def test_a_holding_near_the_bottom_of_the_pool_is_at_risk_of_leaving_it() -> None:
    near = stock(1).isin
    today = stored(hold(1, 10), hold(2, 10), traded={near: 185, stock(2).isin: 100})

    (found,) = derive.drop_outs(today, stored(hold(1, 10), traded={near: 150}))

    assert (found.near_pool_edge, found.near_rank, found.traded_place, found.pool) == (
        True,
        False,
        185,
        200,
    )


def buy(n: int, rank: int, order: LimitOrder | BuyLater, held: str = "0") -> Buy:
    return Buy(stock(n), D(held), facts(rank, "1000"), D("1010.00"), order, D(50_000))


def test_a_top_buy_that_waits_for_a_slot_says_the_fresh_money_it_needs() -> None:
    today = stored(
        buy(1, 2, BuyLater.BOOK_FULL),
        buy(2, 9, BuyLater.BOOK_FULL),
        buy(3, 1, BuyLater.MARKET_DOWN),
        buy(4, 3, LimitOrder(49, D("1010.00"), D(49_490))),
    )

    (found,) = derive.blocked_buys(today, None)

    amount = 49 * D("1010.00")
    assert (found.symbol, found.rank, found.shares, found.why) == ("S1", 2, 49, "book_full")
    assert found.money_needed == (amount + charges(Side.BUY, amount).total).quantize(D("0.01"))
    assert found.money_needed <= D(50_000)


def test_a_buy_that_already_waited_the_day_before_raises_nothing_again() -> None:
    waiting = buy(1, 2, BuyLater.BOOK_FULL)
    assert derive.blocked_buys(stored(waiting), stored(waiting)) == []


def quote(price: str, previous: str | None = "100", on: date = TODAY) -> Quote:
    return Quote(
        price=D(price),
        previous_close=None if previous is None else D(previous),
        traded_at=datetime.combine(on, time(11, 5), IST),
        quantity=1,
    )


@pytest.mark.parametrize(
    ("price", "change"), [("92", D("-8.00")), ("108.5", D("8.50")), ("120", D("20.00"))]
)
def test_a_move_of_eight_percent_either_way_from_the_previous_close_is_big(
    price: str, change: Decimal
) -> None:
    held = [Holding("INE1", "S1", "One")]
    (found,) = derive.big_moves(held, {"INE1": quote(price)}, TODAY)
    assert (found.change_pct, found.previous_close, found.circuit) == (change, D(100), None)


def test_a_small_old_unbased_or_split_move_is_not_big() -> None:
    held = [Holding(f"INE{n}", f"S{n}", "x") for n in range(1, 6)]
    quotes = {
        "INE1": quote("107.99"),
        "INE2": quote("50", on=SESSION),
        "INE3": quote("50", previous=None),
        "INE4": quote("50"),
    }
    assert derive.big_moves(held, quotes, TODAY, frozenset({"INE4"})) == []
