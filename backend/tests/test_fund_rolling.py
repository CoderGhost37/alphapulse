"""Rolling CAGR worked by hand on small NAV series: holidays, gaps, leap days and percentiles."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from alphapulse.funds.rolling import (
    Navs,
    cagr,
    distribution,
    month_ends,
    pays_out,
    percentile,
    rolling_windows,
    window,
    years_before,
)


def navs(points: dict[date, str]) -> Navs:
    days = sorted(points)
    return Navs(days, [Decimal(points[day]) for day in days])


def test_a_ten_percent_year_is_exactly_ten_percent() -> None:
    series = navs({date(2021, 11, 30): "100", date(2022, 11, 30): "110"})

    found = window(series, date(2022, 11, 30), 1)

    assert found is not None
    assert (found.start, found.end, found.cagr) == (
        date(2021, 11, 30),
        date(2022, 11, 30),
        Decimal("0.1"),
    )


def test_three_years_compound_back_to_the_yearly_rate() -> None:
    # 30 Nov 2019 was a Saturday, so the start reads Friday's NAV.
    series = navs({date(2019, 11, 29): "100", date(2022, 11, 30): "133.1"})

    found = window(series, date(2022, 11, 30), 3)

    assert found is not None
    assert found.start == date(2019, 11, 29)
    assert found.cagr == Decimal("0.100000000000")


def test_five_years_doubling_is_the_fifth_root_of_two_less_one() -> None:
    # 2 ** (1 / 5) = 1.148698354997035...
    assert cagr(Decimal(50), Decimal(100), 5) == Decimal("0.148698354997")


def test_a_nav_more_than_a_week_old_is_no_nav() -> None:
    series = navs({date(2021, 11, 22): "100", date(2022, 11, 30): "110"})

    # 30 Nov 2021 is 8 days after the last NAV before it.
    assert window(series, date(2022, 11, 30), 1) is None


def test_a_month_end_over_a_holiday_reads_the_last_nav_before_it() -> None:
    # 31 Oct 2026 is a Saturday.
    series = navs({date(2025, 10, 31): "100", date(2026, 10, 30): "90"})

    found = window(series, date(2026, 10, 31), 1)

    assert found is not None
    assert (found.end, found.cagr) == (date(2026, 10, 30), Decimal("-0.1"))


def test_window_ends_are_the_month_ends_of_the_last_five_years() -> None:
    ends = month_ends(date(2026, 11, 20))

    assert len(ends) == 60
    assert (ends[0], ends[-1]) == (date(2021, 11, 30), date(2026, 10, 31))
    assert month_ends(date(2026, 10, 31))[-1] == date(2026, 10, 31)


def test_a_leap_day_starts_its_window_on_the_28th() -> None:
    assert years_before(date(2024, 2, 29), 1) == date(2023, 2, 28)
    assert years_before(date(2028, 2, 29), 4) == date(2024, 2, 29)


def test_windows_skip_a_gap_and_the_months_before_history() -> None:
    # Weekday NAVs from 1 Jan 2025, rising 1 a day, with nothing in June 2025.
    points: dict[date, str] = {}
    day, value = date(2025, 1, 1), 100
    while day <= date(2026, 11, 20):
        if day.weekday() < 5 and not (date(2025, 6, 1) <= day <= date(2025, 6, 30)):
            points[day] = str(value)
        value += 1
        day += timedelta(days=1)

    ends = [w.end_for for w in rolling_windows(navs(points), date(2026, 11, 20), 1)]

    # From Jan 2026 (Dec 2025's start, 31 Dec 2024, has no NAV), less June 2026, whose start
    # falls in the gap.
    assert ends == [
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 31),
        date(2026, 4, 30),
        date(2026, 5, 31),
        date(2026, 7, 31),
        date(2026, 8, 31),
        date(2026, 9, 30),
        date(2026, 10, 31),
    ]


def test_percentiles_interpolate_between_ranks() -> None:
    values = [Decimal(n) for n in range(1, 11)]

    assert percentile(values, Decimal("0.1")) == Decimal("1.9")
    assert percentile(values, Decimal("0.5")) == Decimal("5.5")
    assert percentile(values, Decimal("0.9")) == Decimal("9.1")
    assert percentile([Decimal(7)], Decimal("0.9")) == Decimal(7)


def test_a_distribution_needs_twelve_windows() -> None:
    assert distribution([Decimal(1)] * 11) is None
    spread = distribution([Decimal(n) for n in range(12)])
    assert spread is not None
    assert (spread.p10, spread.median, spread.p90) == (
        Decimal("1.1"),
        Decimal("5.5"),
        Decimal("9.9"),
    )


@pytest.mark.parametrize(
    ("option", "expected"),
    [
        ("Growth", False),
        ("GROWTH OPTION", False),
        (None, False),
        ("IDCW", True),
        ("Monthly IDCW Option", True),
        ("Payout of Income Distribution cum capital withdrawal option", True),
        ("Bonus Option", True),
        ("Dividend Reinvestment", True),
    ],
)
def test_options_that_pay_out_are_told_apart(option: str | None, expected: bool) -> None:
    assert pays_out(option) is expected
