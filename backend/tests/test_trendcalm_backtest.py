"""The Trend 20 record: whole shares and cash, charges, each tax set-off, a refund within
a year, a member that cannot be bought, and the statistics."""

import math
from array import array
from datetime import date, timedelta
from decimal import Decimal

from alphapulse.picks.charges import Side, charges
from alphapulse.trendcalm import backtest, rule
from alphapulse.trendcalm.backtest import Tax
from alphapulse.trendcalm.research import FINDINGS, Notes
from alphapulse.trendcalm.rule import Fixes, History, Member, Review

# ---------------------------------------------------------------- tax


def test_a_short_term_loss_this_year_sets_off_long_term_gains() -> None:
    tax = Tax(2025)
    tax.long = Decimal(300000)
    tax.short = Decimal(-100000)

    # 12.5% of (300000 - 100000 - 125000), with 4% cess.
    assert tax.due() == Decimal("9750.00")


def test_a_short_term_loss_brought_forward_sets_off_short_then_long_term_gains() -> None:
    tax = Tax(2024)
    tax.short = Decimal(-150000)
    tax.roll(2025)
    tax.short = Decimal(100000)
    tax.long = Decimal(200000)

    # 50000 of the loss is left for long-term gains: 12.5% of (150000 - 125000).
    assert tax.due() == Decimal("3250.00")


def test_a_long_term_loss_brought_forward_sets_off_only_long_term_gains() -> None:
    tax = Tax(2024)
    tax.long = Decimal(-100000)
    tax.roll(2025)
    tax.short = Decimal(50000)
    tax.long = Decimal(225000)

    assert tax.due() == Decimal("10400.00")


def test_a_loss_is_carried_eight_years_and_the_oldest_is_used_first() -> None:
    tax = Tax(2010)
    tax.short = Decimal(-1000)
    tax.roll(2011)
    tax.short = Decimal(-2000)
    tax.roll(2012)
    tax.short = Decimal(1500)
    tax.roll(2013)

    assert [(x.year, x.amount) for x in tax.carried] == [(2011, Decimal(1500))]
    for year in range(2014, 2020):
        tax.roll(year)
    assert [x.year for x in tax.carried] == [2011]
    tax.roll(2020)
    assert tax.carried == []


def test_a_later_loss_in_the_year_refunds_tax_settled_earlier() -> None:
    tax = Tax(2025)
    tax.short = Decimal(10000)
    assert tax.settle() == Decimal("2080.00")
    tax.short -= Decimal(4000)

    assert tax.settle() == Decimal("-832.00")
    assert tax.total == Decimal("1248.00")


# ---------------------------------------------------------------- the money walk


def sessions(n: int, start: date = date(2024, 1, 1)) -> list[date]:
    out: list[date] = []
    day = start
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def book(prices: dict[str, list[float]]) -> History:
    days = sessions(len(next(iter(prices.values()))))
    isins = tuple(sorted(prices))
    values = tuple(array("d", prices[k]) for k in isins)
    return History(tuple(days), isins, values, values, values, Fixes(0, 0, 0))


def at(found: History, position: int, members: list[str], entered: int | None = None) -> Review:
    day = found.days[position]
    return Review(
        found.days[position - 1],
        day,
        tuple(Member(k, found.days[entered or position], None) for k in members),
        (),
        (),
        100,
        100,
    )


def test_buys_are_whole_shares_of_a_twentieth_after_charges() -> None:
    found = book({"A": [100.0] * 10, "B": [333.0] * 10})

    walked = backtest.money(found, [at(found, 1, ["A", "B"])], cash=Decimal(20000))

    a = charges(Side.BUY, Decimal(1000)).total
    b = charges(Side.BUY, Decimal(999)).total
    assert walked.orders == 2
    assert walked.charges_before == a + b
    assert math.isclose(walked.values[0], float(Decimal(20000) - a - b))


def test_a_sale_and_its_short_term_tax_are_paid_from_cash() -> None:
    found = book({"A": [100.0, 100.0, 200.0, 200.0], "B": [50.0] * 4})

    walked = backtest.money(
        found, [at(found, 1, ["A"]), at(found, 2, ["B"])], cash=Decimal(2000), costs=False
    )

    # 1 share of A bought at 100 and sold at 200 inside a year: 20% of 100 with cess.
    assert walked.tax_before == Decimal("20.80")
    assert walked.sold == Decimal(2000) + 100 - Decimal("20.80")


def test_a_member_that_costs_more_than_the_cash_stays_unbought_until_a_later_review() -> None:
    found = book({"A": [50000.0, 50000.0, 900.0, 900.0, 900.0]})

    walked = backtest.money(
        found, [at(found, 1, ["A"]), at(found, 3, ["A"])], cash=Decimal(20000), costs=False
    )

    assert walked.orders == 1
    assert list(walked.values) == [20000.0] * 4
    assert walked.sold == Decimal(20000)


def test_the_final_sale_counts_its_charges_and_tax_apart() -> None:
    found = book({"A": [100.0, 100.0, 150.0]})

    walked = backtest.money(found, [at(found, 1, ["A"])], cash=Decimal(2000))

    assert walked.charges_total > walked.charges_before
    assert walked.tax_before == 0
    assert walked.tax_total > 0


def test_worst_fall_and_a_years_return() -> None:
    assert math.isclose(backtest.worst_fall([100, 120, 60, 130, 65]), -50.0)
    assert math.isclose(
        backtest.a_year(100, 121, date(2020, 1, 1), date(2022, 1, 1)), 10.0, abs_tol=0.01
    )
    assert rule.SLOTS == 20


def test_the_caveats_say_a_cleaned_crash_does_not_show() -> None:
    figures = {
        "month_pairs": [{"marked": "12.7"}, {"marked": "16.1"}],
        "starts": [{"years": 5, "count": 31, "ahead": 31}],
        "small": {"amount": "150000"},
        "fixes": {"ticks": 1, "actions": 2, "demergers": 3},
    }

    lines = backtest.caveats(figures, rule.TREND20)

    assert any("does not show in the record at all" in line for line in lines)
    assert not any("reads smaller" in line for line in lines)


FIGURES = {
    "month_pairs": [{"marked": "12.7"}, {"marked": "16.1"}],
    "starts": [{"years": 5, "count": 31, "ahead": 31}],
    "small": {"amount": "150000"},
    "fixes": {"ticks": 1, "actions": 2, "demergers": 3},
}


def test_trend_20s_caveats_are_the_ones_it_had_before_a_second_rule() -> None:
    lines = backtest.caveats(FIGURES, rule.TREND20)

    assert len(lines) == 15
    assert lines[1].startswith("Measured on 27 Nov 2026: a copy of NSE's Nifty200 Momentum 30")
    assert lines[7] == (
        "Nothing in the rule limits how far the book can fall. Selling when the market broke "
        "its trend, and stop-losses, were tested on 27 Nov 2026 and cost more than they saved."
    )
    assert not any("Midcap" in line or "midcap" in line for line in lines)


def test_the_midcap_rules_caveats_carry_what_the_research_found_about_it() -> None:
    lines = backtest.caveats(FIGURES, rule.MIDCAP20)

    for sentence in (
        "Today's survivors flatter this slice by about 5 to 6 points a year since 2012. Expect "
        "much less than the replay.",
        "Over six review dates its lead over a random 20 matched Trend 20's (about 10.7 against "
        "10.6 points a year). On the May and November dates it was smaller (7.5 against 10.2).",
        "In 2022-26 the replay beat a random 20 by about 10 points a year, but NSE's real midcap "
        "momentum index trailed its parent (13.9% against 14.4%). Trend 20 shows the same gap. "
        "Trust the recent replay least.",
        "Since 2012 the replay's worst fall was about 35% on these dates (about 50% on the worst "
        "timing). The record leaves out 2008: the same rule fell about 72% then, and the real "
        "Midcap 150 fell 73%.",
        "The record starts in May 2012, when this pool first held nearly 200 stocks (179 then, "
        "200 from May 2016).",
        "The record assumes this rule has your whole ₹1.25 lakh long-term allowance; you have "
        "one allowance across your Groww book.",
    ):
        assert sentence in lines
    # What was measured on Trend 20's own pool is not said of this one.
    assert not any("Nifty200 Momentum 30" in line or "stop-losses" in line for line in lines)
    assert lines[0].startswith("The record is a replay on stocks that are in the Nifty 500 today")
    assert any("does not show in the record at all" in line for line in lines)


def test_every_rule_has_its_findings_and_the_midcap_rules_notes_are_worded_as_agreed() -> None:
    assert set(FINDINGS) == set(rule.RULES)
    assert FINDINGS["trend20"].notes == Notes()
    assert FINDINGS["midcap20"].notes == Notes(
        pool="Ranks 101 to 300 by traded value among eligible stocks of today's Nifty 500. It "
        "picks by liquidity, not by NSE's midcap list, so it can hold a large company that "
        "trades little. About 8 of its 20 stocks are usually in Trend 20 too.",
        members="About 8 of its 20 stocks are usually in Trend 20 too; each rule counts your "
        "whole Groww book as its own.",
        record="Research replay from May 2012, May and November reviews, sold and taxed: 30.6% "
        "a year. A random 20 of the same stocks: 23.1%. The real Nifty Midcap 150: 17.7% "
        "(before tax). Trend 20 over the same years: 24.8%. The record on this page runs about "
        "2 points higher, because it ranks what each stock traded on the prices of the day, "
        "where the research used today's adjusted prices.",
        fall="Since 2012 the replay's worst fall was about 35% on these dates (about 50% on the "
        "worst timing). The record leaves out 2008: the same rule fell about 72% then, and the "
        "real Midcap 150 fell 73%.",
    )


def test_the_caveats_say_old_prices_are_adjusted_for_later_splits() -> None:
    figures = {
        "month_pairs": [{"marked": "12.7"}, {"marked": "16.1"}],
        "starts": [{"years": 5, "count": 31, "ahead": 31}],
        "small": {"amount": "150000"},
        "fixes": {"ticks": 1, "actions": 2, "demergers": 3},
    }

    lines = backtest.caveats(figures, rule.TREND20)

    assert any("adjusted for every later split and bonus" in line for line in lines)
    assert any("only a rough guide" in line for line in lines)


def test_the_month_end_points_are_rupees_worked_out_exactly() -> None:
    found = book({"A": [100.1, 100.1, 100.3, 100.7]})

    walked = backtest.money(
        found, [at(found, 1, ["A"])], cash=Decimal(2000), costs=False, points={2, 3}
    )

    # One twentieth of 2000 buys 0 shares at 100.1, so the book is cash plus 0 shares.
    assert walked.points == {2: Decimal(2000), 3: Decimal(2000)}
    bigger = backtest.money(
        found, [at(found, 1, ["A"])], cash=Decimal(200000), costs=False, points={3}
    )
    shares = int(Decimal(10000) // Decimal("100.1"))
    assert bigger.points == {
        3: Decimal(200000) - shares * Decimal("100.1") + shares * Decimal("100.7")
    }


def test_the_tax_year_rolls_before_the_final_sale() -> None:
    days = sessions(40, date(2024, 3, 1))
    april = next(k for k, d in enumerate(days) if d.month == 4)
    prices_a = [100.0] * 40
    prices_a[5] = 200.0
    prices_b = [100.0] * 40
    for k in range(april, 40):
        prices_b[k] = 50.0
    found = History(
        tuple(days),
        ("A", "B"),
        (array("d", prices_a), array("d", prices_b)),
        (array("d", prices_a), array("d", prices_b)),
        (array("d", prices_a), array("d", prices_b)),
        Fixes(0, 0, 0),
    )

    walked = backtest.money(
        found, [at(found, 1, ["A"]), at(found, 5, ["B"])], cash=Decimal(2000), costs=False
    )

    # March: 1 share of A sold 100 up, taxed short-term. April's loss on B is next year's, so
    # it cannot refund March's tax.
    assert walked.tax_before == Decimal("20.80")
    assert walked.tax_total == Decimal("20.80")


def test_the_matched_basket_holds_each_month_ends_universe_in_equal_parts() -> None:
    days = sessions(45, date(2024, 1, 1))
    ends = rule.month_ends(days)
    a = [100.0] * 45
    b = [100.0 + k for k in range(45)]
    found = History(
        tuple(days),
        ("A", "B"),
        (array("d", a), array("d", b)),
        (array("d", a), array("d", b)),
        (array("d", a), array("d", b)),
        Fixes(0, 0, 0),
    )

    def board(*isins: str) -> rule.Board:
        return rule.Board(
            len(isins),
            tuple(
                rule.Standing(rule.Measure(k, 100.0, 0.1, 0.1, 0.2, 1e6), 0.0, n)
                for n, k in enumerate(isins, 1)
            ),
        )

    values = backtest.basket(found, {ends[0]: board("A", "B"), ends[1]: board("B")}, ends[0] + 1)

    first = ends[0] + 1
    assert values[0] == 1.0
    k = ends[1] + 1
    level = (1.0 + b[k] / b[first]) / 2
    assert math.isclose(values[k - first], level)
    assert math.isclose(values[-1], level * b[-1] / b[k])


def test_a_held_stock_with_no_price_for_sixty_sessions_is_valued_at_nothing() -> None:
    prices = [100.0, 100.0] + [math.nan] * 70 + [100.0]
    close = array("d", prices)
    found = History(
        tuple(sessions(len(prices))),
        ("A",),
        (close,),
        (close,),
        (rule.carried(prices, rule.VALUE_CARRY),),
        Fixes(0, 0, 0),
    )

    walked = backtest.money(
        found, [at(found, 1, ["A"]), at(found, 70, [])], cash=Decimal(2000), costs=False
    )

    assert walked.values[0] == 2000.0
    assert walked.values[rule.VALUE_CARRY + 1] == 1900.0
    assert walked.sold == Decimal(1900)
    assert "valued at ₹0" in dict(rule.constants_text(rule.TREND20))["No price"]
