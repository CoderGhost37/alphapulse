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
    Leg,
    SaleLot,
    SalePlan,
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

    def test_a_fund_missing_its_latest_nav_is_counted_as_waiting_for_data(self) -> None:
        live = fund("Live Liquid Fund", C.LIQUID, growing(60), "0.10")
        late = fund("Late Liquid Fund", C.LIQUID, [*growing(59), None], "0.10")
        dead = fund("Dead Liquid Fund", C.LIQUID, [*growing(50), *[None] * 10], "0.10")
        found = rule.role_list(rule.ROLES["liquid"], [live, late, dead])
        assert [row.fund.name for row in found.passed] == ["Live Liquid Fund"]
        # A fund wound up long ago is no candidate; one whose latest NAV is late waits for data.
        assert found.candidates == 2
        assert found.left_out == {Why.NO_RECENT_NAV: 1}
        assert found.withheld == 1

    @pytest.mark.parametrize(
        "name",
        [
            "Franklin India Low Duration Fund (No. of Segregated Portfolios-2)",
            "UTI - Bond Fund ( Segregated - 17022020 )",
            "Some Fund - Segregated Portfolio",
            "Some Fund Segregated Portfolio 1",
        ],
    )
    def test_any_segregated_name_is_junk(self, name: str) -> None:
        assert rule.JUNK_NAME.search(name)
        assert fund(name, C.LIQUID, growing(60)).junk

    def test_an_unclaimed_plan_named_only_in_its_option_is_junk(self) -> None:
        f = fund("Some Overnight Fund", C.OVERNIGHT, growing(60), option="Unclaimed Redemption")
        assert f.junk
        assert rule.why_not(rule.ROLES["overnight"], f, D("0.20")) is Why.JUNK_NAME

    @pytest.mark.parametrize(
        ("option", "name", "growth"),
        [
            ("Growth", "Some Fund", True),
            ("Growth Option", "Some Fund", True),
            ("Cumulative", "Some Fund", True),
            ("IDCW", "Some Fund - Growth", False),
            ("Bonus Option", "Some Fund", False),
            ("Unclaimed IDCW - Growth Plan", "Some Fund", False),
            ("Quarterly Option", "Some Fund", False),
            (None, "Tata Nifty 50 Index Fund", False),
            (None, "Some Fund - Direct Plan - Growth", True),
            (None, "Some Fund - Direct Plan - IDCW", False),
            (None, "Some Dividend Yield Fund - Growth", True),
            ("", "Some Fund - Growth", True),
        ],
    )
    def test_a_growth_plan_needs_positive_evidence(
        self, option: str | None, name: str, growth: bool
    ) -> None:
        assert rule.growth_option(option, name) is growth

    def test_a_plan_with_no_stated_option_is_no_candidate(self) -> None:
        unknown = fund("Mystery Liquid Fund", C.LIQUID, growing(60), option=None)
        assert rule.candidates(rule.ROLES["liquid"], [unknown]) == []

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

    def test_a_long_horizon_stops_at_the_columns_sixty_years(self) -> None:
        assert rule.horizon_problem(B.LONG, D(60)) is None
        assert rule.horizon_problem(B.LONG, D("60.5")) is not None

    def test_years_left_count_down_from_the_day_the_horizon_was_set(self) -> None:
        assert rule.years_left(D(5), date(2026, 12, 7), TODAY) == D("5.0")
        # 730 days of 365.25: unrounded, and shown to one place rounded down.
        assert rule.years_left(D(5), date(2024, 12, 7), TODAY) == D(5) - D(730) / D("365.25")
        assert rule.years_left(D(3), date(2026, 11, 27), TODAY) == D(3) - D(10) / D("365.25")
        assert rule.shown_years(D("2.97")) == D("2.9")
        assert rule.years_left(D(2), date(2020, 1, 1), TODAY) == D(0)
        # An assumed horizon has no day set, so it does not count down.
        assert rule.years_left(D(10), None, TODAY) == D(10)
        assert rule.years_left(None, None, TODAY) is None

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

    def test_junk_and_flat_held_funds_are_withheld_before_any_switch(self) -> None:
        segregated = fund(
            "Some Fund - Segregated Portfolio",
            C.CORPORATE_BOND,
            growing(60),
            plan=SchemePlan.REGULAR,
        )
        flat = fund(
            "Flat Flexi Cap Fund",
            C.FLEXI_CAP,
            [*growing(57), D(20), D(20), D(20)],
            plan=SchemePlan.REGULAR,
        )
        twin = fund("Flat Flexi Cap Fund", C.FLEXI_CAP, growing(60))
        assert rule.judge(held(segregated, B.MEDIUM, "5"), [], {}).reason is FundReason.JUNK
        found = rule.judge(held(flat, direct_twin=twin), [], {})
        assert (found.verdict, found.reason) == (FundVerdict.WITHHELD, FundReason.FLAT_NAV)

    def test_broken_lots_are_withheld_first(self) -> None:
        f = fund("Some Flexi Cap Fund", C.FLEXI_CAP, growing(60))
        found = rule.judge(held(f, lots_ok=False), [f], {})
        assert found == Judged(FundVerdict.WITHHELD, FundReason.LOTS_DO_NOT_ADD_UP)

    def test_units_a_newer_statement_has_not_confirmed_are_withheld_before_all_else(
        self,
    ) -> None:
        sector = fund("Banking Fund", C.SECTORAL_THEMATIC, growing(60))
        found = rule.judge(held(sector, cas_ok=False), [sector], {})
        assert found == Judged(FundVerdict.WITHHELD, FundReason.CAS_NOT_RECONCILED)
        assert rule.when(
            found, held(sector, cas_ok=False), None, date(2026, 12, 7), D(10)
        ).kind not in (
            WhenKind.NOW,
            WhenKind.SPLIT,
        )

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

    def test_a_recognised_index_fund_is_equity_whatever_its_tax_class(self) -> None:
        # AMFI's old heading "Other Scheme - Index Funds" leaves the tax class to review.
        f = fund(
            "UTI Nifty 50 Index Fund",
            C.INDEX_FUND,
            growing(20),
            tax_class=SchemeTaxClass.NEEDS_REVIEW,
        )
        lists = _lists([f])
        for bucket, years in ((B.SHORT, "2"), (B.EMERGENCY, None)):
            found = rule.judge(held(f, bucket, years), [f], lists)
            assert (found.verdict, found.reason) == (
                FundVerdict.EXIT_MISFIT,
                FundReason.EQUITY_TOO_SOON,
            )
        assert rule.judge(held(f), [f], lists).verdict is FundVerdict.KEEP

    def test_a_regular_plan_switches_to_its_live_direct_growth_twin(self) -> None:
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
        # A cost switch of the same portfolio; credit quality is still not judged, and it says so.
        assert found.also == (FundReason.CREDIT_NOT_STORED,)

    def test_a_switch_without_a_fit_twin_is_withheld(self) -> None:
        reg = fund("Some Flexi Cap Fund", C.FLEXI_CAP, growing(60), plan=SchemePlan.REGULAR)
        dead = fund("Some Flexi Cap Fund", C.FLEXI_CAP, [*growing(40), None])
        payout = fund("Some Flexi Cap Fund", C.FLEXI_CAP, growing(60), option="IDCW")
        other_amc = replace(fund("Some Flexi Cap Fund", C.FLEXI_CAP, growing(60)), amc="Other AMC")
        for twin in (None, dead, payout, other_amc):
            found = rule.judge(held(reg, direct_twin=twin), [], {})
            assert (found.verdict, found.reason) == (
                FundVerdict.WITHHELD,
                FundReason.NO_DIRECT_TWIN,
            ), twin

    def test_a_payout_plan_switch_says_the_twin_is_the_growth_option(self) -> None:
        reg = fund(
            "Some Flexi Cap Fund",
            C.FLEXI_CAP,
            growing(60),
            plan=SchemePlan.REGULAR,
            option="IDCW",
        )
        twin = fund("Some Flexi Cap Fund", C.FLEXI_CAP, growing(60))
        found = rule.judge(held(reg, direct_twin=twin), [], {})
        assert found.verdict is FundVerdict.SWITCH_TO_DIRECT
        assert found.also == (FundReason.TWIN_IS_GROWTH,)

    def test_credit_exposed_debt_and_ultra_short_are_withheld(self) -> None:
        bond = fund("Some Corporate Bond Fund", C.CORPORATE_BOND, growing(60))
        ultra = fund("Some Ultra Short Duration Fund", C.ULTRA_SHORT, growing(60))
        peers = [fund(f"P{i} Ultra Short Fund", C.ULTRA_SHORT, growing(60)) for i in range(9)]
        assert rule.judge(held(bond, B.MEDIUM, "5"), [], {}).reason is FundReason.CREDIT_NOT_STORED
        found = rule.judge(held(ultra, B.SHORT, "2"), [ultra, *peers], {})
        assert (found.verdict, found.reason) == (
            FundVerdict.WITHHELD,
            FundReason.CREDIT_NOT_STORED,
        )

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

    def test_debt_in_the_bottom_quartile_moves_to_the_top_of_the_goals_list(self) -> None:
        peers = [
            fund(f"Peer {i} Money Market Fund", C.MONEY_MARKET, growing(40, f"0.00{50 + i}"))
            for i in range(8)
        ]
        laggard = fund("Laggard Money Market Fund", C.MONEY_MARKET, growing(40, "0.0040"))
        pool = [*peers, laggard]
        found = rule.judge(held(laggard, B.SHORT, "2"), pool, _lists(pool))
        assert found.verdict is FundVerdict.REPLACE_CHEAPER
        assert found.reason is FundReason.DEBT_BOTTOM_QUARTILE
        assert found.peer is peers[-1]
        assert found.also == ()
        top = rule.judge(held(peers[-1], B.SHORT, "2"), pool, _lists(pool))
        assert top.reason is FundReason.DEBT_RANK_FINE

    def test_a_debt_replacement_with_no_listed_destination_says_it_is_pending(self) -> None:
        peers = [
            fund(f"Peer {i} Money Market Fund", C.MONEY_MARKET, growing(40, f"0.00{50 + i}"))
            for i in range(8)
        ]
        laggard = fund("Laggard Money Market Fund", C.MONEY_MARKET, growing(40, "0.0040"))
        pool = [*peers, laggard]
        # Money market is on the short goal's list, not the emergency goal's.
        found = rule.judge(held(laggard, B.EMERGENCY, None), pool, _lists(pool))
        assert found.verdict is FundVerdict.REPLACE_CHEAPER
        assert found.peer is None
        assert found.also == (FundReason.DESTINATION_PENDING,)
        timing = rule.when(found, held(laggard, B.EMERGENCY, None), [today()], TODAY, None)
        assert timing.kind is WhenKind.STOP_NEW_MONEY

    def test_a_payout_debt_plan_is_never_ranked_on_its_nav(self) -> None:
        peers = [
            fund(f"Peer {i} Liquid Fund", C.LIQUID, growing(40, f"0.00{50 + i}")) for i in range(8)
        ]
        idcw = fund("Some Liquid Fund", C.LIQUID, growing(40, "0.0030"), option="Daily IDCW")
        unknown = fund("Other Liquid Fund", C.LIQUID, growing(40, "0.0030"), option=None)
        for f in (idcw, unknown):
            found = rule.judge(held(f, B.EMERGENCY, None), [*peers, f], {})
            assert found == Judged(FundVerdict.WITHHELD, FundReason.NOT_GROWTH)

    def test_debt_quartiles_need_eight_peers_and_three_years(self) -> None:
        few = [fund(f"P{i} Liquid Fund", C.LIQUID, growing(40)) for i in range(4)]
        assert rule.judge(held(few[0], B.EMERGENCY), few, {}).reason is FundReason.FEW_PEERS
        young = fund("Young Liquid Fund", C.LIQUID, growing(20))
        assert rule.judge(held(young, B.EMERGENCY), [young], {}).reason is FundReason.SHORT_HISTORY

    def test_active_equity_is_never_sold_for_lagging(self) -> None:
        f = fund("Lagging Flexi Cap Fund", C.FLEXI_CAP, growing(60, "-0.01"))
        assert rule.judge(held(f), [f], {}) == Judged(FundVerdict.KEEP, FundReason.ACTIVE_EQUITY)

    def test_no_elss_plan_takes_new_money_or_switches(self) -> None:
        direct = fund("Tax Saver Fund", C.ELSS, growing(60))
        regular = fund("Tax Saver Fund", C.ELSS, growing(60), plan=SchemePlan.REGULAR)
        twin = fund("Tax Saver Fund", C.ELSS, growing(60))
        for one in (held(direct), held(regular, direct_twin=twin)):
            found = rule.judge(one, [], {})
            assert found == Judged(FundVerdict.KEEP, FundReason.ELSS_NO_NEW_MONEY)
            assert rule.when(found, one, None, TODAY, D(10)).kind is WhenKind.STOP_NEW_MONEY


class TestConsolidation:
    def test_the_dearer_of_two_kept_funds_in_a_goal_stops_new_money(self) -> None:
        a = fund("A Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.60")
        b = fund("B Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.80")
        other_goal = fund("C Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.90")
        found = rule.judge_all(
            [held(b), held(a), held(other_goal, B.MEDIUM, "5")], [a, b, other_goal], {}
        )
        assert found[0].verdict is FundVerdict.CONSOLIDATE and found[0].peer is a
        assert found[0].reason is FundReason.SAME_CATEGORY
        assert found[1].verdict is FundVerdict.KEEP
        assert found[2].verdict is FundVerdict.KEEP

    def test_two_folios_of_one_scheme_are_one_fund(self) -> None:
        a = fund("A Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.60")
        b = fund("B Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.60")
        one = held(a, value="50000")
        two = replace(held(a, value="70000"), account_id=2)
        found = rule.judge_all([one, two], [a], {})
        assert [j.verdict for j in found] == [FundVerdict.KEEP, FundVerdict.KEEP]
        # Against another scheme with the same TER, both folios count together: 1,20,000 stays.
        found = rule.judge_all([one, two, held(b, value="100000")], [a, b], {})
        assert [j.verdict for j in found] == [
            FundVerdict.KEEP,
            FundVerdict.KEEP,
            FundVerdict.CONSOLIDATE,
        ]
        assert found[2].peer is a
        assert found[2].reason is FundReason.SAME_CATEGORY_LARGER

    def test_a_withheld_holding_is_never_the_keeper(self) -> None:
        cheap = fund("A Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.40")
        dear = fund("B Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.80")
        found = rule.judge_all([held(cheap, lots_ok=False), held(dear)], [cheap, dear], {})
        assert found[0].reason is FundReason.LOTS_DO_NOT_ADD_UP
        assert found[1] == Judged(FundVerdict.KEEP, FundReason.ACTIVE_EQUITY)

    def test_elss_is_never_consolidated(self) -> None:
        a = fund("A Tax Saver Fund", C.ELSS, growing(60), "0.40")
        b = fund("B Tax Saver Fund", C.ELSS, growing(60), "0.90")
        found = rule.judge_all([held(a), held(b)], [a, b], {})
        assert [j.reason for j in found] == [FundReason.ELSS_NO_NEW_MONEY] * 2

    def test_persistent_debt_keeps_the_higher_twelve_month_return(self) -> None:
        peers = [
            fund(f"Peer {i} Liquid Fund", C.LIQUID, growing(40, f"0.00{50 + i}"), "0.10")
            for i in range(8)
        ]
        better = fund("Better Liquid Fund", C.LIQUID, growing(40, "0.0062"), "0.30")
        cheaper = fund("Cheaper Liquid Fund", C.LIQUID, growing(40, "0.0060"), "0.10")
        pool = [*peers, better, cheaper]
        found = rule.judge_all(
            [held(cheaper, B.EMERGENCY, None), held(better, B.EMERGENCY, None)], pool, {}
        )
        assert found[1].verdict is FundVerdict.KEEP
        assert found[0].verdict is FundVerdict.CONSOLIDATE and found[0].peer is better
        assert found[0].reason is FundReason.SAME_CATEGORY_RETURN
        assert found[0].figures["peer_return_1y"] > found[0].figures["return_1y"]

    def test_a_tied_or_missing_ter_keeps_the_larger_holding_and_says_so(self) -> None:
        a = fund("A Flexi Cap Fund", C.FLEXI_CAP, growing(60), None)
        b = fund("B Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.60")
        found = rule.judge_all([held(a, value="900000"), held(b, value="10000")], [a, b], {})
        # A's TER is missing, so TERs are not compared and the larger holding stays.
        assert found[0].verdict is FundVerdict.KEEP
        assert found[1].verdict is FundVerdict.CONSOLIDATE and found[1].peer is a
        assert found[1].reason is FundReason.SAME_CATEGORY_NO_TER
        # Two known TERs in a group where a third is missing do not decide either.
        c = fund("C Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.40")
        three = [held(a, value="10000"), held(b, value="900000"), held(c, value="20000")]
        found = rule.judge_all(three, [a, b, c], {})
        assert [j.verdict for j in found] == [
            FundVerdict.CONSOLIDATE,
            FundVerdict.KEEP,
            FundVerdict.CONSOLIDATE,
        ]
        assert {j.reason for j in found if j.peer is b} == {FundReason.SAME_CATEGORY_NO_TER}

    def test_two_funds_alike_in_every_compared_figure_are_said_to_tie(self) -> None:
        a = fund("A Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.60")
        b = fund("B Flexi Cap Fund", C.FLEXI_CAP, growing(60), "0.60")
        found = rule.judge_all([held(a, value="10000"), held(b, value="10000")], [a, b], {})
        assert [j.verdict for j in found] == [FundVerdict.KEEP, FundVerdict.CONSOLIDATE]
        assert (found[1].reason, found[1].peer) == (FundReason.SAME_CATEGORY_TIE, a)


APRIL = date(2027, 4, 1)


def leg(
    on: date,
    tax: str | None,
    load: str | None = "0",
    units: str = "100",
    *,
    turned: bool = False,
    allowance: bool = False,
) -> Leg:
    return Leg(
        on,
        D(units),
        None if tax is None else D(tax),
        None if load is None else D(load),
        turned,
        allowance,
    )


def sale(*legs: Leg) -> SalePlan:
    return SalePlan(legs)


def today(tax: str | None = "1000", load: str | None = "0") -> SalePlan:
    return sale(leg(TODAY, tax, load))


class TestWhen:
    f = fund("Some Fund", C.FLEXI_CAP, growing(60))
    switch = Judged(FundVerdict.SWITCH_TO_DIRECT, FundReason.REGULAR_PLAN, ter_gap_pct=D("0.50"))
    cheap = fund("Cheap Nifty 50 Index Fund", C.INDEX_FUND, growing(14), "0.10")
    dearer = Judged(
        FundVerdict.REPLACE_CHEAPER, FundReason.INDEX_DEARER, peer=cheap, ter_gap_pct=D("0.25")
    )
    misfit = Judged(FundVerdict.EXIT_MISFIT, FundReason.SECTORAL_THEMATIC)

    def test_only_a_sale_has_a_when(self) -> None:
        keep = Judged(FundVerdict.KEEP, FundReason.ACTIVE_EQUITY)
        consolidate = Judged(FundVerdict.CONSOLIDATE, FundReason.SAME_CATEGORY)
        assert rule.when(keep, held(self.f), [today()], TODAY, D(10)).kind is WhenKind.NOTHING
        stop = rule.when(consolidate, held(self.f), [today()], TODAY, D(10))
        assert stop.kind is WhenKind.STOP_NEW_MONEY

    def test_unknown_tax_is_said(self) -> None:
        found = rule.when(self.switch, held(self.f), [today(tax=None)], TODAY, D(10))
        assert found.kind is WhenKind.TAX_UNKNOWN
        assert rule.when(self.switch, held(self.f), None, TODAY, D(10)).kind is WhenKind.TAX_UNKNOWN
        # Nothing free to sell and no unlock date: no day can be given.
        assert rule.when(self.misfit, held(self.f), [], TODAY, D(10)).kind is WhenKind.TAX_UNKNOWN

    def test_no_wait_when_todays_sale_adds_no_tax(self) -> None:
        now = today("0")
        later = sale(leg(date(2027, 2, 1), "0", turned=True))
        found = rule.when(self.dearer, held(self.f), [now, later], TODAY, D(10))
        assert (found.kind, found.plan) == (WhenKind.NOW, now)

    def test_ties_go_to_the_earliest_day(self) -> None:
        found = rule.when(
            self.misfit, held(self.f), [today(), sale(leg(APRIL, "1000"))], TODAY, D(10)
        )
        assert found.kind is WhenKind.NOW

    def test_the_cheapest_plan_wins_and_says_what_fell(self) -> None:
        plans = [
            today("1000", load="500"),
            sale(leg(date(2027, 1, 10), "1000")),
            sale(leg(date(2027, 2, 1), "200", turned=True)),
        ]
        found = rule.when(self.misfit, held(self.f), plans, TODAY, D(10))
        assert (found.kind, found.on) == (WhenKind.AFTER, date(2027, 2, 1))
        assert found.wait_for == (WaitFor.LONG_TERM, WaitFor.EXIT_LOAD)
        assert found.saving == D(1300)

    def test_a_cheaper_january_beats_a_dearer_april(self) -> None:
        # No allowance is left this year and April's is already spent by an earlier sale.
        plans = [
            today("1500"),
            sale(leg(date(2027, 1, 20), "1000", turned=True)),
            sale(leg(APRIL, "3000", turned=True, allowance=True)),
        ]
        found = rule.when(self.misfit, held(self.f), plans, TODAY, D(10))
        assert (found.kind, found.on, found.wait_for) == (
            WhenKind.AFTER,
            date(2027, 1, 20),
            (WaitFor.LONG_TERM,),
        )
        assert found.saving == D(500)

    def test_a_load_saving_alone_never_reads_as_next_years_allowance(self) -> None:
        # The same tax in April, under next year's allowance, but only the load falls.
        plans = [today("1000", load="500"), sale(leg(APRIL, "1000", allowance=True))]
        found = rule.when(self.dearer, held(self.f), plans, TODAY, D(10))
        assert (found.kind, found.on, found.wait_for) == (
            WhenKind.AFTER,
            APRIL,
            (WaitFor.EXIT_LOAD,),
        )

    def test_an_exit_load_ending_in_the_next_year_waits_for_the_load_alone(self) -> None:
        # On 15 Mar the gain fits this year's allowance; the load ends on 15 May.
        march, may = date(2027, 3, 15), date(2027, 5, 15)
        plans = [sale(leg(march, "0", load="500")), sale(leg(may, "0", allowance=True))]
        found = rule.when(self.switch, held(self.f), plans, march, D(10))
        assert (found.kind, found.on, found.wait_for) == (
            WhenKind.AFTER,
            may,
            (WaitFor.EXIT_LOAD,),
        )

    def test_a_gain_above_both_allowances_splits_across_them(self) -> None:
        # 2,00,000 of long-term gain with this year's 1,25,000 unused: all today or all in April
        # pays tax on 75,000; the oldest units that fit today and the rest in April pay none.
        plans = [
            today("9375"),
            sale(leg(APRIL, "9375", allowance=True)),
            sale(leg(TODAY, "0", units="62.5"), leg(APRIL, "0", units="37.5", allowance=True)),
        ]
        found = rule.when(self.misfit, held(self.f), plans, TODAY, D(10))
        assert (found.kind, found.on, found.wait_for) == (
            WhenKind.SPLIT,
            APRIL,
            (WaitFor.ALLOWANCE,),
        )
        assert found.plan is plans[2]
        assert found.saving == D(9375)

    def test_a_switch_goes_now_when_waiting_costs_more_than_it_saves(self) -> None:
        # 1,00,000 x 0.50% a year: about 342 over 250 days, against 300 saved.
        plans = [today(), sale(leg(date(2027, 8, 14), "700", turned=True))]
        found = rule.when(self.switch, held(self.f), plans, TODAY, D(10))
        assert found.kind is WhenKind.NOW
        # Staying 10 years costs 5,000 against 1,000 of tax.
        assert found.cost_of_staying == D(5000)

    def test_a_switch_that_costs_more_in_tax_than_staying_keeps_its_units(self) -> None:
        found = rule.when(self.switch, held(self.f), [today("9000")], TODAY, D(10))
        assert (found.kind, found.cost_of_staying) == (WhenKind.STOP_NEW_MONEY, D(5000))

    def test_a_dearer_index_fund_weighs_staying_against_the_tax(self) -> None:
        dearer = replace(self.dearer, ter_gap_pct=D("0.30"))
        # 10,00,000 at 0.30% for 15 years costs 45,000 against 10,000 of tax.
        big = rule.when(dearer, held(self.f, value="1000000"), [today("10000")], TODAY, D(15))
        assert (big.kind, big.cost_of_staying) == (WhenKind.NOW, D(45000))
        # 1,00,000 costs 4,500: the tax is more, so the units stay.
        small = rule.when(dearer, held(self.f), [today("10000")], TODAY, D(15))
        assert (small.kind, small.cost_of_staying) == (WhenKind.STOP_NEW_MONEY, D(4500))

    def test_slab_taxed_debt_goes_at_its_cheapest_day(self) -> None:
        top = fund("Top Liquid Fund", C.LIQUID, growing(40))
        bottom = Judged(FundVerdict.REPLACE_CHEAPER, FundReason.DEBT_BOTTOM_QUARTILE, peer=top)
        found = rule.when(bottom, held(self.f), [today()], TODAY, D(2))
        assert found.kind is WhenKind.NOW

    def test_an_exit_with_every_unit_locked_waits_for_the_first_unlock(self) -> None:
        found = rule.when(self.misfit, held(self.f), [], TODAY, D(1), locked_until=date(2028, 6, 1))
        assert (found.kind, found.on, found.wait_for) == (
            WhenKind.AFTER,
            date(2028, 6, 1),
            (WaitFor.LOCK,),
        )

    def test_the_first_leg_is_the_oldest_units_whose_gain_fits_the_allowance(self) -> None:
        lots = [SaleLot(D(100), D(60000), True), SaleLot(D(100), D(60000), True)]
        # 60,000 of the first lot and 30,000 of the second: 100 + 50 units.
        assert rule.allowance_units(lots, D(90000)) == D(150)
        # A loss goes too; a gain taxed outside the allowance stops it.
        stopped = [SaleLot(D(10), D(-50), False), SaleLot(D(10), D(500), False)]
        assert rule.allowance_units(stopped, D(90000)) == D(10)

    def test_a_wait_that_costs_more_than_staying_keeps_the_units_even_with_no_tax_or_load(
        self,
    ) -> None:
        # 1,00,000 at 0.50% a year with 0.1 years left: staying costs 50. Today's exit load is
        # 200; on 1 April there is none, but waiting 115 days costs about 158.
        plans = [today("0", load="200"), sale(leg(APRIL, "0", load="0"))]
        found = rule.when(self.switch, held(self.f), plans, TODAY, D("0.1"))
        assert (found.kind, found.cost_of_staying) == (WhenKind.STOP_NEW_MONEY, D(50))

    def test_staying_counts_only_the_units_the_sale_sells(self) -> None:
        # Half the holding is locked: staying 10 years costs 2,500 on the free half, not 5,000,
        # so 3,000 of tax is more than staying.
        found = rule.when(
            self.switch, held(self.f), [today("3000")], TODAY, D(10), held_units=D(200)
        )
        assert (found.kind, found.cost_of_staying) == (WhenKind.STOP_NEW_MONEY, D(2500))
        whole = rule.when(self.switch, held(self.f), [today("3000")], TODAY, D(10))
        assert (whole.kind, whole.cost_of_staying) == (WhenKind.NOW, D(5000))

    def test_the_first_leg_stops_at_a_lot_whose_exit_load_falls_later(self) -> None:
        lots = [SaleLot(D(10), D(-50), False), SaleLot(D(10), D(500), True, load_falls=True)]
        assert rule.allowance_units(lots, D(90000)) == D(10)

    def test_a_loss_in_the_first_leg_makes_room_for_as_much_gain_again(self) -> None:
        lots = [SaleLot(D(10), D(-40000), False), SaleLot(D(100), D(200000), True)]
        # The 1,25,000 allowance and the 40,000 loss take 1,65,000 of gain: 82.5 units.
        assert rule.allowance_units(lots, D(125000)) == D("92.5")

    def test_the_first_leg_takes_lots_that_cost_the_same_tax_on_the_later_day(self) -> None:
        # A slab-rate lot, then a recent lot whose exit load ends by the later day.
        debt = [
            SaleLot(D(100), D(5000), False, same_later=True),
            SaleLot(D(10), D(50), False, load_falls=True),
        ]
        assert rule.allowance_units(debt, D(0)) == D(100)
        # A long-term lot past a spent allowance that the later day does not renew.
        spent = [
            SaleLot(D(100), D(5000), True, same_later=True),
            SaleLot(D(10), D(50), True, load_falls=True),
        ]
        assert rule.allowance_units(spent, D(0)) == D(100)

    def test_the_first_leg_is_offered_at_every_size_the_sizing_rules_give(self) -> None:
        # A long-term loss, a long-term gain this year's spent allowance cannot take, and a
        # recent lot whose exit load ends by the later day.
        lots = [
            SaleLot(D(20), D(-40000), False),
            SaleLot(D(100), D(100000), True),
            SaleLot(D(1), D(50), False, load_falls=True),
        ]
        # Without the loss counted the losing lot goes alone; counting it, 40,000 of gain too.
        assert rule.first_legs(lots, D(0), D(0)) == [D(20), D(60)]
        # A slab-rate lot that costs the same later goes too, or waits.
        debt = [
            SaleLot(D(10), D(-100), False),
            SaleLot(D(10), D(100), False, same_later=True),
            SaleLot(D(10), D(-100), False, load_falls=True),
        ]
        assert rule.first_legs(debt, D(0), D(0)) == [D(10), D(20)]

    def test_equal_splits_on_one_day_go_to_the_larger_first_leg(self) -> None:
        small = sale(leg(TODAY, "0", units="20"), leg(APRIL, "0", units="80"))
        large = sale(leg(TODAY, "0", units="60"), leg(APRIL, "0", units="40"))
        for plans in ([today("500"), small, large], [today("500"), large, small]):
            found = rule.when(self.misfit, held(self.f), plans, TODAY, D(1))
            assert (found.kind, found.plan) == (WhenKind.SPLIT, large)

    def test_the_next_allowance_is_the_next_first_of_april(self) -> None:
        assert rule.next_allowance(date(2027, 3, 31)) == date(2027, 4, 1)
        assert rule.next_allowance(date(2027, 4, 1)) == date(2028, 4, 1)
