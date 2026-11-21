from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from alphapulse.lots.periods import add_months
from alphapulse.models.enums import TaxAssetClass, TaxRateKind, TaxRuleStatus, TaxTerm
from alphapulse.tax.choice import Choice, NoRuleError, choose_rule
from alphapulse.tax.rules import SEEDED_RULES

SHARE = TaxAssetClass.LISTED_EQUITY_SHARE
FUND = TaxAssetClass.EQUITY_ORIENTED_FUND
DEBT = TaxAssetClass.SPECIFIED_DEBT_FUND
UNLISTED = TaxAssetClass.OTHER_FUND_UNLISTED
GOLD = TaxAssetClass.GOLD_SILVER_ETF


def choose(asset_class: TaxAssetClass, acquired_on: date, transferred_on: date) -> Choice:
    return choose_rule(SEEDED_RULES, asset_class, acquired_on, transferred_on)


def rate(choice: Choice) -> Decimal | None:
    return choice.rule.rate_percent


@pytest.mark.parametrize("asset_class", [SHARE, FUND])
def test_a_lot_one_day_short_of_twelve_months_is_short_term(asset_class: TaxAssetClass) -> None:
    bought = date(2025, 1, 15)

    day_before = choose(asset_class, bought, date(2026, 1, 14))
    twelve_months = choose(asset_class, bought, date(2026, 1, 15))
    day_after = choose(asset_class, bought, date(2026, 1, 16))

    assert (day_before.term, twelve_months.term, day_after.term) == (
        TaxTerm.SHORT,
        TaxTerm.SHORT,
        TaxTerm.LONG,
    )
    assert rate(twelve_months) == Decimal(20)
    assert rate(day_after) == Decimal("12.5")
    assert day_after.rule.exemption == Decimal(125000)
    assert day_before.long_term_from == date(2026, 1, 16)


@pytest.mark.parametrize("asset_class", [SHARE, FUND])
def test_the_23_july_2024_change_is_by_transfer_date(asset_class: TaxAssetClass) -> None:
    recent = date(2024, 3, 1)
    older = date(2023, 1, 10)

    assert rate(choose(asset_class, recent, date(2024, 7, 22))) == Decimal(15)
    assert rate(choose(asset_class, recent, date(2024, 7, 23))) == Decimal(20)
    before = choose(asset_class, older, date(2024, 7, 22))
    after = choose(asset_class, older, date(2024, 7, 23))
    assert (before.term, rate(before), before.rule.exemption) == (
        TaxTerm.LONG,
        Decimal(10),
        Decimal(125000),
    )
    assert (after.term, rate(after)) == (TaxTerm.LONG, Decimal("12.5"))
    previous_year = choose(asset_class, older, date(2024, 3, 31))
    assert (rate(previous_year), previous_year.rule.exemption) == (Decimal(10), Decimal(100000))


def test_a_debt_fund_bought_from_1_april_2023_is_short_term_at_slab_however_long_held() -> None:
    choice = choose(DEBT, date(2023, 4, 1), date(2030, 6, 1))

    assert choice.term is TaxTerm.SHORT
    assert choice.rule.rate_kind is TaxRateKind.SLAB
    assert choice.long_term_from is None


def test_a_debt_fund_unit_bought_before_1_april_2023_follows_the_unlisted_unit_rules() -> None:
    bought = date(2023, 3, 31)

    in_2024 = choose(DEBT, bought, date(2024, 7, 22))
    later = choose(DEBT, bought, date(2025, 3, 31))
    today = choose(DEBT, bought, date(2026, 6, 1))

    # Before 23 Jul 2024: 36 months. From then: 24 months, 12.5% without indexation.
    assert (in_2024.term, in_2024.rule.long_term_after_months) == (TaxTerm.SHORT, 36)
    assert in_2024.rule.rate_kind is TaxRateKind.SLAB
    assert (later.term, later.long_term_from) == (TaxTerm.SHORT, date(2025, 4, 1))
    assert (today.term, rate(today), today.rule.indexation) == (
        TaxTerm.LONG,
        Decimal("12.5"),
        False,
    )
    assert choose(DEBT, date(2020, 1, 1), date(2024, 7, 22)).rule.indexation


def test_an_older_unlisted_fund_takes_the_holding_period_of_its_transfer_date() -> None:
    bought = date(2022, 1, 1)

    before = choose(UNLISTED, bought, date(2024, 7, 22))
    after = choose(UNLISTED, bought, date(2024, 7, 23))

    assert (before.term, before.rule.long_term_after_months) == (TaxTerm.SHORT, 36)
    assert (after.term, after.rule.long_term_after_months, rate(after)) == (
        TaxTerm.LONG,
        24,
        Decimal("12.5"),
    )
    assert not after.rule.indexation
    assert choose(UNLISTED, date(2020, 1, 1), date(2024, 7, 22)).rule.indexation


def test_a_gold_etf_unit_bought_from_april_2025_is_long_term_after_12_months() -> None:
    bought = date(2025, 6, 10)

    twelve_months = choose(GOLD, bought, date(2026, 6, 10))
    day_after = choose(GOLD, bought, date(2026, 6, 11))

    assert (twelve_months.term, twelve_months.rule.rate_kind) == (TaxTerm.SHORT, TaxRateKind.SLAB)
    assert twelve_months.long_term_from == date(2026, 6, 11)
    assert (day_after.term, rate(day_after), day_after.rule.exemption) == (
        TaxTerm.LONG,
        Decimal("12.5"),
        None,
    )
    assert not day_after.rule.indexation


def test_a_gold_etf_unit_bought_from_april_2023_and_sold_before_april_2025_was_specified() -> None:
    choice = choose(GOLD, date(2023, 4, 1), date(2025, 3, 31))

    assert (choice.term, choice.rule.rate_kind, choice.long_term_from) == (
        TaxTerm.SHORT,
        TaxRateKind.SLAB,
        None,
    )
    # The same unit sold from 1 Apr 2025, under the new definition, is long-term.
    assert choose(GOLD, date(2023, 4, 1), date(2025, 4, 1)).term is TaxTerm.LONG


def test_an_older_gold_etf_unit_takes_the_holding_period_of_its_transfer_date() -> None:
    bought = date(2023, 3, 31)

    before = choose(GOLD, bought, date(2024, 7, 22))
    after = choose(GOLD, bought, date(2024, 7, 23))

    assert (before.term, before.rule.long_term_after_months) == (TaxTerm.SHORT, 36)
    assert (after.term, after.rule.long_term_after_months, rate(after)) == (
        TaxTerm.LONG,
        12,
        Decimal("12.5"),
    )
    assert choose(GOLD, date(2020, 1, 1), date(2024, 7, 22)).rule.indexation


@pytest.mark.parametrize("asset_class", [UNLISTED, TaxAssetClass.OTHER_FUND_LISTED])
def test_another_fund_bought_from_april_2023_and_sold_before_april_2025_is_refused(
    asset_class: TaxAssetClass,
) -> None:
    with pytest.raises(NoRuleError, match="Missing: that annual average for the scheme"):
        choose(asset_class, date(2023, 4, 1), date(2025, 3, 31))
    assert choose(asset_class, date(2023, 4, 1), date(2025, 4, 2)).term is TaxTerm.LONG


def test_a_transfer_before_the_rules_begin_is_refused() -> None:
    with pytest.raises(NoRuleError, match="no tax rule covers a listed_equity_share"):
        choose(SHARE, date(2022, 1, 1), date(2023, 3, 31))


def test_a_transfer_before_its_acquisition_is_refused() -> None:
    with pytest.raises(NoRuleError, match="before acquisition"):
        choose(SHARE, date(2025, 1, 2), date(2025, 1, 1))


COVERED = date(2023, 4, 1)
days = st.dates(min_value=date(2015, 1, 1), max_value=date(2035, 12, 31))
transfers = st.dates(min_value=COVERED, max_value=date(2035, 12, 31))
equity_classes = st.sampled_from([SHARE, FUND])


@given(equity_classes, days, days, transfers)
def test_the_term_never_goes_back_to_short_as_the_holding_lengthens(
    asset_class: TaxAssetClass, first: date, second: date, transferred_on: date
) -> None:
    earlier, later = sorted((first, second))
    if later > transferred_on:
        return
    if choose(asset_class, later, transferred_on).term is TaxTerm.LONG:
        assert choose(asset_class, earlier, transferred_on).term is TaxTerm.LONG


@given(equity_classes, days)
def test_the_boundary_day_is_short_and_the_next_day_long(
    asset_class: TaxAssetClass, acquired_on: date
) -> None:
    boundary = add_months(acquired_on, 12)
    if boundary < COVERED:
        return
    assert choose(asset_class, acquired_on, boundary).term is TaxTerm.SHORT
    assert choose(asset_class, acquired_on, boundary + timedelta(days=1)).term is TaxTerm.LONG


@given(st.sampled_from(list(TaxAssetClass)), days, transfers)
def test_the_rule_chosen_covers_the_transfer_date_or_the_sale_is_refused(
    asset_class: TaxAssetClass, acquired_on: date, transferred_on: date
) -> None:
    if acquired_on > transferred_on:
        return
    try:
        choice = choose(asset_class, acquired_on, transferred_on)
    except NoRuleError as error:
        assert str(error)
        return
    rule = choice.rule
    assert rule.asset_class is asset_class
    assert rule.covers(acquired_on, transferred_on)
    assert rule.term is choice.term
    assert rule.status is TaxRuleStatus.VERIFIED
    if asset_class in (SHARE, FUND) and choice.term is TaxTerm.SHORT:
        assert rate(choice) == (Decimal(20) if transferred_on >= date(2024, 7, 23) else Decimal(15))


def test_no_two_seeded_rules_of_a_class_and_term_overlap() -> None:
    probes = [date(2020, 1, 1) + timedelta(days=step) for step in range(0, 6000, 11)]
    for rule in SEEDED_RULES:
        for other in SEEDED_RULES:
            if rule is other or (rule.asset_class, rule.term) != (other.asset_class, other.term):
                continue
            for acquired_on in probes:
                for transferred_on in probes[::10]:
                    assert not (
                        rule.covers(acquired_on, transferred_on)
                        and other.covers(acquired_on, transferred_on)
                    ), (rule.code, other.code)
