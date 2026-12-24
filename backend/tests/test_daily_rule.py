"""The daily rule (Today v2) on small books: its ranks and verbs, when it makes no call, the
market gate, the sector cap and the book's slots, buy sizing by the slot whatever the money,
tax and long-term dates from his own lots, and the freed-cash estimate from Groww's counts."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

from alphapulse.daily import rule
from alphapulse.daily.rule import (
    Buy,
    BuyLater,
    Hold,
    Input,
    LimitOrder,
    Market,
    MarketOrder,
    NoCall,
    NoCallWhy,
    Regime,
    SaleLater,
    Sell,
    Stock,
)
from alphapulse.picks.charges import Side, charges
from alphapulse.trendcalm.rule import Close, OwnLot

TODAY = date(2026, 12, 23)
SESSION = date(2026, 12, 22)
ZERO = Decimal(0)
GREEN = Market(Decimal(24_000), Decimal(22_000), Decimal(62))
AMBER = Market(Decimal(24_000), Decimal(22_000), Decimal(41))
RED = Market(Decimal(21_000), Decimal(22_000), Decimal(30))


def stock(n: int, sector: str | None = None) -> Stock:
    return Stock(f"INE{n:09d}", n, f"S{n}", f"Stock {n}", sector)


def held(
    n: int,
    shares: int,
    *,
    price: str = "100",
    rank: int | None = 60,
    up: bool | None = True,
    sector: str | None = None,
    lots: tuple[OwnLot, ...] | None = None,
    month_close: str | None = None,
) -> Input:
    """A stock at `price`, and at `month_close` at the end of last month, or `price` when
    None. `up` True is an uptrend, False a downtrend, None flat.
    """
    close = Decimal(price)
    if up is None:
        ema50, ema200 = close * Decimal("0.9"), close
    else:
        ema200 = close * (Decimal("0.9") if up else Decimal("1.1"))
        ema50 = close * (Decimal("0.95") if up else Decimal("1.05"))
    return Input(
        stock=stock(n, sector),
        held=Decimal(shares),
        close=Close(SESSION, close),
        ema50=ema50,
        ema200=ema200,
        from_high=Decimal(-5),
        rank=rank,
        fund_rank=None,
        conviction_rank=None,
        month_close=Decimal(month_close or price),
        corporate_action=False,
        eligible=True,
        lots=lots,
    )


def candidate(n: int, *, rank: int = 5, price: str = "100", **kw: object) -> Input:
    return held(n, 0, rank=rank, price=price, **kw)  # type: ignore[arg-type]


def holds(count: int, value: int = 10_000, start: int = 900) -> list[Input]:
    """Steady holdings that the rule keeps: rank 60 in an uptrend."""
    return [held(start + k, value // 100) for k in range(count)]


def after_session(counts: dict[int, Decimal], price: str) -> rule.Count:
    """Groww's counts after the session, each priced at its close."""
    return rule.Count(SESSION, counts, {i: Close(SESSION, Decimal(price)) for i in counts})


def by_symbol(day: rule.Day) -> dict[str, rule.Call]:
    return {call.stock.symbol: call for call in day.calls}


def today(
    inputs: list[Input], cash: Decimal = ZERO, market: Market | None = GREEN, on: date = TODAY
) -> rule.Day:
    return rule.day(on, SESSION, inputs, cash, market)


def test_ranks_and_trend_give_each_verb() -> None:
    found = by_symbol(
        today(
            [
                held(1, 100, rank=61),  # past the hold rank, in an uptrend
                held(2, 100, rank=None),  # outside the pool
                held(3, 100, rank=30, up=False),  # a downtrend
                held(4, 100, rank=30, up=None),  # mixed: held
                held(5, 900, rank=60),  # large, at the hold rank: held, never trimmed
                held(6, 80, rank=5),  # over half a slot and top ranked: held
                candidate(7, rank=15),  # bought
                candidate(8, rank=16),  # past the buy rank
                candidate(9, rank=3, up=None),  # not in an uptrend
                *holds(4),
            ]
        )
    )
    assert isinstance(found["S1"], Sell)
    assert isinstance(found["S2"], Sell)
    assert isinstance(found["S3"], Sell)
    assert isinstance(found["S4"], Hold)
    assert isinstance(found["S5"], Hold)
    assert isinstance(found["S6"], Hold)
    assert isinstance(found["S7"], Buy)
    assert "S8" not in found and "S9" not in found
    assert found["S3"].facts.trend == -1


def test_exits_and_could_buy_read_the_two_ranks() -> None:
    assert rule.could_buy(rule.BUY_RANK)
    assert not rule.could_buy(rule.BUY_RANK + 1)
    assert not rule.could_buy(None)
    facts = rule.Facts(60, Decimal(100), Decimal(95), Decimal(90), None, None, None, 0)
    assert not rule.exits(facts)
    assert rule.exits(replace(facts, rank=61))
    assert rule.exits(replace(facts, rank=None))
    assert rule.exits(replace(facts, rank=1, trend=-1))


def test_no_call_without_a_200_day_average_a_close_or_a_settled_count() -> None:
    short = replace(held(1, 10), ema200=None)
    stale = replace(held(2, 10), close=Close(date(2026, 12, 18), Decimal(100)))
    unpriced = replace(held(3, 10), close=None)
    split = replace(held(4, 10), corporate_action=True)
    not_held = replace(candidate(5), ema200=None)
    found = by_symbol(today([short, stale, unpriced, split, not_held]))
    assert {s: c.why for s, c in found.items() if isinstance(c, NoCall)} == {
        "S1": NoCallWhy.SHORT_HISTORY,
        "S2": NoCallWhy.NO_CLOSE,
        "S3": NoCallWhy.NO_CLOSE,
        "S4": NoCallWhy.CORPORATE_ACTION,
    }
    assert "S5" not in found


def test_a_stock_the_board_cannot_rank_has_no_call_and_is_not_sold() -> None:
    # Over 200 sessions, so it has a 200-day average, but under a year: the board skips it.
    young = replace(held(1, 10, rank=None, up=False), eligible=False)
    found = by_symbol(today([young, *holds(10)]))
    call = found["S1"]
    assert isinstance(call, NoCall) and call.why is NoCallWhy.UNRANKED


def test_the_regime_reads_the_nifty_500_and_the_breadth() -> None:
    assert rule.regime(GREEN) is Regime.GREEN
    assert rule.regime(AMBER) is Regime.AMBER
    assert rule.regime(RED) is Regime.RED
    assert rule.regime(None) is Regime.UNKNOWN
    assert rule.regime(replace(GREEN, nifty500_ema200=None)) is Regime.UNKNOWN
    # Without a breadth, a Nifty 500 over its average is green.
    assert rule.regime(replace(AMBER, breadth=None)) is Regime.GREEN
    # At the line is not under it.
    assert rule.regime(replace(AMBER, breadth=rule.BREADTH_PCT)) is Regime.GREEN


def test_a_falling_market_stops_every_buy_but_not_the_sales() -> None:
    book = [held(1, 100, rank=90), held(2, 10, rank=5), *holds(5), candidate(3)]
    found = by_symbol(today(book, market=RED))
    assert isinstance(found["S1"], Sell) and isinstance(found["S1"].order, MarketOrder)
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.MARKET_DOWN
    assert isinstance(found["S3"], Buy) and found["S3"].order is BuyLater.MARKET_DOWN
    unknown = by_symbol(today(book, market=None))
    assert isinstance(unknown["S3"], Buy) and unknown["S3"].order is BuyLater.NO_MARKET
    narrow = by_symbol(today(book, market=AMBER))
    assert isinstance(narrow["S3"], Buy) and isinstance(narrow["S3"].order, LimitOrder)


def test_no_buy_waits_for_money() -> None:
    # 11 holds of 10,000 and no money freed: a slot of 110,000 / 12.
    day = today([*holds(11), candidate(1)])
    assert day.freed_cash == ZERO
    assert day.slot == Decimal(110_000) / rule.SLOTS
    buy = by_symbol(day)["S1"]
    assert isinstance(buy, Buy) and isinstance(buy.order, LimitOrder)
    assert buy.order.shares == rule.slot_shares(day.slot, ZERO, Decimal(100), Decimal(101))
    assert buy.target == day.slot


def test_a_slot_is_the_stocks_and_the_money_freed_over_twelve() -> None:
    day = today([*holds(11), candidate(1, price="333")], Decimal(10_000))
    assert day.slot == Decimal(10_000)
    buy = by_symbol(day)["S1"]
    # The limit is 1% over the close, down to a 5-paisa tick. 29 shares at it and their charges
    # fit in 10,000; 30 would not.
    assert isinstance(buy, Buy)
    assert buy.order == LimitOrder(29, Decimal("336.30"), Decimal("9752.70"))
    assert buy.limit == Decimal("336.30")


def test_a_new_stock_takes_a_free_slot_and_a_full_book_makes_it_wait() -> None:
    full = by_symbol(today([*holds(12), candidate(1)]))
    assert isinstance(full["S1"], Buy) and full["S1"].order is BuyLater.BOOK_FULL
    day = today([*holds(11), candidate(1, rank=2), candidate(2, rank=3)])
    assert day.kept == 11
    found = by_symbol(day)
    assert isinstance(found["S1"], Buy) and isinstance(found["S1"].order, LimitOrder)
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.BOOK_FULL


def test_a_full_sale_frees_its_slot_and_a_sale_that_waits_keeps_it() -> None:
    sold = held(1, 100, rank=90)
    found = by_symbol(today([sold, *holds(11), candidate(2)]))
    assert isinstance(found["S2"], Buy) and isinstance(found["S2"].order, LimitOrder)
    young = (OwnLot(date(2026, 9, 1), Decimal(100), Decimal(80)),)
    waiting = held(1, 100, rank=90, lots=young)
    day = today([waiting, *holds(11), candidate(2)])
    found = by_symbol(day)
    assert isinstance(found["S1"], Sell) and found["S1"].order is SaleLater.LONG_TERM
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.BOOK_FULL
    assert day.kept == 12


def test_a_top_up_takes_no_slot() -> None:
    # 12 stocks held: the book is full, but the part-filled one is topped up.
    part = held(1, 10, rank=5)
    found = by_symbol(today([part, *holds(11)]))["S1"]
    assert isinstance(found, Buy) and isinstance(found.order, LimitOrder)


def test_a_sector_at_its_cap_makes_a_buy_wait() -> None:
    bank = [held(10 + k, 100, sector="BANK") for k in range(rule.SECTOR_CAP)]
    selling = held(20, 100, rank=150, up=False, sector="IT")
    it = [held(30 + k, 100, sector="IT") for k in range(rule.SECTOR_CAP - 1)]
    found = by_symbol(
        today([*bank, selling, *it, candidate(1, sector="BANK"), candidate(2, sector="IT")])
    )
    capped, bought = found["S1"], found["S2"]
    assert isinstance(capped, Buy) and capped.order is BuyLater.SECTOR_CAP
    # A stock sold in full does not count, so IT has room for one.
    assert isinstance(bought, Buy) and isinstance(bought.order, LimitOrder)


def test_a_buy_that_waits_takes_no_place_in_its_sector() -> None:
    # IT has two: the first IT buy is above the slot, so the second is not capped by it.
    it = [held(30 + k, 100, sector="IT") for k in range(rule.SECTOR_CAP - 1)]
    first = candidate(1, rank=2, sector="IT", price="40000")
    second = candidate(2, rank=3, sector="IT")
    found = by_symbol(today([*it, *holds(4), first, second]))
    assert isinstance(found["S1"], Buy) and found["S1"].order is BuyLater.ABOVE_SLOT
    assert isinstance(found["S2"], Buy) and isinstance(found["S2"].order, LimitOrder)


def test_a_buy_placed_today_takes_a_place_in_its_sector() -> None:
    it = [held(30 + k, 100, sector="IT") for k in range(rule.SECTOR_CAP - 1)]
    first, second = candidate(1, rank=2, sector="IT"), candidate(2, rank=3, sector="IT")
    found = by_symbol(today([*it, *holds(4), first, second]))
    assert isinstance(found["S1"], Buy) and isinstance(found["S1"].order, LimitOrder)
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.SECTOR_CAP


def test_a_holding_with_a_corporate_action_does_not_size_the_slot() -> None:
    split = replace(held(1, 1_000), corporate_action=True)
    day = today([split, *holds(12)])
    assert day.stock_value == Decimal(120_000)
    assert day.slot == Decimal(10_000)


def test_a_holding_with_no_close_of_the_session_neither_sizes_the_slot_nor_has_a_value() -> None:
    # 500 on 16 Dec, then a split on 18 Dec: 1,000 shares after it at the old close would add
    # 5,00,000 to his stocks and many times the slot.
    stale = replace(held(1, 1_000, price="500"), close=Close(date(2026, 12, 16), Decimal(500)))
    day = today([stale, *holds(10), candidate(2)], Decimal(20_000))
    assert day.stock_value == Decimal(100_000)
    assert day.slot == Decimal(10_000)
    found = by_symbol(day)
    call = found["S1"]
    assert isinstance(call, NoCall) and call.why is NoCallWhy.NO_CLOSE
    assert rule.value(call, day.prices_session) is None
    buy = found["S2"]
    assert isinstance(buy, Buy) and isinstance(buy.order, LimitOrder)
    assert buy.order.amount <= day.slot


def test_a_part_filled_buy_buys_the_rest_up_to_a_slot() -> None:
    # 10 shares of a top-ranked stock: 1,000 of a slot of 10,000.
    part = held(1, 10, rank=5)
    day = today([part, *holds(10)], Decimal(19_000))
    assert day.slot == Decimal(10_000)
    buy = by_symbol(day)["S1"]
    assert isinstance(buy, Buy) and isinstance(buy.order, LimitOrder)
    assert buy.held == 10
    assert buy.target == Decimal(9_000)
    cost = buy.order.amount + charges(Side.BUY, buy.order.amount).total
    more = (buy.order.shares + 1) * buy.order.limit
    assert cost <= Decimal(9_000) < more + charges(Side.BUY, more).total
    # The shares he held before the order do not count towards it.
    assert rule.progress(buy, Decimal(10)) == rule.Progress(rule.CallState.OPEN, 0)
    assert rule.progress(buy, Decimal(12)) == rule.Progress(rule.CallState.PARTLY, 2)
    shares = buy.order.shares
    assert rule.progress(buy, 10 + Decimal(shares)) == rule.Progress(rule.CallState.DONE, shares)


def test_a_new_buy_the_slot_cuts_under_half_a_slot_waits() -> None:
    # A slot of 10,000. The limit is 4,999.50: two shares and their charges are over a slot,
    # and one is under half of it.
    found = by_symbol(today([*holds(11), candidate(1, price="4950")], Decimal(10_000)))["S1"]
    assert rule.limit_price(Decimal(4_950), Decimal(4_950)) == Decimal("4999.50")
    assert isinstance(found, Buy) and found.order is BuyLater.ABOVE_SLOT


def test_a_buy_above_the_slot_leaves_its_slot_to_the_next() -> None:
    above = candidate(2, price="40000", rank=1)
    found = by_symbol(today([above, *holds(10), candidate(3, rank=2)]))
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.ABOVE_SLOT
    assert isinstance(found["S3"], Buy) and isinstance(found["S3"].order, LimitOrder)


def test_a_single_share_worth_many_slots_is_held_not_trimmed() -> None:
    found = by_symbol(today([held(1, 1, price="40000"), *holds(11)]))
    assert isinstance(found["S1"], Hold)


def test_a_sale_sells_every_share_in_one_order() -> None:
    # Worth five slots: v2 has no cap on one order and no limit on the day's sales.
    lone = held(1, 500, rank=150, up=False)
    others = [held(2 + k, 100, rank=150, up=False) for k in range(4)]
    found = by_symbol(today([lone, *others, *holds(8)]))
    sale = found["S1"]
    assert isinstance(sale, Sell) and sale.order == MarketOrder(500, Decimal(50_000))
    assert all(
        isinstance(c, Sell) and isinstance(c.order, MarketOrder)
        for s, c in found.items()
        if s in {"S2", "S3", "S4", "S5"}
    )


def test_sales_come_worst_rank_first_then_largest() -> None:
    sales = [
        held(1, 100, rank=70),
        held(2, 100, rank=None),
        held(3, 150, rank=None),
        held(4, 120, rank=70, up=False),
    ]
    found = today([*sales, *holds(8)])
    assert [c.stock.symbol for c in found.calls if isinstance(c, Sell)] == ["S3", "S2", "S4", "S1"]


def test_buys_come_in_rank_order_and_fund_ranks_change_nothing() -> None:
    a = replace(candidate(1, rank=3), fund_rank=None)
    b = replace(candidate(2, rank=9), fund_rank=1)
    c = replace(candidate(3, rank=1), fund_rank=None)
    day = today([*holds(5), a, b, c])
    assert [x.stock.symbol for x in day.calls if isinstance(x, Buy)] == ["S3", "S1", "S2"]


def test_the_limit_rounds_down_to_its_price_bands_tick() -> None:
    # A DIVISLAB-like close: 1% over is 13,053.24, in the 10,000 to 20,000 band of ₹1 ticks.
    assert rule.limit_price(Decimal(12_924), Decimal(12_900)) == Decimal(13_053)
    # Under ₹250 the tick is a paisa: 1% over 123.45 is 124.6845.
    assert rule.limit_price(Decimal("123.45"), Decimal(120)) == Decimal("124.68")
    # The band is last month's close's: 1% over 999.99 is 1,009.9899, on 5 paise from a month
    # that ended at 990 and on 10 paise from one that ended at 1,000.
    assert rule.limit_price(Decimal("999.99"), Decimal(990)) == Decimal("1009.95")
    assert rule.limit_price(Decimal("999.99"), Decimal(1_000)) == Decimal("1009.90")
    assert rule.limit_price(Decimal(4_990), Decimal(5_000)) == Decimal("5039.50")
    assert rule.limit_price(Decimal(25_000), Decimal(25_000)) == Decimal(25_250)
    # Without last month's close, the band is the limit's own.
    assert rule.limit_price(Decimal(19_990), None) == Decimal(20_185)


def test_a_buys_tick_comes_from_last_months_close() -> None:
    # It ended last month at 1,010, in the band of 10-paisa ticks, and closed at 985.30: 1% over
    # is 995.153, which the 5-paisa tick of its own band would round to 995.15.
    found = by_symbol(today([*holds(10), candidate(1, price="985.30", month_close="1010")]))["S1"]
    assert isinstance(found, Buy) and isinstance(found.order, LimitOrder)
    assert found.order.limit == Decimal("995.10")


def test_with_no_stocks_and_no_money_freed_a_buy_is_above_the_slot() -> None:
    day = today([candidate(1)])
    assert day.slot == ZERO
    found = by_symbol(day)["S1"]
    assert isinstance(found, Buy) and found.order is BuyLater.ABOVE_SLOT


def test_a_day_keeps_the_market_and_the_rule_version() -> None:
    day = today([*holds(3)], market=AMBER)
    assert day.market == AMBER
    assert day.rule_version == rule.RULE_VERSION == 2
    assert day.kept == 3


def test_a_sale_with_reconciled_lots_shows_gain_and_keeps_young_winners() -> None:
    lots = (
        OwnLot(date(2024, 1, 10), Decimal(60), Decimal(150)),  # long-term loss
        OwnLot(date(2026, 6, 1), Decimal(30), Decimal(120)),  # short-term loss
        OwnLot(date(2026, 9, 1), Decimal(10), Decimal(80)),  # young winner, waits
    )
    found = by_symbol(today([held(1, 100, rank=150, up=False, lots=lots), *holds(10)]))
    sale = found["S1"]
    assert isinstance(sale, Sell)
    assert sale.order == MarketOrder(90, Decimal(9_000))
    assert sale.tax is not None
    assert sale.tax.long_gain == Decimal(-3_000)
    assert sale.tax.short_gain == Decimal(-600)
    assert [(w.quantity, w.long_term_from) for w in sale.tax.waits] == [
        (Decimal(10), date(2027, 9, 2))
    ]
    # The 30 short-term shares sold today would have turned long-term on 2 Jun 2027.
    assert [(w.quantity, w.bought, w.long_term_from) for w in sale.tax.short] == [
        (Decimal(30), date(2026, 6, 1), date(2027, 6, 2))
    ]


def test_a_sale_whose_every_share_waits_is_not_placed_today() -> None:
    lots = (OwnLot(date(2026, 9, 1), Decimal(100), Decimal(80)),)
    found = by_symbol(today([held(1, 100, rank=150, up=False, lots=lots), *holds(10)]))
    sale = found["S1"]
    assert isinstance(sale, Sell) and sale.order is SaleLater.LONG_TERM
    assert sale.tax is not None and sale.tax.short == ()


def test_a_sale_without_reconciled_lots_has_no_tax_line() -> None:
    found = by_symbol(today([held(1, 100, rank=150, up=False), *holds(10)]))
    sale = found["S1"]
    assert isinstance(sale, Sell) and sale.tax is None


def test_a_hold_says_when_its_short_term_shares_turn_long_term() -> None:
    lots = (
        OwnLot(date(2024, 1, 10), Decimal(60), Decimal(150)),
        OwnLot(date(2026, 6, 1), Decimal(30), Decimal(80)),
        OwnLot(date(2026, 6, 1), Decimal(5), Decimal(90)),
        OwnLot(date(2026, 9, 1), Decimal(5), Decimal(120)),
    )
    found = by_symbol(today([held(1, 100, lots=lots), held(2, 50), *holds(5)]))
    hold, unknown = found["S1"], found["S2"]
    assert isinstance(hold, Hold) and hold.short is not None
    assert [(w.quantity, w.long_term_from) for w in hold.short] == [
        (Decimal(35), date(2027, 6, 2)),
        (Decimal(5), date(2027, 9, 2)),
    ]
    assert isinstance(unknown, Hold) and unknown.short is None
    old = (OwnLot(date(2024, 1, 10), Decimal(100), Decimal(150)),)
    aged = by_symbol(today([held(1, 100, lots=old), *holds(5)]))["S1"]
    assert isinstance(aged, Hold) and aged.short == ()


def test_atr_is_carried_into_the_facts() -> None:
    found = by_symbol(today([replace(held(1, 100), atr=Decimal("2.5")), *holds(5)]))["S1"]
    assert isinstance(found, Hold) and found.facts.atr == Decimal("2.5")


def test_freed_cash_adds_sales_spends_buys_and_skips_a_bonus() -> None:
    before = {1: Decimal(100), 2: Decimal(10), 3: Decimal(50)}
    after = {2: Decimal(20), 3: Decimal(100)}
    closes = {1: Close(SESSION, Decimal(100)), 2: Close(SESSION, Decimal(100))}
    closes[3] = Close(SESSION, Decimal(10))
    step = rule.Count(SESSION, after, closes, frozenset({3}))
    found = rule.freed_cash(Decimal(500), before, [step])
    # 10,000 sold less 45.78 of charges, 1,000 bought and 7.09; holding 3 had a bonus.
    assert found == Decimal("9447.13")
    nothing = rule.Count(SESSION, {1: Decimal(5)}, closes)
    assert rule.freed_cash(ZERO, {}, [nothing]) == ZERO


def test_freed_cash_replays_a_sale_and_a_buy_back_at_their_own_closes() -> None:
    monday, tuesday = date(2026, 12, 21), date(2026, 12, 22)
    sold = rule.Count(monday, {1: ZERO}, {1: Close(monday, Decimal(100))})
    bought = rule.Count(tuesday, {1: Decimal(100)}, {1: Close(tuesday, Decimal(120))})
    found = rule.freed_cash(Decimal(5_000), {1: Decimal(100)}, [sold, bought])
    sale, buy = Decimal(10_000), Decimal(12_000)
    expected = 5_000 + sale - charges(Side.SELL, sale).total - buy - charges(Side.BUY, buy).total
    assert found == expected


def test_freed_cash_floors_at_zero_after_each_session() -> None:
    monday, tuesday = date(2026, 12, 21), date(2026, 12, 22)
    bought = rule.Count(monday, {1: Decimal(10)}, {1: Close(monday, Decimal(100))})
    sold = rule.Count(tuesday, {1: ZERO}, {1: Close(tuesday, Decimal(100))})
    found = rule.freed_cash(ZERO, {}, [bought, sold])
    assert found == Decimal(1_000) - charges(Side.SELL, Decimal(1_000)).total


def test_a_sale_is_not_credited_at_an_older_close() -> None:
    monday, tuesday = date(2026, 12, 21), date(2026, 12, 22)
    stale = rule.Count(tuesday, {1: ZERO}, {1: Close(monday, Decimal(100))})
    assert rule.freed_cash(Decimal(500), {1: Decimal(100)}, [stale]) == Decimal(500)


def test_a_purchase_with_no_close_of_its_session_leaves_no_money_freed() -> None:
    monday, tuesday = date(2026, 12, 21), date(2026, 12, 22)
    unpriced = rule.Count(tuesday, {1: Decimal(10)}, {})
    assert rule.freed_cash(Decimal(5_000), {}, [unpriced]) == ZERO
    stale = rule.Count(tuesday, {1: Decimal(10)}, {1: Close(monday, Decimal(100))})
    assert rule.freed_cash(Decimal(5_000), {}, [stale]) == ZERO
    # A later step's sale is credited again.
    sold = rule.Count(tuesday, {}, {1: Close(tuesday, Decimal(100))})
    after = rule.freed_cash(Decimal(5_000), {}, [unpriced, sold])
    assert after == Decimal(1_000) - charges(Side.SELL, Decimal(1_000)).total
