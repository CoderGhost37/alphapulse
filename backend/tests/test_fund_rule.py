"""The fund rule's pure functions: the index registry, history tests, lists, verdicts and timing."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from alphapulse.funds.advice import rule
from alphapulse.funds.advice.read import month_ends
from alphapulse.funds.advice.rule import (
    Fund,
    FundReason,
    FundVerdict,
    Held,
    History,
    Judged,
    SaleFacts,
    TrackedIndex,
    WaitFor,
    WhenKind,
    Why,
)
from alphapulse.funds.categories import SebiCategory
from alphapulse.models.enums import FundBucket, SchemePlan, SchemeTaxClass

C = SebiCategory
B = FundBucket
D = Decimal
AS_OF = date(2026, 11, 30)
ENDS = month_ends(AS_OF)
TODAY = date(2026, 12, 7)


def growing(months: int, rate: str = "0.005", start: str = "10") -> list[Decimal]:
    """`months` + 1 NAVs, each `rate` above the one before."""
    step = 1 + D(rate)
    navs = [D(start)]
    for _ in range(months):
        navs.append(navs[-1] * step)
    return navs


def history(navs: Sequence[Decimal | None], first: date | None = None) -> History:
    """The NAVs at the latest month ends, nothing before them."""
    padded = [None] * (len(ENDS) - len(navs)) + list(navs)
    start = ENDS[len(ENDS) - len(navs)]
    return History(ENDS, tuple(padded), first if first is not None else start)


_ids = iter(range(1, 10_000))


def fund(
    name: str,
    category: SebiCategory | None,
    navs: Sequence[Decimal | None],
    ter: str | None = "0.20",
    *,
    plan: SchemePlan = SchemePlan.DIRECT,
    option: str | None = "Growth",
    tax_class: SchemeTaxClass | None = None,
    first: date | None = None,
) -> Fund:
    scheme_id = next(_ids)
    return Fund(
        scheme_id=scheme_id,
        amfi_code=100_000 + scheme_id,
        name=name,
        amc="Test AMC",
        plan=plan,
        option=option,
        category=category,
        history=history(navs, first),
        ter_pct=None if ter is None else D(ter),
        tax_class=tax_class,
    )


def held(
    f: Fund,
    bucket: FundBucket = B.LONG,
    years: str | None = "10",
    value: str = "100000",
    **extra: object,
) -> Held:
    return Held(
        account_id=1,
        fund=f,
        bucket=bucket,
        years_left=None if years is None else D(years),
        value=D(value),
        **extra,  # type: ignore[arg-type]
    )


class TestIndexRegistry:
    @pytest.mark.parametrize(
        ("name", "index"),
        [
            ("Navi Nifty 50 Index Fund", TrackedIndex.NIFTY_50),
            ("Nippon India Index Fund - Nifty 50 Plan", TrackedIndex.NIFTY_50),
            ("HDFC NIFTY 100 Index Fund", TrackedIndex.NIFTY_100),
            ("Motilal Oswal Nifty 500 Index Fund", TrackedIndex.NIFTY_500),
            ("Tata Nifty Midcap 150 Index Fund", TrackedIndex.NIFTY_MIDCAP_150),
            (
                "HDFC NIFTY Midcap150 Index Fund - Direct Plan - Growth",
                TrackedIndex.NIFTY_MIDCAP_150,
            ),
            (
                "UTI Nifty 50 Index Fund - Direct Plan - Payout of Income Distribution cum "
                "Capital Withdrawal (IDCW)",
                TrackedIndex.NIFTY_50,
            ),
            ("Axis Nifty50 Equal Weight Index Fund", None),
            ("HDFC NIFTY 100 Equal Weight Index Fund", None),
            ("Kotak Nifty 500 Momentum 50 Index Fund", None),
            ("Axis Nifty500 Value 50 Index Fund", None),
            ("Tata Nifty Midcap 150 Momentum 50 Index Fund", None),
            ("SBI Nifty100 Low Volatility 30 Index Fund", None),
            ("ICICI Prudential Nifty50 Value 20 Index Fund", None),
            ("UTI Nifty Next 50 Index Fund", None),
            ("360 ONE ELSS Tax Saver Nifty 50 Index Fund", None),
            ("HDFC NIFTY500 Multicap 50:25:25 Index Fund", None),
            ("Motilal Oswal Nifty Midcap150 Plus 8-13 yr G-Sec 70:30 Index Fund", None),
            ("SBI Nifty Index Fund", None),
        ],
    )
    def test_an_index_stands_alone_in_the_name(self, name: str, index: TrackedIndex | None) -> None:
        assert rule.tracked_index(name, C.INDEX_FUND) is index

    def test_only_an_index_fund_is_placed(self) -> None:
        assert rule.tracked_index("Nippon India ETF Nifty 50 BeES", C.ETF) is None
        assert rule.tracked_index("Nifty 50 Index Fund", C.LARGE_CAP) is None
        assert rule.tracked_index("Nifty 50 Index Fund", None) is None


class TestHistory:
    def test_whole_months_count_the_unbroken_run_to_the_latest(self) -> None:
        navs: list[Decimal | None] = list(growing(40))
        navs[10] = None
        h = history(navs)
        assert h.whole_months() == 29
        assert h.live

    def test_a_hole_is_told_apart_from_a_young_fund(self) -> None:
        navs: list[Decimal | None] = list(growing(40))
        navs[10] = None
        assert history(navs).gap(36) is Why.NAV_HOLES
        assert history(growing(20)).gap(36) is Why.SHORT_HISTORY
        assert history(growing(36)).gap(36) is None

    def test_a_fund_older_than_its_stored_months_has_holes(self) -> None:
        h = history(growing(20), first=date(2015, 1, 1))
        assert h.gap(36) is Why.NAV_HOLES

    def test_returns_and_the_worst_year(self) -> None:
        navs = growing(24)
        navs[12] = navs[0] * D("0.9")
        h = history(navs)
        assert h.change(12) == navs[-1] / navs[-13] - 1
        assert h.losing_months(24) == 1
        worst = h.worst_12_months()
        assert worst is not None and worst < 0
        assert h.cagr(3) is None
        assert history(growing(36)).cagr(3) is not None

    def test_a_nav_unchanged_for_three_month_ends_is_flat(self) -> None:
        assert history([*growing(10), D(12), D(12), D(12)]).flat()
        assert not history([*growing(10), D(12), D(12)]).flat()


class TestShortlists:
    def test_safe_roles_rank_by_last_year_among_funds_that_pass(self) -> None:
        best = fund("Best Liquid Fund", C.LIQUID, growing(60, "0.0060"), "0.10")
        good = fund("Good Liquid Fund", C.LIQUID, growing(60, "0.0055"), "0.12")
        dear = fund("Dear Liquid Fund", C.LIQUID, growing(60, "0.0070"), "0.40")
        dip = list(growing(60, "0.0065"))
        dip[-5] = dip[-6] * D("0.999")
        lost = fund("Lost Liquid Fund", C.LIQUID, dip, "0.10")
        young = fund("Young Liquid Fund", C.LIQUID, growing(20), "0.20")
        junk = fund("Unclaimed Redemption Liquid Plan", C.LIQUID, growing(60), "0.05")
        flat = fund("Flat Liquid Fund", C.LIQUID, [*growing(57), D(20), D(20), D(20)], "0.05")
        regular = fund(
            "Regular Liquid Fund", C.LIQUID, growing(60), "0.05", plan=SchemePlan.REGULAR
        )
        idcw = fund("IDCW Liquid Fund", C.LIQUID, growing(60), "0.05", option="IDCW")
        no_ter = fund("No TER Liquid Fund", C.LIQUID, growing(60), None)
        funds = [best, good, dear, lost, young, junk, flat, regular, idcw, no_ter]

        found = rule.role_list(rule.ROLES["liquid"], funds)

        assert [row.fund.name for row in found.passed] == ["Best Liquid Fund", "Good Liquid Fund"]
        assert found.candidates == 8
        assert found.left_out == {
            Why.TER_ABOVE_MEDIAN: 1,
            Why.LOST_A_MONTH: 1,
            Why.SHORT_HISTORY: 1,
            Why.JUNK_NAME: 1,
            Why.FLAT_NAV: 1,
            Why.NO_TER: 1,
        }
        assert found.withheld == 2
        # The median leaves out junk, flat, regular and payout plans: 0.10, 0.10, 0.12, 0.20, 0.40.
        assert found.median_ter_pct == D("0.12")

    def test_arbitrage_waits_for_an_equity_tax_class(self) -> None:
        settled = fund(
            "Settled Arbitrage Fund",
            C.ARBITRAGE,
            growing(40),
            "0.30",
            tax_class=SchemeTaxClass.EQUITY_ORIENTED_FUND,
        )
        open_ = fund(
            "Open Arbitrage Fund",
            C.ARBITRAGE,
            growing(40, "0.006"),
            "0.30",
            tax_class=SchemeTaxClass.NEEDS_REVIEW,
        )
        found = rule.role_list(rule.ROLES["arbitrage"], [settled, open_])
        assert [row.fund.name for row in found.passed] == ["Settled Arbitrage Fund"]
        assert [row.fund.name for row in found.awaiting_tax_class] == ["Open Arbitrage Fund"]
        assert found.left_out == {Why.TAX_CLASS: 1}

    def test_index_roles_take_the_same_index_cheapest_first(self) -> None:
        cheap = fund("Cheap Nifty 50 Index Fund", C.INDEX_FUND, growing(14), "0.10")
        dear = fund("Dear Nifty 50 Index Fund", C.INDEX_FUND, growing(14, "0.007"), "0.35")
        young = fund("Young Nifty 50 Index Fund", C.INDEX_FUND, growing(8), "0.05")
        equal = fund("Nifty 50 Equal Weight Index Fund", C.INDEX_FUND, growing(14), "0.01")
        found = rule.role_list(rule.ROLES["nifty_50"], [cheap, dear, young, equal])
        assert [row.fund.name for row in found.passed] == [cheap.name, dear.name]
        assert found.left_out == {Why.SHORT_HISTORY: 1}

    def test_active_equity_needs_five_years_and_ranks_by_cost(self) -> None:
        a = fund("A Small Cap Fund", C.SMALL_CAP, growing(60, "0.001"), "0.50")
        b = fund("B Small Cap Fund", C.SMALL_CAP, growing(60, "0.020"), "0.70")
        c = fund("C Small Cap Fund", C.SMALL_CAP, growing(60, "0.030"), "1.10")
        young = fund("Young Small Cap Fund", C.SMALL_CAP, growing(40), "0.90")
        found = rule.role_list(rule.ROLES["small_cap"], [a, b, c, young])
        assert [row.fund.name for row in found.passed] == [a.name, b.name]
        assert found.left_out == {Why.TER_ABOVE_MEDIAN: 1, Why.SHORT_HISTORY: 1}
        assert found.passed[0].cagr_5y is not None


class TestGoals:
    def test_horizons_stay_in_their_goal(self) -> None:
        assert rule.horizon_problem(B.SHORT, D(2)) is None
        assert rule.horizon_problem(B.SHORT, D(3)) is not None
        assert rule.horizon_problem(B.MEDIUM, D(3)) is None
        assert rule.horizon_problem(B.LONG, D(6)) is not None
        assert rule.horizon_problem(B.EMERGENCY, D(1)) is not None
        assert rule.horizon_problem(B.EMERGENCY, None) is None

    def test_the_medium_equity_band_follows_years_left(self) -> None:
        assert rule.medium_equity_band(D(4)) == (D(30), D(40))
        assert rule.medium_equity_band(D(5)) == (D(50), D(60))
        assert rule.medium_equity_band(D(8)) is None

    def test_a_held_scheme_defaults_to_a_goal_by_category(self) -> None:
        assert rule.default_bucket(C.LIQUID) is B.EMERGENCY
        assert rule.default_bucket(C.ARBITRAGE) is B.SHORT
        assert rule.default_bucket(C.CORPORATE_BOND) is B.MEDIUM
        assert rule.default_bucket(C.FLEXI_CAP) is B.LONG
        assert rule.default_bucket(None) is B.LONG


def _lists(funds: Sequence[Fund]) -> dict[str, rule.RoleList]:
    return rule.role_lists(funds)


class TestVerdicts:
    def test_an_unmapped_or_unpriced_fund_is_withheld(self) -> None:
        unmapped = fund("Old Growth Fund", None, growing(60))
        dead = fund("Dead Flexi Cap Fund", C.FLEXI_CAP, [*growing(40), None])
        assert rule.judge(held(unmapped), [], {}).reason is FundReason.UNMAPPED_CATEGORY
        assert rule.judge(held(dead), [], {}).reason is FundReason.NO_NAV

    def test_sectoral_and_credit_risk_are_misfits(self) -> None:
        sector = fund("Banking Fund", C.SECTORAL_THEMATIC, growing(60))
        credit = fund("Credit Risk Fund", C.CREDIT_RISK, growing(60))
        assert rule.judge(held(sector), [], {}) == Judged(
            FundVerdict.EXIT_MISFIT, FundReason.SECTORAL_THEMATIC
        )
        assert rule.judge(held(credit), [], {}).verdict is FundVerdict.EXIT_MISFIT

    def test_equity_with_under_three_years_left_is_a_misfit(self) -> None:
        f = fund("Flexi Cap Fund", C.FLEXI_CAP, growing(60))
        found = rule.judge(held(f, B.SHORT, "2"), [], {})
        assert found.verdict is FundVerdict.EXIT_MISFIT
        assert found.reason is FundReason.EQUITY_TOO_SOON
        assert rule.judge(held(f, B.EMERGENCY, None), [], {}).verdict is FundVerdict.EXIT_MISFIT

    def test_a_regular_plan_switches_to_its_direct_twin(self) -> None:
        reg = fund(
            "Some Corporate Bond Fund", C.CORPORATE_BOND, growing(60), plan=SchemePlan.REGULAR
        )
        twin = fund("Some Corporate Bond Fund", C.CORPORATE_BOND, growing(60))
        found = rule.judge(
            held(reg, B.MEDIUM, "5", direct_twin=twin, regular_less_direct_pct=D("0.45")), [], {}
        )
        assert found.verdict is FundVerdict.SWITCH_TO_DIRECT
        assert found.peer is twin
        assert found.ter_gap_pct == D("0.45")
        # Credit quality is not stored, so the switch says the fund itself is not judged.
        assert found.also is FundReason.CREDIT_NOT_STORED

    def test_credit_exposed_debt_is_withheld(self) -> None:
        f = fund("Some Corporate Bond Fund", C.CORPORATE_BOND, growing(60))
        assert rule.judge(held(f, B.MEDIUM, "5"), [], {}).reason is FundReason.CREDIT_NOT_STORED

    def test_an_index_fund_dearer_than_its_cheapest_peer_is_replaced(self) -> None:
        cheap = fund("Cheap Nifty 50 Index Fund", C.INDEX_FUND, growing(14), "0.10")
        near = fund("Near Nifty 50 Index Fund", C.INDEX_FUND, growing(14), "0.25")
        dear = fund("Dear Nifty 50 Index Fund", C.INDEX_FUND, growing(14), "0.30")
        pool = [cheap, near, dear]
        lists = _lists(pool)
        replaced = rule.judge(held(dear), pool, lists)
        assert replaced.verdict is FundVerdict.REPLACE_CHEAPER
        assert replaced.peer is cheap
        assert replaced.ter_gap_pct == D("0.20")
        kept = rule.judge(held(near), pool, lists)
        assert kept.verdict is FundVerdict.KEEP and kept.reason is FundReason.INDEX_CHEAP_ENOUGH

    def test_an_unrecognised_index_fund_is_no_ones_peer(self) -> None:
        f = fund("Nifty 50 Equal Weight Index Fund", C.INDEX_FUND, growing(14))
        assert rule.judge(held(f), [f], _lists([f])).reason is FundReason.INDEX_UNKNOWN

    def test_debt_in_the_bottom_quartile_on_both_years_is_replaced(self) -> None:
        peers = [
            fund(f"Peer {i} Money Market Fund", C.MONEY_MARKET, growing(40, f"0.00{50 + i}"))
            for i in range(8)
        ]
        laggard = fund("Laggard Money Market Fund", C.MONEY_MARKET, growing(40, "0.0040"))
        pool = [*peers, laggard]
        found = rule.judge(held(laggard, B.SHORT, "2"), pool, {})
        assert found.verdict is FundVerdict.REPLACE_CHEAPER
        assert found.reason is FundReason.DEBT_BOTTOM_QUARTILE
        top = rule.judge(held(peers[-1], B.SHORT, "2"), pool, {})
        assert top.reason is FundReason.DEBT_RANK_FINE

    def test_debt_quartiles_need_eight_peers_and_three_years(self) -> None:
        few = [fund(f"P{i} Liquid Fund", C.LIQUID, growing(40)) for i in range(4)]
        assert rule.judge(held(few[0], B.EMERGENCY), few, {}).reason is FundReason.FEW_PEERS
        young = fund("Young Liquid Fund", C.LIQUID, growing(20))
        assert rule.judge(held(young, B.EMERGENCY), [young], {}).reason is FundReason.SHORT_HISTORY

    def test_active_equity_is_never_sold_for_lagging(self) -> None:
        f = fund("Lagging Flexi Cap Fund", C.FLEXI_CAP, growing(60, "-0.01"))
        assert rule.judge(held(f), [f], {}) == Judged(FundVerdict.KEEP, FundReason.ACTIVE_EQUITY)
        elss = fund("Tax Saver Fund", C.ELSS, growing(60))
        assert rule.judge(held(elss), [], {}).reason is FundReason.ELSS_NO_NEW_MONEY

    def test_the_dearer_of_two_kept_funds_in_a_goal_stops_new_money(self) -> None:
        a = fund("A Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.60")
        b = fund("B Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.80")
        other_goal = fund("C Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.90")
        found = rule.judge_all(
            [held(b), held(a), held(other_goal, B.MEDIUM, "5")], [a, b, other_goal], {}
        )
        assert found[0].verdict is FundVerdict.CONSOLIDATE and found[0].peer is a
        assert found[1].verdict is FundVerdict.KEEP
        assert found[2].verdict is FundVerdict.KEEP


def facts(**changes: object) -> SaleFacts:
    base = SaleFacts(
        tax_now=D(1000),
        load_now=D(0),
        unlocks_on=None,
        long_term_on=None,
        load_changes_on=None,
        equity_taxed=True,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


class TestWhen:
    f = fund("Some Fund", C.FLEXI_CAP, growing(60))
    switch = Judged(FundVerdict.SWITCH_TO_DIRECT, FundReason.REGULAR_PLAN, ter_gap_pct=D("0.50"))

    def test_only_a_sale_has_a_when(self) -> None:
        keep = Judged(FundVerdict.KEEP, FundReason.ACTIVE_EQUITY)
        consolidate = Judged(FundVerdict.CONSOLIDATE, FundReason.SAME_CATEGORY)
        assert rule.when(keep, held(self.f), facts(), TODAY, D(10)).kind is WhenKind.NOTHING
        stop = rule.when(consolidate, held(self.f), facts(), TODAY, D(10))
        assert stop.kind is WhenKind.STOP_NEW_MONEY

    def test_a_lock_or_a_tier_waits_for_the_latest_day(self) -> None:
        found = rule.when(
            self.switch,
            held(self.f),
            facts(unlocks_on=date(2027, 3, 1), load_changes_on=date(2027, 1, 10)),
            TODAY,
            D(10),
        )
        assert found.kind is WhenKind.AFTER
        assert found.on == date(2027, 3, 1)
        assert found.wait_for == (WaitFor.LOCK, WaitFor.EXIT_LOAD)

    def test_a_misfit_goes_now_and_a_tax_free_sale_goes_now(self) -> None:
        misfit = Judged(FundVerdict.EXIT_MISFIT, FundReason.SECTORAL_THEMATIC)
        assert rule.when(misfit, held(self.f), facts(), TODAY, D(10)).kind is WhenKind.NOW
        free = rule.when(self.switch, held(self.f), facts(tax_now=D(0)), TODAY, D(10))
        assert free.kind is WhenKind.NOW

    def test_unknown_tax_is_said(self) -> None:
        found = rule.when(self.switch, held(self.f), facts(tax_now=None), TODAY, D(10))
        assert found.kind is WhenKind.TAX_UNKNOWN

    def test_a_switch_goes_now_when_staying_costs_more_than_the_tax(self) -> None:
        # 1,00,000 x 0.50% x 10 years = 5,000 against 1,000 of tax.
        found = rule.when(self.switch, held(self.f), facts(), TODAY, D(10))
        assert found.kind is WhenKind.NOW
        assert found.cost_of_staying == D(5000)

    def test_otherwise_equity_waits_for_next_years_allowance(self) -> None:
        found = rule.when(self.switch, held(self.f), facts(tax_now=D(9000)), TODAY, D(10))
        assert found.kind is WhenKind.NEXT_ALLOWANCE
        assert found.on == date(2027, 4, 1)
        dearer = Judged(FundVerdict.REPLACE_CHEAPER, FundReason.INDEX_DEARER, ter_gap_pct=D("0.50"))
        index_move = rule.when(dearer, held(self.f), facts(), TODAY, D(10))
        assert index_move.kind is WhenKind.NEXT_ALLOWANCE

    def test_slab_taxed_debt_goes_now(self) -> None:
        bottom = Judged(FundVerdict.REPLACE_CHEAPER, FundReason.DEBT_BOTTOM_QUARTILE)
        found = rule.when(bottom, held(self.f), facts(equity_taxed=False), TODAY, D(2))
        assert found.kind is WhenKind.NOW

    def test_other_debt_stops_new_money(self) -> None:
        found = rule.when(
            self.switch, held(self.f), facts(tax_now=D(9000), equity_taxed=False), TODAY, D(10)
        )
        assert found.kind is WhenKind.STOP_NEW_MONEY

    def test_the_next_allowance_is_the_next_first_of_april(self) -> None:
        assert rule.next_allowance(date(2027, 3, 31)) == date(2027, 4, 1)
        assert rule.next_allowance(date(2027, 4, 1)) == date(2028, 4, 1)
