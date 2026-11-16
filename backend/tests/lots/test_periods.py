import itertools
import random
from datetime import date, timedelta

import pytest

from alphapulse.lots.periods import (
    add_months,
    days_to_long_term,
    elss_locked_until,
    first_long_term_date,
    is_long_term,
    months_held,
)


@pytest.mark.parametrize(
    ("acquired_on", "months", "expected"),
    [
        (date(2024, 3, 15), 12, date(2025, 3, 16)),
        (date(2024, 2, 29), 12, date(2025, 3, 1)),
        (date(2024, 2, 28), 12, date(2025, 3, 1)),
        (date(2023, 2, 28), 12, date(2024, 2, 29)),
        (date(2024, 1, 31), 12, date(2025, 2, 1)),
        (date(2024, 1, 30), 13, date(2025, 3, 1)),
        (date(2025, 1, 31), 1, date(2025, 3, 1)),
        (date(2024, 1, 31), 1, date(2024, 3, 1)),
        (date(2024, 3, 31), 12, date(2025, 4, 1)),
        (date(2024, 4, 30), 12, date(2025, 5, 1)),
        (date(2024, 12, 31), 12, date(2026, 1, 1)),
        (date(2024, 3, 15), 24, date(2026, 3, 16)),
        (date(2024, 2, 29), 24, date(2026, 3, 1)),
        (date(2022, 2, 28), 24, date(2024, 2, 29)),
    ],
)
def test_first_long_term_date(acquired_on: date, months: int, expected: date) -> None:
    assert first_long_term_date(acquired_on, months) == expected
    assert is_long_term(acquired_on, expected, months)
    assert not is_long_term(acquired_on, expected - timedelta(days=1), months)


def test_a_sale_on_the_anniversary_is_not_more_than_twelve_months() -> None:
    bought = date(2024, 3, 15)
    assert months_held(bought, date(2025, 3, 15)) == 12
    assert not is_long_term(bought, date(2025, 3, 15), 12)
    assert is_long_term(bought, date(2025, 3, 16), 12)


@pytest.mark.parametrize(
    ("acquired_on", "sold_on", "expected"),
    [
        (date(2024, 3, 15), date(2024, 3, 15), 0),
        (date(2024, 3, 15), date(2024, 4, 14), 0),
        (date(2024, 3, 15), date(2024, 4, 15), 1),
        (date(2024, 1, 31), date(2024, 2, 28), 0),
        (date(2024, 1, 31), date(2024, 2, 29), 1),
        (date(2025, 1, 31), date(2025, 2, 28), 1),
        (date(2024, 2, 29), date(2025, 2, 28), 12),
        (date(2024, 2, 29), date(2025, 2, 27), 11),
        (date(2024, 3, 31), date(2024, 4, 30), 1),
        (date(2024, 3, 31), date(2025, 3, 30), 11),
    ],
)
def test_months_held(acquired_on: date, sold_on: date, expected: int) -> None:
    assert months_held(acquired_on, sold_on) == expected


def test_months_held_rejects_a_sale_before_acquisition() -> None:
    with pytest.raises(ValueError, match="before acquisition"):
        months_held(date(2024, 3, 15), date(2024, 3, 14))


def test_days_to_long_term_counts_down_to_zero() -> None:
    bought = date(2024, 3, 15)
    assert days_to_long_term(bought, date(2025, 3, 14), 12) == 2
    assert days_to_long_term(bought, date(2025, 3, 15), 12) == 1
    assert days_to_long_term(bought, date(2025, 3, 16), 12) == 0
    assert days_to_long_term(bought, date(2026, 1, 1), 12) == 0
    assert days_to_long_term(bought, bought, 12) == 366


@pytest.mark.parametrize(
    ("acquired_on", "expected"),
    [
        (date(2023, 1, 10), date(2026, 1, 10)),
        (date(2024, 2, 29), date(2027, 2, 28)),
        (date(2023, 8, 31), date(2026, 8, 31)),
    ],
)
def test_elss_lock_is_three_calendar_years(acquired_on: date, expected: date) -> None:
    assert elss_locked_until(acquired_on) == expected


def random_dates(seed: int, count: int) -> list[date]:
    rng = random.Random(seed)  # noqa: S311
    start = date(2015, 1, 1)
    return [start + timedelta(days=rng.randrange(0, 365 * 12)) for _ in range(count)]


@pytest.mark.parametrize("threshold", [1, 12, 24, 36])
def test_long_term_flips_exactly_once(threshold: int) -> None:
    for acquired_on in random_dates(threshold, 500):
        first = first_long_term_date(acquired_on, threshold)
        day_before = first - timedelta(days=1)
        assert months_held(acquired_on, day_before) == threshold
        assert not is_long_term(acquired_on, day_before, threshold)
        assert is_long_term(acquired_on, first, threshold)
        assert months_held(acquired_on, first) >= threshold
        assert days_to_long_term(acquired_on, day_before, threshold) == 1
        assert days_to_long_term(acquired_on, first, threshold) == 0


def test_a_later_purchase_never_turns_long_term_earlier() -> None:
    days = sorted(random_dates(7, 2000))
    for earlier, later in itertools.pairwise(days):
        for threshold in (12, 24):
            assert first_long_term_date(earlier, threshold) <= first_long_term_date(
                later, threshold
            )


def test_months_held_round_trips_through_add_months() -> None:
    rng = random.Random(11)  # noqa: S311
    for acquired_on in random_dates(3, 500):
        months = rng.randrange(0, 60)
        assert months_held(acquired_on, add_months(acquired_on, months)) == months
