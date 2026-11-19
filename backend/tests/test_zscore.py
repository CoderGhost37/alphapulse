from decimal import Decimal

from alphapulse.models.enums import Factor, FactorRunStatus, ScaleRule
from alphapulse.scoring.zscore import cross_section, own_history, unclipped_z, weigh, z_score

TAILWIND = Factor.MACRO_TAILWIND
ACTIVITY = Factor.ACTIVITY_ACCELERATION
EARNINGS = Factor.EARNINGS_MOMENTUM


def decimals(*values: str | int) -> list[Decimal]:
    return [Decimal(value) for value in values]


def test_an_odd_count_centers_on_the_middle_value_and_scales_by_mad() -> None:
    found = cross_section(decimals(100, 4, 1, 3, 2))

    assert (found.status, found.scale_rule, found.count) == (
        FactorRunStatus.SCORED,
        ScaleRule.MAD,
        5,
    )
    # Deviations from 3 are 2, 1, 0, 1 and 97, so the MAD is 1.
    assert (found.center, found.scale) == (Decimal(3), Decimal("1.4826"))
    assert z_score(Decimal(1), Decimal(3), Decimal("1.4826")) == Decimal("-1.3490")


def test_an_even_count_centers_on_the_mean_of_the_two_middle_values() -> None:
    found = cross_section(decimals(1, 2, 3, 4, 5, 6))

    # Deviations from 3.5 are 0.5, 0.5, 1.5, 1.5, 2.5 and 2.5, so the MAD is 1.5.
    assert (found.center, found.scale) == (Decimal("3.5"), Decimal("2.2239"))
    assert z_score(Decimal(6), Decimal("3.5"), Decimal("2.2239")) == Decimal("1.1242")


def test_when_most_values_sit_on_the_median_the_scale_is_the_mean_absolute_deviation() -> None:
    found = cross_section(decimals(0, 0, 1, 0, -1, 0))

    assert (found.status, found.scale_rule, found.center) == (
        FactorRunStatus.SCORED,
        ScaleRule.MEAN_AD,
        Decimal(0),
    )
    # 1.253314 * 2/6, kept to 12 places so the stored scale is the one used.
    assert found.scale == Decimal("0.417771333333")
    assert z_score(Decimal(1), Decimal(0), Decimal("0.417771333333")) == Decimal("2.3937")
    assert z_score(Decimal(0), Decimal(0), Decimal("0.417771333333")) == Decimal(0)


def test_fewer_than_five_values_give_no_z() -> None:
    found = cross_section(decimals(1, 2, 3, 4))

    assert (found.status, found.center, found.scale, found.count) == (
        FactorRunStatus.TOO_FEW,
        None,
        None,
        4,
    )


def test_identical_values_have_no_spread() -> None:
    found = cross_section(decimals("2.5", "2.5", "2.5", "2.5", "2.5"))

    assert (found.status, found.scale_rule, found.scale, found.count) == (
        FactorRunStatus.NO_SPREAD,
        None,
        None,
        5,
    )


def test_a_sectors_own_history_needs_24_months_and_scales_the_same_way() -> None:
    months = decimals(*([4] * 12 + [5] * 12))

    short = own_history(months[1:])
    found = own_history(months)

    assert (short.status, short.count) == (FactorRunStatus.TOO_FEW, 23)
    # Median 4.5, and every deviation is 0.5.
    assert (found.status, found.scale_rule, found.center, found.scale) == (
        FactorRunStatus.SCORED,
        ScaleRule.MAD,
        Decimal("4.5"),
        Decimal("0.7413"),
    )


def test_z_is_clipped_at_three_either_way_and_the_unclipped_value_is_still_known() -> None:
    assert z_score(Decimal(100), Decimal(3), Decimal("1.4826")) == Decimal(3)
    assert z_score(Decimal(-100), Decimal(3), Decimal("1.4826")) == Decimal(-3)
    assert unclipped_z(Decimal(100), Decimal(3), Decimal("1.4826")) == Decimal("65.4256")


def test_z_rounds_half_to_even_at_the_fourth_place() -> None:
    one = Decimal(1)
    assert z_score(Decimal("0.00005"), Decimal(0), one) == Decimal("0.0000")
    assert z_score(Decimal("0.00015"), Decimal(0), one) == Decimal("0.0002")
    assert z_score(Decimal("0.00025"), Decimal(0), one) == Decimal("0.0002")
    assert str(z_score(Decimal("-0.00005"), Decimal(0), one)) == "0.0000"


def test_the_composite_rescales_over_the_factors_that_have_a_z() -> None:
    weighted = weigh(
        {TAILWIND: Decimal(2), ACTIVITY: Decimal(-1)},
        {TAILWIND: Decimal(1), ACTIVITY: Decimal(3), EARNINGS: Decimal(2)},
    )

    assert weighted.contributions == {TAILWIND: Decimal("0.5"), ACTIVITY: Decimal("-0.75")}
    assert (weighted.composite, weighted.weight_used, weighted.factors_used) == (
        Decimal("-0.25"),
        Decimal(4),
        2,
    )


def test_a_factor_weighted_zero_is_off_not_missing() -> None:
    weighted = weigh(
        {TAILWIND: Decimal(3), ACTIVITY: Decimal(1)}, {TAILWIND: Decimal(0), ACTIVITY: Decimal(1)}
    )

    assert weighted.contributions == {TAILWIND: Decimal(0), ACTIVITY: Decimal(1)}
    assert (weighted.composite, weighted.weight_used, weighted.factors_used) == (
        Decimal(1),
        Decimal(1),
        1,
    )


def test_no_weighted_z_means_no_composite() -> None:
    assert weigh({}, {TAILWIND: Decimal(1)}).composite is None
    off = weigh({TAILWIND: Decimal(2)}, {TAILWIND: Decimal(0)})
    assert (off.composite, off.weight_used, off.contributions) == (
        None,
        Decimal(0),
        {TAILWIND: Decimal(0)},
    )


def test_the_composite_is_exactly_the_sum_of_the_rounded_contributions() -> None:
    weighted = weigh(
        {TAILWIND: Decimal(1), ACTIVITY: Decimal(1), EARNINGS: Decimal(1)},
        dict.fromkeys((TAILWIND, ACTIVITY, EARNINGS), Decimal(1)),
    )

    assert set(weighted.contributions.values()) == {Decimal("0.3333")}
    assert weighted.composite == Decimal("0.9999")
