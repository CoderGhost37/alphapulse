"""The fund conviction rule: which stocks fund managers kept buying, and by how much."""

from dataclasses import replace
from decimal import Decimal

from alphapulse.models.enums import SchemeChangeStatus as S
from alphapulse.picks.conviction import (
    LIST_SIZE,
    MIN_AMCS,
    RULE,
    SchemeChange,
    Stock,
    Streak,
    Tally,
    conviction_buy,
    conviction_list,
    running,
    stock_schemes,
    streak,
)


def stock(i: int, foreign: bool = False) -> Stock:
    return Stock(f"INE{i:04d}A0101", f"Stock {i} Limited", "Banks", foreign)


def change(
    i: int,
    before: str | None,
    after: str | None,
    status: S = S.INCREASED,
    *,
    amc: str = "A",
    scheme: str | None = None,
    diversified: bool = True,
) -> SchemeChange:
    return SchemeChange(
        isin=stock(i).isin,
        category="Flexi Cap" if diversified else "Sectoral & Thematic",
        scheme=scheme or f"{amc} Fund",
        amc=f"{amc} Mutual Fund",
        diversified=diversified,
        status=status,
        previous_weight_pct=None if before is None else Decimal(before),
        weight_pct=None if after is None else Decimal(after),
        shares_change_pct=None if before is None or after is None else Decimal(10),
    )


def bought_by(i: int, *rises: str) -> list[SchemeChange]:
    """Stock `i` bought by one scheme of a different fund house per rise, each from 1%."""
    return [
        change(i, "1", str(Decimal(1) + Decimal(rise)), amc=f"House {n}")
        for n, rise in enumerate(rises)
    ]


STOCKS = {s.isin: s for s in (stock(i) for i in range(1, 40))}
TALLIES = {isin: Tally(holders=10, cut=1, first_bought=2) for isin in STOCKS}


def test_a_held_stock_bought_more_at_a_larger_share_is_a_conviction_buy_of_its_rise() -> None:
    buy = conviction_buy(change(1, "5.0000", "7.0000"))

    assert buy is not None and buy.rise_pct == Decimal(2)


def test_more_shares_at_a_flat_or_lower_share_or_any_other_status_is_no_conviction_buy() -> None:
    assert conviction_buy(change(1, "5.0000", "5.0000")) is None
    assert conviction_buy(change(1, "5.0000", "4.5000")) is None
    assert conviction_buy(change(1, None, "3.0000", S.ADDED)) is None
    assert conviction_buy(change(1, "5.0000", "6.0000", S.HELD)) is None
    assert conviction_buy(change(1, "5.0000", None, S.REMOVED)) is None


def test_a_stock_is_listed_only_when_three_fund_houses_bought_it() -> None:
    two_houses = [
        change(1, "1", "5", amc="A", scheme="A One"),
        change(1, "1", "5", amc="A", scheme="A Two"),
        change(1, "1", "5", amc="B"),
    ]
    abroad = Stock("US0000000010", "Abroad Inc", "IT", True)
    stocks = {**STOCKS, abroad.isin: abroad}
    foreign = [replace(c, isin=abroad.isin) for c in bought_by(3, "4", "4", "4")]
    tallies = {**TALLIES, abroad.isin: Tally(3, 0, 0)}

    found = conviction_list(
        stocks, [*two_houses, *foreign, *bought_by(2, "0.1", "0.1", "0.1")], tallies
    )

    assert [c.stock.isin for c in found] == [stock(2).isin]


def test_stocks_rank_by_points_added_then_by_buying_schemes() -> None:
    changes = [
        *bought_by(1, "1", "1", "1"),
        *bought_by(2, "4", "0.5", "0.5"),
        *bought_by(3, "1", "1", "0.5", "0.5"),
        *bought_by(4, "0.5", "0.5", "0.5"),
    ]

    found = conviction_list(STOCKS, changes, TALLIES)

    assert [(c.rank, c.stock.isin, c.rise_pct, len(c.buys)) for c in found] == [
        (1, stock(2).isin, Decimal(5), 3),
        (2, stock(3).isin, Decimal(3), 4),
        (3, stock(1).isin, Decimal(3), 3),
        (4, stock(4).isin, Decimal("1.5"), 3),
    ]


def test_the_list_stops_at_25() -> None:
    changes = [c for i in range(1, 31) for c in bought_by(i, "1", "1", str(i))]

    found = conviction_list(STOCKS, changes, TALLIES)

    assert len(found) == LIST_SIZE
    assert found[0].stock.isin == stock(30).isin


def test_a_listed_stock_shows_its_largest_buy_fund_houses_and_sectoral_buyers() -> None:
    changes = [
        change(1, "1.4900", "8.7800", amc="Quant", scheme="Quant Multi Cap Fund"),
        change(1, "2", "3", amc="B"),
        change(1, "2", "2.5", amc="C", diversified=False),
        change(1, "2", "2.5", amc="C", scheme="C Other"),
        change(1, "2", "1", amc="D"),
    ]

    (found,) = conviction_list(STOCKS, changes, {stock(1).isin: Tally(310, 40, 5)})

    assert (found.amcs, len(found.buys), found.sectoral_buys, found.tally) == (
        3,
        4,
        1,
        Tally(310, 40, 5),
    )
    assert found.largest.change.scheme == "Quant Multi Cap Fund"
    assert found.largest.rise_pct == Decimal("7.2900")
    assert found.rise_pct == Decimal("9.2900")


def test_a_stock_lists_its_conviction_buys_first_by_rise_then_the_rest_by_status() -> None:
    changes = [
        change(1, "2", None, S.REMOVED, amc="Gone"),
        change(1, "2", "2.5", amc="Small"),
        change(1, None, "3", S.ADDED, amc="New"),
        change(1, "2", "1.9", amc="Thin"),
        change(1, "1", "6", amc="Big"),
        change(1, "2", "2", S.HELD, amc="Still"),
        change(1, "3", "2", S.REDUCED, amc="Cut"),
    ]

    found = stock_schemes(changes, ())

    assert [(line.change.amc, line.buy is not None) for line in found] == [
        ("Big Mutual Fund", True),
        ("Small Mutual Fund", True),
        ("Thin Mutual Fund", False),
        ("New Mutual Fund", False),
        ("Still Mutual Fund", False),
        ("Cut Mutual Fund", False),
        ("Gone Mutual Fund", False),
    ]
    assert [line.change.weight_change_pct for line in found][:3] == [
        Decimal(5),
        Decimal("0.5"),
        Decimal("-0.1"),
    ]


def test_a_stock_cut_to_a_zero_weight_sorts_last_of_its_status() -> None:
    changes = [
        change(1, "2.6100", "0.0000", S.REDUCED, amc="Zero"),
        change(1, "3.0000", "1.0000", S.REDUCED, amc="Cut"),
        change(1, "1.0000", "0.5000", S.REDUCED, amc="Trim"),
    ]

    found = stock_schemes(changes, ())

    assert [line.change.amc for line in found] == [
        "Cut Mutual Fund",
        "Trim Mutual Fund",
        "Zero Mutual Fund",
    ]


def test_a_run_of_conviction_buys_ended_by_another_change_is_exact() -> None:
    earlier = [change(1, "1", "2"), change(1, "0.5", "1"), change(1, "3", "1", S.REDUCED)]

    assert streak(earlier) == Streak(3, may_be_longer=False)


def test_a_first_buy_or_more_shares_at_a_lower_share_the_month_before_ends_a_run_exactly() -> None:
    assert streak([change(1, None, "1", S.ADDED)]) == Streak(1, may_be_longer=False)
    assert streak([change(1, "2", "1.5")]) == Streak(1, may_be_longer=False)
    assert streak([change(1, "1", "2"), change(1, "1", "1", S.HELD)]) == Streak(2, False)


def test_a_month_the_scheme_was_not_compared_leaves_the_run_at_least_as_long() -> None:
    assert streak([None]) == Streak(1, may_be_longer=True)
    assert streak([change(1, "1", "2"), None, change(1, "1", "2")]) == Streak(2, True)


def test_a_run_back_to_the_oldest_stored_month_may_be_longer() -> None:
    assert streak([]) == Streak(1, may_be_longer=True)
    assert streak([change(1, "1", "2"), change(1, "0.5", "1")]) == Streak(3, True)


def by_key(*changes: SchemeChange) -> dict[tuple[str, str, str], SchemeChange]:
    return {c.key: c for c in changes}


def test_a_listed_stock_counts_its_schemes_that_also_bought_the_month_before() -> None:
    (listed,) = conviction_list(STOCKS, bought_by(1, "1", "1", "1", "1"), TALLIES)
    september = by_key(
        change(1, "1", "1.5", amc="House 0"),
        change(1, "1", "1.5", amc="House 1"),
        change(1, "1", "0.5", S.REDUCED, amc="House 2"),
    )
    august = by_key(change(1, "1", "1.5", amc="House 1"))

    found = running(listed, [september, august])

    assert {b.buy.change.amc: b.streak for b in found.buys} == {
        "House 0 Mutual Fund": Streak(2, may_be_longer=True),
        "House 1 Mutual Fund": Streak(3, may_be_longer=True),
        "House 2 Mutual Fund": Streak(1, may_be_longer=False),
        "House 3 Mutual Fund": Streak(1, may_be_longer=True),
    }
    assert len(found.repeat_buyers) == 2
    assert found.longest == Streak(3, may_be_longer=True)


def test_the_longest_run_says_at_least_when_an_equal_run_may_be_longer() -> None:
    (listed,) = conviction_list(STOCKS, bought_by(1, "1", "1", "1"), TALLIES)
    september = by_key(*bought_by(1, "1", "1"))
    august = by_key(change(1, "1", "1", S.HELD, amc="House 0"))

    found = running(listed, [september, august])

    assert found.longest == Streak(2, may_be_longer=True)


def test_a_stock_no_scheme_bought_the_month_before_has_no_repeat_buyers() -> None:
    (listed,) = conviction_list(STOCKS, bought_by(1, "1", "1", "1"), TALLIES)

    found = running(listed, [])

    assert found.repeat_buyers == ()
    assert found.longest is None


def test_a_stock_shows_a_streak_for_each_conviction_buy_and_none_for_the_rest() -> None:
    changes = [change(1, "1", "2", amc="Again"), change(1, "3", "2", S.REDUCED, amc="Cut")]
    september = by_key(change(1, "1", "1.5", amc="Again"), change(1, "2", "3", amc="Cut"))

    found = stock_schemes(changes, [september])

    assert [(line.change.amc, line.buy and line.buy.streak) for line in found] == [
        ("Again Mutual Fund", Streak(2, may_be_longer=True)),
        ("Cut Mutual Fund", None),
    ]


def test_the_rule_names_its_thresholds() -> None:
    text = " ".join(RULE)
    assert f"{MIN_AMCS} or more fund houses" in text
    assert f"first {LIST_SIZE}" in text
    assert '"At least" means' in text
