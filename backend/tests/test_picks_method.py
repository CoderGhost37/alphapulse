"""The fund picks rule, from literals: the list, its weights and the action for each stock."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from alphapulse.picks.method import (
    Add,
    BelowOneShare,
    Buy,
    Changes,
    Close,
    Held,
    Hold,
    HoldWhy,
    Keep,
    Month,
    NoBudget,
    NoPrice,
    Sell,
    Shares,
    Stock,
    Trim,
    advise,
    consensus,
)

D = Decimal
MONTH = Month(
    month=date(2026, 10, 1),
    previous_month=date(2026, 9, 1),
    schemes_read=330,
    schemes_expected=333,
    schemes_compared=327,
    imported_at=datetime(2026, 11, 12, 7, 10, tzinfo=UTC),
    file_sha256="a" * 64,
)
CLOSE_DAY = date(2026, 11, 20)


def isin(i: int) -> str:
    return f"INE{i:04d}A0101"


def stock(
    i: int,
    total: str,
    *,
    foreign: bool = False,
    schemes: int = 10,
    previous: str | None = None,
    changes: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> Stock:
    return Stock(
        isin=f"US{i:09d}0" if foreign else isin(i),
        name=f"Stock {i}",
        industry="Banks",
        foreign=foreign,
        total_weight_pct=D(total),
        schemes=schemes,
        amcs=min(schemes, 5),
        value_crore=D(100),
        share_pct=D(1),
        changes=Changes(*changes),
        previous_total_weight_pct=None if previous is None else D(previous),
        previous_schemes=None if previous is None else (10 if D(previous) else 0),
        instrument_id=i,
        symbol=f"S{i}",
    )


def universe() -> list[Stock]:
    """Ranks 1 to 25 hold the same total, so each pick's target is exactly 4%. Ranks 26 to 40
    hold less, in order.
    """
    return [stock(i, "100") for i in range(1, 26)] + [stock(i, str(60 - i)) for i in range(26, 41)]


def held(i: int, quantity: int, close: str | None, average: str = "100") -> Held:
    return Held(
        isin=isin(i),
        name=f"Stock {i}",
        symbol=f"S{i}",
        instrument_id=i,
        quantity=D(quantity),
        average_price=D(average),
        close=None if close is None else Close(CLOSE_DAY, D(close)),
    )


def closes(price: str, ids: range = range(1, 41)) -> dict[int, Close]:
    return {i: Close(CLOSE_DAY, D(price)) for i in ids}


def by_isin(actions: tuple[object, ...]) -> dict[str, object]:
    found: dict[str, object] = {}
    for action in actions:
        match action:
            case Buy(pick=p) | Add(pick=p) | Trim(pick=p) | Hold(pick=p):
                found[p.ranked.stock.isin] = action
            case Keep(held=h) | Sell(held=h):
                found[h.isin] = action
    return found


def test_the_list_is_the_25_largest_totals_with_foreign_stocks_left_out() -> None:
    stocks = [stock(i, str(1000 - i)) for i in range(1, 31)]
    stocks.append(stock(99, "5000", foreign=True))
    stocks.append(stock(98, "4000", schemes=0, previous="4000"))

    found = consensus(MONTH, stocks)

    assert [p.ranked.stock.isin for p in found.picks] == [isin(i) for i in range(1, 26)]
    assert [p.ranked.rank for p in found.picks] == list(range(1, 26))
    assert len(found.ranked) == 30
    assert found.standing(f"US{99:09d}0") is None


def test_weights_sum_to_100_and_none_exceeds_the_cap() -> None:
    stocks = [stock(1, "1000"), stock(2, "1000")] + [stock(i, "100") for i in range(3, 26)]

    picks = consensus(MONTH, stocks).picks

    # Uncapped, the two big ones would take 1000 / 4300 each. Capped at 10%, the other 23 share
    # the remaining 80% equally: 3.478..., which rounds to nineteen 3.48s and four 3.47s.
    assert [p.uncapped_weight_pct for p in picks[:2]] == [D("23.26"), D("23.26")]
    assert [p.target_weight_pct for p in picks] == [D("10.00")] * 2 + [D("3.48")] * 19 + [
        D("3.47")
    ] * 4
    assert sum(p.target_weight_pct for p in picks) == D("100.00")


def test_ties_rank_by_isin_so_the_list_is_stable() -> None:
    stocks = [stock(i, "100") for i in (30, 4, 17, *range(40, 62))]

    ranked = consensus(MONTH, reversed(stocks)).ranked

    assert [r.stock.isin for r in ranked[:3]] == [isin(4), isin(17), isin(30)]


def test_previous_rank_comes_from_the_same_months_previous_totals() -> None:
    previous = {i: str(500 - i) for i in range(1, 31)}
    # Last month 26 sat between 20 and 21, so it has fallen off the list and 25 has come on.
    previous[26] = "480"
    stocks = [
        stock(i, str(1000 - i), previous=previous[i]) for i in range(1, 31) if i not in (3, 27)
    ]
    # Every fund sold this one, so it has no rank now but still took a place last month.
    stocks.append(stock(3, "0", schemes=0, previous="600"))
    # New this month: no fund held it last month.
    stocks.append(stock(27, "997.5", previous="0"))

    found = consensus(MONTH, stocks)

    assert found.standing(isin(3)) is None
    assert [(r.stock.isin, r.rank, r.previous_rank) for r in found.ranked[:4]] == [
        (isin(1), 1, 2),
        (isin(2), 2, 3),
        (isin(27), 3, None),
        (isin(4), 4, 4),
    ]
    assert [r.stock.isin for r in found.entered()] == [isin(27), isin(25)]
    assert [(r.stock.isin, r.rank, r.previous_rank) for r in found.left()] == [(isin(26), 26, 21)]


def test_a_pick_not_held_is_a_buy_in_whole_shares_rounded_down() -> None:
    # One holding worth 100,000 that no fund holds, so the budget is 100,000 and each pick's
    # 4% is 4,000: two shares at 1,500.
    advice = advise(consensus(MONTH, universe()), [held(90, 100, "1000")], closes("1500"))

    assert advice.budget.budget == D(100000)
    buy = by_isin(advice.actions)[isin(1)]
    assert buy == Buy(
        consensus(MONTH, universe()).picks[0], D(4000), Shares(2, Close(CLOSE_DAY, D(1500)))
    )
    assert isinstance(buy, Buy) and isinstance(buy.sizing, Shares)
    assert buy.sizing.amount == D(3000)


def test_a_pick_dearer_than_its_target_is_a_buy_below_one_share() -> None:
    advice = advise(consensus(MONTH, universe()), [held(90, 100, "1000")], closes("4000.01"))

    buy = by_isin(advice.actions)[isin(1)]
    assert isinstance(buy, Buy)
    assert buy.sizing == BelowOneShare(Close(CLOSE_DAY, D("4000.01")))


def test_a_pick_with_no_close_is_a_buy_with_its_target_and_no_price() -> None:
    advice = advise(consensus(MONTH, universe()), [held(90, 100, "1000")], {})

    buy = by_isin(advice.actions)[isin(1)]
    assert isinstance(buy, Buy)
    assert (buy.target_value, buy.sizing) == (D(4000), NoPrice())


def test_without_holdings_every_pick_is_a_buy_with_no_budget() -> None:
    advice = advise(consensus(MONTH, universe()), [], closes("100"))

    assert len(advice.actions) == 25
    assert all(
        isinstance(a, Buy) and a.sizing == NoBudget() and a.target_value is None
        for a in advice.actions
    )


def test_a_held_pick_inside_the_band_is_held() -> None:
    # Budget 100,000: pick 1 holds 4,500 (4.5%, against a 4% target, inside 1 point); pick 2
    # holds 95,500 and is far over its share.
    holdings = [held(1, 45, "100"), held(2, 955, "100")]

    actions = by_isin(advise(consensus(MONTH, universe()), holdings, closes("100")).actions)

    hold = actions[isin(1)]
    assert isinstance(hold, Hold)
    assert (hold.why, hold.current_weight_pct) == (HoldWhy.WITHIN_BAND, D("4.50"))


def test_a_held_pick_under_its_share_is_an_add_and_over_it_a_trim() -> None:
    # Budget 100,000. Pick 1 holds 1,000 (1%): 3 points short, 3,000 at 100 is 30 shares.
    # Pick 2 holds 99,000: 95 points over, 95,000 at 100 is 950 shares.
    holdings = [held(1, 10, "100"), held(2, 990, "100")]

    actions = by_isin(advise(consensus(MONTH, universe()), holdings, closes("100")).actions)

    add, trim = actions[isin(1)], actions[isin(2)]
    assert isinstance(add, Add) and isinstance(trim, Trim)
    assert (add.shares.count, add.current_weight_pct) == (30, D("1.00"))
    assert (trim.shares.count, trim.current_weight_pct) == (950, D("99.00"))


def test_a_gap_of_whole_shares_is_not_rounded_down_by_a_repeating_percentage() -> None:
    # Budget 3,000. Pick 1 holds 20, which is 0.666...% of it, against a 4% target of 120: the
    # gap is exactly 100, 10 shares at 10.
    holdings = [held(1, 2, "10"), held(2, 298, "10")]

    add = by_isin(advise(consensus(MONTH, universe()), holdings, closes("10")).actions)[isin(1)]

    assert isinstance(add, Add)
    assert add.shares.count == 10


def test_a_gap_under_one_share_is_held() -> None:
    # Pick 1 is one share at 2,500 of a 100,500 budget: 1.5 points, about 1,500, short of 4%,
    # which is less than one more share.
    holdings = [held(1, 1, "2500"), held(90, 98, "1000")]

    hold = by_isin(advise(consensus(MONTH, universe()), holdings, closes("2500")).actions)[isin(1)]

    assert isinstance(hold, Hold)
    assert hold.why is HoldWhy.UNDER_ONE_SHARE


def test_a_held_pick_with_no_close_is_held_and_left_out_of_the_budget() -> None:
    holdings = [held(1, 10, None), held(90, 100, "1000")]

    advice = advise(consensus(MONTH, universe()), holdings, {})

    hold = by_isin(advice.actions)[isin(1)]
    assert isinstance(hold, Hold)
    assert (hold.why, hold.current_weight_pct) == (HoldWhy.NO_PRICE, None)
    assert advice.budget.stock_value == D(100000)
    assert [h.isin for h in advice.budget.unpriced] == [isin(1)]


def test_a_holding_ranked_26_to_35_is_kept_and_its_value_is_outside_the_budget() -> None:
    holdings = [held(26, 10, "1000"), held(35, 10, "1000"), held(90, 100, "1000")]

    advice = advise(consensus(MONTH, universe()), holdings, closes("100"))

    actions = by_isin(advice.actions)
    assert isinstance(actions[isin(26)], Keep) and isinstance(actions[isin(35)], Keep)
    assert (advice.budget.stock_value, advice.budget.kept_value) == (D(120000), D(20000))
    assert advice.budget.budget == D(100000)


def test_a_holding_ranked_36_or_in_no_fund_is_a_sell_of_every_share() -> None:
    holdings = [held(36, 7, "1000"), held(90, 3, "1000")]

    actions = by_isin(advise(consensus(MONTH, universe()), holdings, closes("100")).actions)

    ranked_low, unheld = actions[isin(36)], actions[isin(90)]
    assert isinstance(ranked_low, Sell) and isinstance(unheld, Sell)
    assert ranked_low.standing is not None and ranked_low.standing.rank == 36
    assert unheld.standing is None
    assert (ranked_low.held.quantity, unheld.held.quantity) == (D(7), D(3))


def test_a_sell_carries_its_share_of_all_priced_stocks_kept_ones_included() -> None:
    holdings = [held(26, 10, "1000"), held(36, 3, "1000"), held(37, 5, None), held(1, 2, "1000")]

    actions = by_isin(advise(consensus(MONTH, universe()), holdings, closes("100")).actions)

    ranked_low, unpriced = actions[isin(36)], actions[isin(37)]
    assert isinstance(ranked_low, Sell) and isinstance(unpriced, Sell)
    # 3,000 of the 15,000 priced, the kept 10,000 included.
    assert ranked_low.current_weight_pct == D("20.00")
    assert unpriced.current_weight_pct is None


def test_actions_come_sells_first_then_trims_buys_adds_holds_and_kept() -> None:
    holdings = [
        held(1, 45, "100"),
        held(2, 10, "100"),
        held(3, 300, "100"),
        held(30, 10, "100"),
        held(90, 645, "100"),
    ]

    actions = advise(consensus(MONTH, universe()), holdings, closes("100")).actions

    kinds = [type(a).__name__ for a in actions]
    assert kinds == ["Sell", "Trim"] + ["Buy"] * 22 + ["Add", "Hold", "Keep"]


@pytest.mark.parametrize("changes", [(9, 9, 0, 0), (0, 0, 9, 9)])
def test_change_counts_never_change_an_action(changes: tuple[int, int, int, int]) -> None:
    plain = universe()
    counted = [replace(s, changes=Changes(*changes)) for s in plain]
    holdings = [held(1, 10, "100"), held(30, 10, "100"), held(40, 10, "100")]

    def kinds(stocks: list[Stock]) -> list[tuple[str, str]]:
        found = by_isin(advise(consensus(MONTH, stocks), holdings, closes("100")).actions)
        return sorted((key, type(action).__name__) for key, action in found.items())

    assert kinds(counted) == kinds(plain)


def test_buys_and_adds_balance_what_sells_and_trims_free_within_whole_shares() -> None:
    # No pick is held within its band, so every rupee of the budget is an order or rounding.
    holdings = [held(1, 10, "137"), held(2, 400, "137"), held(90, 333, "211")]
    advice = advise(consensus(MONTH, universe()), holdings, closes("173"))

    spent = freed = D(0)
    orders = 0
    for action in advice.actions:
        match action:
            case Buy(sizing=Shares() as shares) | Add(shares=shares):
                spent += shares.amount
                orders += 1
            case Trim(shares=shares):
                freed += shares.amount
                orders += 1
            case Sell(held=h):
                freed += h.value or D(0)
            case Hold():
                pytest.fail("the scenario has no hold")
    # Each order rounds down to whole shares, so it is off by less than one share's price.
    assert orders == 25
    assert abs(freed - spent) < 23 * D(173) + 2 * D(137)


# Money he says is waiting in Groww


def test_cash_he_states_is_counted_in_the_budget_and_raises_the_buys() -> None:
    # 100,000 of stock no fund holds and 50,000 of cash: each pick's 4% is 6,000, four shares at
    # 1,500 where the stock alone gives two.
    holdings = [held(90, 100, "1000")]

    without = advise(consensus(MONTH, universe()), holdings, closes("1500"))
    advice = advise(consensus(MONTH, universe()), holdings, closes("1500"), cash=D(50000))

    assert (advice.budget.stock_value, advice.budget.cash, advice.budget.budget) == (
        D(100000),
        D(50000),
        D(150000),
    )
    before, after = by_isin(without.actions)[isin(1)], by_isin(advice.actions)[isin(1)]
    assert isinstance(before, Buy) and isinstance(after, Buy)
    assert (before.sizing, after.sizing) == (
        Shares(2, Close(CLOSE_DAY, D(1500))),
        Shares(4, Close(CLOSE_DAY, D(1500))),
    )
    assert after.target_value == D(6000)


def test_cash_lowers_an_overweight_picks_share_from_a_trim_to_a_hold() -> None:
    # Pick 1 is 5,500 of 100,000: 1.5 points over its 4%. With 30,000 of cash it is 5,500 of
    # 130,000, 4.23%, inside the band.
    holdings = [held(1, 55, "100"), held(90, 945, "100")]

    trimmed = by_isin(advise(consensus(MONTH, universe()), holdings, closes("100")).actions)
    held_now = by_isin(
        advise(consensus(MONTH, universe()), holdings, closes("100"), cash=D(30000)).actions
    )

    assert isinstance(trimmed[isin(1)], Trim)
    hold = held_now[isin(1)]
    assert isinstance(hold, Hold)
    assert (hold.why, hold.current_weight_pct) == (HoldWhy.WITHIN_BAND, D("4.23"))


def test_an_aligned_book_with_a_little_cash_is_all_held() -> None:
    # Every pick at exactly 4% of 100,000. With 2,000 of cash each is 3.92% of 102,000, inside
    # the band, so the cash stays unspent.
    holdings = [held(i, 40, "100") for i in range(1, 26)]

    actions = advise(consensus(MONTH, universe()), holdings, closes("100"), cash=D(2000)).actions

    assert len(actions) == 25
    assert all(isinstance(a, Hold) and a.why is HoldWhy.WITHIN_BAND for a in actions)
    assert {a.current_weight_pct for a in actions if isinstance(a, Hold)} == {D("3.92")}


def test_cash_and_no_stocks_sizes_every_buy() -> None:
    advice = advise(consensus(MONTH, universe()), [], closes("100"), cash=D(100000))

    assert (advice.budget.stock_value, advice.budget.budget) == (D(0), D(100000))
    assert len(advice.actions) == 25
    assert all(
        isinstance(a, Buy) and a.sizing == Shares(40, Close(CLOSE_DAY, D(100)))
        for a in advice.actions
    )


def test_negative_cash_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        advise(consensus(MONTH, universe()), [held(90, 100, "1000")], closes("100"), cash=D(-1))
