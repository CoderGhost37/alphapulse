"""The daily rule on small books: its bands and verbs, when it makes no call, the sector cap,
the pacing and the order cap, buy sizing from freed cash, tax from his own lots, and the
freed-cash estimate from Groww's counts."""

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
    MarketOrder,
    NoCall,
    NoCallWhy,
    SaleLater,
    Sell,
    Stock,
    Trim,
)
from alphapulse.picks.charges import Side, charges
from alphapulse.trendcalm.rule import Close, OwnLot

TODAY = date(2026, 12, 23)
SESSION = date(2026, 12, 22)
ZERO = Decimal(0)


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
    """Steady holdings that the rule keeps: rank 60 in an uptrend scores 0.5."""
    return [held(start + k, value // 100) for k in range(count)]


def after_session(counts: dict[int, Decimal], price: str) -> rule.Count:
    """Groww's counts after the session, each priced at its close."""
    return rule.Count(SESSION, counts, {i: Close(SESSION, Decimal(price)) for i in counts})


def by_symbol(day: rule.Day) -> dict[str, rule.Call]:
    return {call.stock.symbol: call for call in day.calls}


def test_bands_give_each_verb() -> None:
    found = by_symbol(
        rule.day(
            TODAY,
            SESSION,
            [
                held(1, 100, rank=150, up=False),  # -1 and -1: -1
                held(2, 100, rank=150, up=None),  # -1 and 0: -0.5, at EXIT
                held(3, 100, rank=60, up=None),  # 0 and 0: 0
                held(4, 900, rank=60, up=True),  # large, 0.5
                held(5, 100, rank=10, up=True),  # 1.5
                candidate(6, rank=10),  # 1.5, not held
                candidate(7, rank=30),  # 1 and 1: 1.0, under ENTER
                *holds(10),
            ],
            ZERO,
        )
    )
    assert isinstance(found["S1"], Sell)
    assert isinstance(found["S2"], Sell)
    assert isinstance(found["S3"], Hold)
    assert isinstance(found["S4"], Trim)
    assert isinstance(found["S5"], Hold)
    assert isinstance(found["S6"], Buy)
    assert "S7" not in found
    assert found["S1"].facts.score == Decimal(-1)
    assert found["S5"].facts.score == Decimal("1.5")


def test_a_large_holding_that_still_scores_enter_is_held() -> None:
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 900, rank=10), *holds(10)], ZERO))
    assert isinstance(found["S1"], Hold)


def test_a_trim_keeps_two_slots() -> None:
    # 10 holds of 10,000 and one of 90,000: a book of 190,000, a slot of 9,500.
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 900), *holds(10)], ZERO))
    trim = found["S1"]
    assert isinstance(trim, Trim)
    assert trim.keep == 190
    assert trim.order == MarketOrder(190, Decimal(19_000))


def test_no_trim_on_a_day_a_held_stock_has_no_usable_price() -> None:
    # The holding priced only at an older close leaves the slot smaller than his book is.
    stale = replace(held(2, 500), close=Close(date(2026, 12, 16), Decimal(100)))
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 900), stale, *holds(10)], ZERO))
    assert isinstance(found["S1"], Hold)


def test_no_call_without_a_200_day_average_a_close_or_a_settled_count() -> None:
    short = replace(held(1, 10), ema200=None)
    stale = replace(held(2, 10), close=Close(date(2026, 12, 18), Decimal(100)))
    unpriced = replace(held(3, 10), close=None)
    split = replace(held(4, 10), corporate_action=True)
    not_held = replace(candidate(5), ema200=None)
    found = by_symbol(rule.day(TODAY, SESSION, [short, stale, unpriced, split, not_held], ZERO))
    assert {s: c.why for s, c in found.items() if isinstance(c, NoCall)} == {
        "S1": NoCallWhy.SHORT_HISTORY,
        "S2": NoCallWhy.NO_CLOSE,
        "S3": NoCallWhy.NO_CLOSE,
        "S4": NoCallWhy.CORPORATE_ACTION,
    }
    assert "S5" not in found


def test_a_stock_outside_the_pool_scores_the_lowest_momentum() -> None:
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 10, rank=None, up=None)], ZERO))
    call = found["S1"]
    assert isinstance(call, Sell)
    assert call.facts.momentum == rule.OUTSIDE
    assert call.facts.rank is None


def test_a_stock_the_board_cannot_rank_has_no_call_and_is_not_sold() -> None:
    # Over 200 sessions, so it has a 200-day average, but under a year: the board skips it.
    young = replace(held(1, 10, rank=None, up=False), eligible=False)
    found = by_symbol(rule.day(TODAY, SESSION, [young, *holds(10)], ZERO))
    call = found["S1"]
    assert isinstance(call, NoCall) and call.why is NoCallWhy.UNRANKED


def test_could_buy_reads_only_the_top_band() -> None:
    assert rule.could_buy(20)
    assert not rule.could_buy(21)
    assert not rule.could_buy(None)


def test_a_sector_at_its_cap_makes_a_buy_wait() -> None:
    bank = [held(10 + k, 100, sector="BANK") for k in range(5)]
    selling = held(20, 100, rank=150, up=False, sector="IT")
    it = [held(30 + k, 100, sector="IT") for k in range(4)]
    found = by_symbol(
        rule.day(
            TODAY,
            SESSION,
            [*bank, selling, *it, candidate(1, sector="BANK"), candidate(2, sector="IT")],
            Decimal(100_000),
        )
    )
    capped, bought = found["S1"], found["S2"]
    assert isinstance(capped, Buy) and capped.order is BuyLater.SECTOR_CAP
    # A stock being sold does not count, so IT has four and room for one.
    assert isinstance(bought, Buy) and isinstance(bought.order, LimitOrder)


def test_a_buy_that_waits_takes_no_place_in_its_sector() -> None:
    # IT has four: the first IT buy waits for money, so the second is not capped by it.
    it = [held(30 + k, 100, sector="IT") for k in range(4)]
    first, second = candidate(1, rank=2, sector="IT"), candidate(2, rank=3, sector="IT")
    found = by_symbol(rule.day(TODAY, SESSION, [*it, *holds(16), first, second], Decimal(1_000)))
    assert isinstance(found["S1"], Buy) and found["S1"].order is BuyLater.NO_CASH
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.NO_CASH


def test_a_sale_that_sells_only_part_today_keeps_its_place_in_the_sector() -> None:
    it = [held(30 + k, 100, sector="IT") for k in range(4)]
    # 50,000 of a 290,000 book with 100,000 freed: one order sells two slots, 290 of 500.
    selling = held(20, 500, rank=150, up=False, sector="IT")
    day = rule.day(
        TODAY, SESSION, [*it, selling, *holds(10), candidate(1, sector="IT")], Decimal(100_000)
    )
    found = by_symbol(day)
    sale = found["S20"]
    assert isinstance(sale, Sell) and isinstance(sale.order, MarketOrder)
    assert sale.order.shares < 500
    capped = found["S1"]
    assert isinstance(capped, Buy) and capped.order is BuyLater.SECTOR_CAP


def test_a_paced_sale_keeps_its_place_in_the_sector() -> None:
    it = [held(30 + k, 100, sector="IT") for k in range(4)]
    first = [held(40 + k, 100, rank=150, up=False) for k in range(rule.MOST_SALES)]
    waiting = held(20, 100, rank=150, up=None, sector="IT")
    day = rule.day(
        TODAY,
        SESSION,
        [*it, *first, waiting, *holds(10), candidate(1, sector="IT")],
        Decimal(100_000),
    )
    found = by_symbol(day)
    assert isinstance(found["S20"], Sell) and found["S20"].order is SaleLater.PACED
    capped = found["S1"]
    assert isinstance(capped, Buy) and capped.order is BuyLater.SECTOR_CAP


def test_a_holding_with_a_corporate_action_does_not_size_the_slot() -> None:
    split = replace(held(1, 1_000), corporate_action=True)
    day = rule.day(TODAY, SESSION, [split, *holds(20)], ZERO)
    assert day.stock_value == Decimal(200_000)
    assert day.slot == Decimal(10_000)


def test_a_holding_with_no_close_of_the_session_neither_sizes_the_slot_nor_has_a_value() -> None:
    # 500 on 16 Dec, then a split on 18 Dec: 1,000 shares after it at the old close would add
    # 5,00,000 to his stocks and triple the slot.
    stale = replace(held(1, 1_000, price="500"), close=Close(date(2026, 12, 16), Decimal(500)))
    day = rule.day(TODAY, SESSION, [stale, *holds(20), candidate(2)], Decimal(50_000))
    assert day.stock_value == Decimal(200_000)
    assert day.slot == Decimal(12_500)
    found = by_symbol(day)
    call = found["S1"]
    assert isinstance(call, NoCall) and call.why is NoCallWhy.NO_CLOSE
    assert rule.value(call, day.prices_session) is None
    buy = found["S2"]
    assert isinstance(buy, Buy) and isinstance(buy.order, LimitOrder)
    assert buy.order.amount <= day.slot


def test_a_part_filled_buy_buys_the_rest_up_to_a_slot() -> None:
    # 10 shares of a top-ranked stock: 1,000 of a slot of 12,550.
    part = held(1, 10, rank=5)
    day = rule.day(TODAY, SESSION, [part, *holds(20)], Decimal(50_000))
    buy = by_symbol(day)["S1"]
    assert isinstance(buy, Buy) and isinstance(buy.order, LimitOrder)
    assert buy.held == 10
    room = day.slot - 10 * Decimal(100)
    cost = buy.order.amount + charges(Side.BUY, buy.order.amount).total
    more = (buy.order.shares + 1) * buy.order.limit
    assert cost <= room < more + charges(Side.BUY, more).total
    # The shares he held before the order do not count towards it.
    assert rule.progress(buy, Decimal(10)) == rule.Progress(rule.CallState.OPEN, 0)
    assert rule.progress(buy, Decimal(12)) == rule.Progress(rule.CallState.PARTLY, 2)
    shares = buy.order.shares
    assert rule.progress(buy, 10 + Decimal(shares)) == rule.Progress(rule.CallState.DONE, shares)


def test_a_holding_over_half_a_slot_that_scores_enter_is_held_not_topped_up() -> None:
    # 7,000 of a slot of 12,850.
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 70, rank=5), *holds(20)], Decimal(50_000)))
    assert isinstance(found["S1"], Hold)


def test_a_buy_the_money_cuts_under_half_a_slot_waits() -> None:
    # A slot of 10,250: 5,000 buys 49 shares at 101, under half of it.
    short = by_symbol(rule.day(TODAY, SESSION, [*holds(20), candidate(1)], Decimal(5_000)))
    assert isinstance(short["S1"], Buy) and short["S1"].order is BuyLater.NO_CASH
    # A slot of 10,300: 6,000 buys 59 shares, over half of it.
    enough = by_symbol(rule.day(TODAY, SESSION, [*holds(20), candidate(1)], Decimal(6_000)))
    buy = enough["S1"]
    assert isinstance(buy, Buy) and isinstance(buy.order, LimitOrder)
    assert buy.order.shares == 59
    assert buy.order.amount + charges(Side.BUY, buy.order.amount).total <= Decimal(6_000)


def test_a_new_buy_the_slot_cuts_under_half_a_slot_waits() -> None:
    # A slot of 10,000. The limit is 4,999.50: two shares and their charges are over a slot,
    # and one is under half of it, though the money would pay for it.
    found = by_symbol(
        rule.day(TODAY, SESSION, [*holds(19), candidate(1, price="4950")], Decimal(10_000))
    )["S1"]
    assert rule.limit_price(Decimal(4_950), Decimal(4_950)) == Decimal("4999.50")
    assert isinstance(found, Buy) and found.order is BuyLater.ABOVE_SLOT


def test_a_top_up_the_money_cuts_buys_what_fits() -> None:
    # 10 shares of a top-ranked stock, 1,000 of a slot of 10,150: the money buys 19 of the 88
    # more a slot would take, under half a slot, and still buys them.
    part = held(1, 10, rank=5)
    found = by_symbol(rule.day(TODAY, SESSION, [part, *holds(20)], Decimal(2_000)))["S1"]
    assert isinstance(found, Buy)
    assert found.order == LimitOrder(19, Decimal(101), Decimal(1_919))


def test_a_new_buy_no_money_could_make_waits_above_the_slot_and_keeps_the_money() -> None:
    # A slot of 10,005. Two shares at the 4,999.50 limit cost 10,022.68 with charges, and one
    # is under half a slot: above the slot whatever the money, which is too little even for
    # one share. The top-up after it still buys with that money.
    above = replace(candidate(2, price="4950", rank=1), fund_rank=1)
    part = held(1, 10, rank=5)
    book = [above, part, held(3, 71), *holds(19)]
    day = rule.day(TODAY, SESSION, book, Decimal(2_000))
    assert day.slot == Decimal(10_005)
    found = by_symbol(day)
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.ABOVE_SLOT
    assert isinstance(found["S1"], Buy) and isinstance(found["S1"].order, LimitOrder)


def test_a_holding_between_two_and_two_and_a_half_slots_is_held() -> None:
    # 23,000 of 213,000: a slot of 10,650, so over two slots and under two and a half.
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 230), *holds(19)], ZERO))
    assert isinstance(found["S1"], Hold)


def test_a_single_share_worth_three_slots_is_held_not_trimmed() -> None:
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 1, price="40000"), *holds(19)], ZERO))
    assert isinstance(found["S1"], Hold)


def test_a_single_share_worth_more_than_the_order_cap_is_still_sold() -> None:
    lone = held(1, 1, price="40000", rank=150, up=False)
    found = by_symbol(rule.day(TODAY, SESSION, [lone, *holds(19)], ZERO))
    sale = found["S1"]
    assert isinstance(sale, Sell) and sale.order == MarketOrder(1, Decimal(40_000))


def test_at_most_three_sales_a_day_lowest_score_then_largest_first() -> None:
    sales = [
        held(1, 100, rank=150, up=None),  # -0.5
        held(2, 100, rank=150, up=False),  # -1, small
        held(3, 150, rank=150, up=False),  # -1, larger
        held(4, 120, rank=150, up=None),  # -0.5, larger
        held(5, 100, rank=150, up=False),  # -1, smallest by ISIN tie
    ]
    found = rule.day(TODAY, SESSION, [*sales, *holds(15)], ZERO)
    order = [(c.stock.symbol, c.order) for c in found.calls if isinstance(c, Sell)]
    assert [s for s, o in order if isinstance(o, MarketOrder)] == ["S3", "S2", "S5"]
    assert [s for s, o in order if o is SaleLater.PACED] == ["S4", "S1"]


def test_a_five_slot_holding_sells_over_three_sessions() -> None:
    others = holds(15)
    shares, cash = 500, ZERO
    sessions = 0
    while shares > 0:
        day = rule.day(TODAY, SESSION, [held(1, shares, rank=150, up=False), *others], cash)
        (sale,) = (c for c in day.calls if isinstance(c, Sell))
        assert isinstance(sale.order, MarketOrder)
        assert sale.order.amount <= rule.ORDER_SLOTS * day.slot
        sessions += 1
        left = {1: Decimal(shares - sale.order.shares)}
        cash = rule.freed_cash(cash, {1: Decimal(shares)}, [after_session(left, "100")])
        shares -= sale.order.shares
    assert sessions == 3


def test_buys_are_one_slot_from_freed_cash_at_most_two() -> None:
    # 20 holds of 10,000: a slot of (200,000 + cash) / 20.
    cash = Decimal(40_000)
    day = rule.day(
        TODAY,
        SESSION,
        [*holds(20), candidate(1, price="333"), candidate(2, rank=6), candidate(3, rank=7)],
        cash,
    )
    found = by_symbol(day)
    assert day.slot == Decimal(12_000)
    first = found["S1"]
    assert isinstance(first, Buy)
    # The limit is 1% over the close, down to a 5-paisa tick. 35 shares at it and their charges
    # fit in 12,000; 36 would not.
    assert first.order == LimitOrder(35, Decimal("336.30"), Decimal("11770.50"))
    second, third = found["S2"], found["S3"]
    assert isinstance(second, Buy) and isinstance(second.order, LimitOrder)
    assert isinstance(third, Buy) and third.order is BuyLater.PACED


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
    found = by_symbol(
        rule.day(
            TODAY,
            SESSION,
            [*holds(20), candidate(1, price="985.30", month_close="1010")],
            Decimal(40_000),
        )
    )["S1"]
    assert isinstance(found, Buy) and isinstance(found.order, LimitOrder)
    assert found.order.limit == Decimal("995.10")
    assert found.order.limit % Decimal("0.10") == 0


def test_buys_stop_when_freed_cash_runs_out() -> None:
    day = rule.day(
        TODAY, SESSION, [*holds(20), candidate(1, rank=2), candidate(2, rank=3)], Decimal(15_000)
    )
    found = by_symbol(day)
    assert isinstance(found["S1"], Buy) and isinstance(found["S1"].order, LimitOrder)
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.NO_CASH


def test_no_buy_without_freed_cash_or_when_a_share_costs_more_than_a_slot() -> None:
    found = by_symbol(
        rule.day(TODAY, SESSION, [*holds(20), candidate(1), candidate(2, price="20000")], ZERO)
    )
    assert isinstance(found["S1"], Buy) and found["S1"].order is BuyLater.NO_CASH
    assert isinstance(found["S2"], Buy) and found["S2"].order is BuyLater.ABOVE_SLOT


def test_with_no_stocks_and_no_money_freed_a_buy_waits_for_money() -> None:
    day = rule.day(TODAY, SESSION, [candidate(1)], ZERO)
    assert day.slot == ZERO
    found = by_symbol(day)["S1"]
    assert isinstance(found, Buy) and found.order is BuyLater.NO_CASH


def test_buys_rank_by_score_then_fund_rank_then_momentum_rank() -> None:
    a = replace(candidate(1, rank=3), fund_rank=None)
    b = replace(candidate(2, rank=9), fund_rank=4)
    c = replace(candidate(3, rank=1), fund_rank=None)
    day = rule.day(TODAY, SESSION, [*holds(20), a, b, c], ZERO)
    assert [x.stock.symbol for x in day.calls if isinstance(x, Buy)] == ["S2", "S3", "S1"]


def test_day_two_after_a_sale_buys_with_the_money_it_freed() -> None:
    selling = held(1, 400, rank=150, up=False)
    book = [selling, *holds(16), candidate(2)]
    first = rule.day(TODAY, SESSION, book, ZERO)
    calls = by_symbol(first)
    assert isinstance(calls["S2"], Buy) and calls["S2"].order is BuyLater.NO_CASH
    sale = calls["S1"]
    assert isinstance(sale, Sell) and isinstance(sale.order, MarketOrder)
    left = 400 - sale.order.shares
    cash = rule.freed_cash(ZERO, {1: Decimal(400)}, [after_session({1: Decimal(left)}, "100")])
    second = by_symbol(
        rule.day(
            date(2026, 12, 24), SESSION, [replace(selling, held=Decimal(left)), *book[1:]], cash
        )
    )
    buy = second["S2"]
    assert isinstance(buy, Buy) and isinstance(buy.order, LimitOrder)


def test_a_sale_with_reconciled_lots_shows_gain_and_keeps_young_winners() -> None:
    lots = (
        OwnLot(date(2024, 1, 10), Decimal(60), Decimal(150)),  # long-term loss
        OwnLot(date(2026, 6, 1), Decimal(30), Decimal(120)),  # short-term loss
        OwnLot(date(2026, 9, 1), Decimal(10), Decimal(80)),  # young winner, waits
    )
    found = by_symbol(
        rule.day(TODAY, SESSION, [held(1, 100, rank=150, up=False, lots=lots), *holds(30)], ZERO)
    )
    sale = found["S1"]
    assert isinstance(sale, Sell)
    assert sale.order == MarketOrder(90, Decimal(9_000))
    assert sale.tax is not None
    assert sale.tax.long_gain == Decimal(-3_000)
    assert sale.tax.short_gain == Decimal(-600)
    assert [(w.quantity, w.long_term_from) for w in sale.tax.waits] == [
        (Decimal(10), date(2027, 9, 2))
    ]


def test_a_trim_shows_only_the_waits_among_the_shares_it_sells() -> None:
    lots = (
        OwnLot(date(2024, 1, 10), Decimal(800), Decimal(150)),  # long-term loss, sold first
        OwnLot(date(2026, 9, 1), Decimal(100), Decimal(80)),  # young winner, the newest
    )
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 900, lots=lots), *holds(10)], ZERO))
    trim = found["S1"]
    assert isinstance(trim, Trim) and trim.order == MarketOrder(190, Decimal(19_000))
    assert trim.tax is not None
    assert (trim.tax.waits, trim.tax.behind) == ((), ZERO)
    sale = by_symbol(
        rule.day(TODAY, SESSION, [held(1, 900, rank=150, up=False, lots=lots), *holds(10)], ZERO)
    )["S1"]
    assert isinstance(sale, Sell) and sale.tax is not None
    assert [w.quantity for w in sale.tax.waits] == [Decimal(100)]


def test_a_trim_never_sells_into_a_day_that_holds_young_winners() -> None:
    # A slot of 25,000: the trim keeps 500 and wants 400. The loser bought on 1 Sep 2026 is
    # listed first, but a demat may sell that day's winners first, so only the 350 bought in
    # 2024 go today, and 50 of the trim's own shares wait.
    lots = (
        OwnLot(date(2024, 1, 10), Decimal(350), Decimal(150)),
        OwnLot(date(2026, 9, 1), Decimal(100), Decimal(150)),
        OwnLot(date(2026, 9, 1), Decimal(450), Decimal(80)),
    )
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 900, lots=lots), *holds(41)], ZERO))
    trim = found["S1"]
    assert isinstance(trim, Trim) and trim.keep == 500
    assert trim.order == MarketOrder(350, Decimal(35_000))
    assert trim.tax is not None
    assert [(w.quantity, w.long_term_from) for w in trim.tax.waits] == [
        (Decimal(50), date(2027, 9, 2))
    ]
    assert trim.tax.behind == ZERO


def test_a_trims_waits_are_its_oldest_purchase_days_and_no_later() -> None:
    # A slot of 25,000: the trim keeps 500 and wants 400. The 350 of 2024 go today; the 50 left
    # are January's young winners and March's losers behind them, not September's winners.
    lots = (
        OwnLot(date(2024, 1, 10), Decimal(350), Decimal(150)),
        OwnLot(date(2026, 1, 10), Decimal(10), Decimal(80)),
        OwnLot(date(2026, 3, 10), Decimal(40), Decimal(150)),
        OwnLot(date(2026, 9, 1), Decimal(500), Decimal(80)),
    )
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 900, lots=lots), *holds(41)], ZERO))
    trim = found["S1"]
    assert isinstance(trim, Trim) and trim.keep == 500
    assert trim.order == MarketOrder(350, Decimal(35_000))
    assert trim.tax is not None
    assert [(w.quantity, w.long_term_from) for w in trim.tax.waits] == [
        (Decimal(10), date(2027, 1, 11))
    ]
    assert trim.tax.behind == Decimal(40)


def test_a_trim_that_waits_whole_takes_one_purchase_day_with_its_losers() -> None:
    # A slot of 3,000: the trim keeps 60 and wants 40. August's 10 winners and the 30 losers of
    # the same day are those 40; December's winners are not among them.
    lots = (
        OwnLot(date(2026, 8, 1), Decimal(10), Decimal(80)),
        OwnLot(date(2026, 8, 1), Decimal(30), Decimal(150)),
        OwnLot(date(2026, 12, 1), Decimal(60), Decimal(80)),
    )
    found = by_symbol(rule.day(TODAY, SESSION, [held(1, 100, lots=lots), *holds(5)], ZERO))
    trim = found["S1"]
    assert isinstance(trim, Trim) and trim.keep == 60
    assert trim.order is SaleLater.LONG_TERM
    assert trim.tax is not None
    assert [(w.quantity, w.long_term_from) for w in trim.tax.waits] == [
        (Decimal(10), date(2027, 8, 2))
    ]
    assert trim.tax.behind == Decimal(30)


def test_a_sale_whose_every_share_waits_is_not_placed_today() -> None:
    lots = (OwnLot(date(2026, 9, 1), Decimal(100), Decimal(80)),)
    found = by_symbol(
        rule.day(TODAY, SESSION, [held(1, 100, rank=150, up=False, lots=lots), *holds(10)], ZERO)
    )
    sale = found["S1"]
    assert isinstance(sale, Sell) and sale.order is SaleLater.LONG_TERM


def test_a_sale_without_reconciled_lots_has_no_tax_line() -> None:
    found = by_symbol(
        rule.day(TODAY, SESSION, [held(1, 100, rank=150, up=False), *holds(10)], ZERO)
    )
    sale = found["S1"]
    assert isinstance(sale, Sell) and sale.tax is None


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
