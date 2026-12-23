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
) -> Input:
    """A stock at `price`. `up` True is an uptrend, False a downtrend, None flat."""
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
        corporate_action=False,
        lots=lots,
    )


def candidate(n: int, *, rank: int = 5, price: str = "100", **kw: object) -> Input:
    return held(n, 0, rank=rank, price=price, **kw)  # type: ignore[arg-type]


def holds(count: int, value: int = 10_000, start: int = 900) -> list[Input]:
    """Steady holdings that the rule keeps: rank 60 in an uptrend scores 0.5."""
    return [held(start + k, value // 100) for k in range(count)]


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
        cash = rule.freed_cash(
            cash,
            {1: Decimal(shares)},
            {1: Decimal(shares - sale.order.shares)},
            {1: Decimal(100)},
            (),
        )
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
    # 36 shares of 333 fit in 12,000; the limit is 1% over the close, on a 5-paisa tick.
    assert first.order == LimitOrder(36, Decimal("336.35"), Decimal("12108.60"))
    second, third = found["S2"], found["S3"]
    assert isinstance(second, Buy) and isinstance(second.order, LimitOrder)
    assert isinstance(third, Buy) and third.order is BuyLater.PACED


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
    cash = rule.freed_cash(ZERO, {1: Decimal(400)}, {1: Decimal(left)}, {1: Decimal(100)}, ())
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
    prices = {1: Decimal(100), 2: Decimal(100), 3: Decimal(10)}
    found = rule.freed_cash(Decimal(500), before, after, prices, moved=[3])
    # 10,000 sold less 45.78 of charges, 1,000 bought and 7.09; holding 3 had a bonus.
    assert found == Decimal("9447.13")
    assert rule.freed_cash(ZERO, {}, {1: Decimal(5)}, prices, ()) == ZERO
