from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from maths_fixtures import ROUNDS, seeded, xirr_cases

from alphapulse.maths import (
    BadInputError,
    CashFlow,
    XirrConverged,
    XirrMultipleRoots,
    XirrNoRoot,
    XirrNoSignChange,
    xirr,
)

TOLERANCE = Decimal("1e-9")


def flows_of(case: dict[str, Any]) -> list[CashFlow]:
    return [CashFlow(date.fromisoformat(d), Decimal(a)) for d, a in case["flows"]]


@pytest.mark.parametrize("case", xirr_cases(), ids=lambda c: c["name"])
def test_matches_pyxirr_and_scipy_brentq(case: dict[str, Any]) -> None:
    result = xirr(flows_of(case))
    assert isinstance(result, XirrConverged)
    assert abs(result.rate - Decimal(case["pyxirr"])) < TOLERANCE
    assert abs(result.rate - Decimal(case["scipy_brentq"])) < TOLERANCE


def test_matches_the_figure_in_excels_xirr_documentation() -> None:
    case = next(c for c in xirr_cases() if c["name"] == "excel_documentation_example")
    result = xirr(flows_of(case))
    assert isinstance(result, XirrConverged)
    assert abs(result.rate - Decimal("0.373362535")) < Decimal("1e-8")


def test_the_residual_at_the_reported_rate_is_tiny() -> None:
    case = next(c for c in xirr_cases() if c["name"] == "monthly_sip_30_months")
    result = xirr(flows_of(case))
    assert isinstance(result, XirrConverged)
    assert abs(result.npv_residual) < Decimal("0.001")


def test_flow_order_does_not_matter() -> None:
    case = next(c for c in xirr_cases() if c["name"] == "excel_documentation_example")
    flows = flows_of(case)
    assert xirr(flows) == xirr(list(reversed(flows)))


def test_flows_on_the_same_day_are_netted() -> None:
    a = [
        CashFlow(date(2022, 1, 1), Decimal(-100)),
        CashFlow(date(2022, 1, 1), Decimal(-50)),
        CashFlow(date(2023, 1, 1), Decimal(300)),
    ]
    b = [CashFlow(date(2022, 1, 1), Decimal(-150)), CashFlow(date(2023, 1, 1), Decimal(300))]
    assert xirr(a) == xirr(b)


@pytest.mark.parametrize(
    "amounts",
    [[], ["-100"], ["-100", "-50"], ["100", "50"], ["0", "0"], ["-100", "100"]],
)
def test_without_both_signs_there_is_no_rate(amounts: list[str]) -> None:
    same_day = amounts == ["-100", "100"]
    flows = [
        CashFlow(date(2022, 1, 1) if same_day else date(2022 + i, 1, 1), Decimal(a))
        for i, a in enumerate(amounts)
    ]
    assert xirr(flows) == XirrNoSignChange()


def test_a_gain_too_large_for_the_bracket_reports_no_root() -> None:
    flows = [CashFlow(date(2022, 1, 1), Decimal(-1)), CashFlow(date(2022, 1, 2), Decimal("1e20"))]
    assert isinstance(xirr(flows), XirrNoRoot)


def test_a_loss_beyond_the_lower_bound_reports_no_root() -> None:
    flows = [
        CashFlow(date(2022, 1, 1), Decimal(-1000)),
        CashFlow(date(2023, 1, 1), Decimal("1e-30")),
    ]
    assert isinstance(xirr(flows), XirrNoRoot)


def test_flows_with_two_valid_rates_report_both_instead_of_picking_one() -> None:
    flows = [
        CashFlow(date(2021, 1, 1), Decimal(-100)),
        CashFlow(date(2022, 1, 1), Decimal(230)),
        CashFlow(date(2023, 1, 1), Decimal(-132)),
    ]
    result = xirr(flows)
    assert isinstance(result, XirrMultipleRoots)
    assert result.rates == (Decimal("0.1000000000"), Decimal("0.2000000000"))


def test_invest_withdraw_and_end_with_no_root_in_the_middle_reports_no_root() -> None:
    flows = [
        CashFlow(date(2021, 1, 1), Decimal(-100)),
        CashFlow(date(2022, 1, 1), Decimal(300)),
        CashFlow(date(2023, 1, 1), Decimal(-250)),
    ]
    assert isinstance(xirr(flows), XirrNoRoot)


def test_the_result_does_not_depend_on_the_callers_decimal_context() -> None:
    import decimal

    case = next(c for c in xirr_cases() if c["name"] == "random_07")
    expected = xirr(flows_of(case))
    with decimal.localcontext() as ctx:
        ctx.prec = 5
        ctx.rounding = decimal.ROUND_DOWN
        assert xirr(flows_of(case)) == expected


def test_rejects_non_finite_amounts_and_bad_bounds() -> None:
    with pytest.raises(BadInputError):
        xirr([CashFlow(date(2022, 1, 1), Decimal("NaN")), CashFlow(date(2023, 1, 1), Decimal(1))])
    with pytest.raises(BadInputError):
        xirr([], lower=Decimal(-2))


def test_a_single_investment_that_doubles_in_exactly_one_year_returns_100_percent() -> None:
    rng = seeded(23)
    for _ in range(ROUNDS):
        start = date(2021, 1, 1) + timedelta(days=rng.randint(0, 300))
        amount = Decimal(rng.randint(1, 10**7)) / 100
        end = start + timedelta(days=365)
        result = xirr([CashFlow(start, -amount), CashFlow(end, amount * 2)])
        assert isinstance(result, XirrConverged)
        assert result.rate == Decimal("1.0000000000")


def test_a_single_investment_grown_by_a_factor_g_in_d_days_returns_g_to_365_over_d_minus_1() -> (
    None
):
    rng = seeded(29)
    for _ in range(ROUNDS):
        days = rng.randint(30, 4000)
        growth = Decimal(rng.randint(30, 400)) / 100
        start = date(2019, 6, 1)
        flows = [
            CashFlow(start, Decimal(-1000)),
            CashFlow(start + timedelta(days=days), 1000 * growth),
        ]
        result = xirr(flows)
        assert isinstance(result, XirrConverged)
        expected = growth ** (Decimal(365) / days) - 1
        assert abs(result.rate - expected) < Decimal("1e-9")
