"""Which days start a series' periods, by its grain and the month its years start in."""

from datetime import date

import pytest

from alphapulse.macro.catalogue import SeriesSpec
from alphapulse.models.enums import MacroFrequency, Source


def spec(frequency: MacroFrequency, year_start_month: int = 1) -> SeriesSpec:
    return SeriesSpec(
        source=Source.MOSPI,
        code="test",
        name="A series",
        unit="₹ crore",
        frequency=frequency,
        geography="IND",
        year_start_month=year_start_month,
    )


@pytest.mark.parametrize("month", [0, 13])
def test_a_year_cannot_start_outside_the_calendar(month: int) -> None:
    with pytest.raises(ValueError, match=f"starts its year in month {month}"):
        spec(MacroFrequency.QUARTERLY, month)


@pytest.mark.parametrize(
    ("frequency", "year_start_month", "starts", "does_not_start"),
    [
        (MacroFrequency.ANNUAL, 1, [date(2025, 1, 1)], [date(2025, 4, 1), date(2025, 1, 2)]),
        (MacroFrequency.ANNUAL, 4, [date(2025, 4, 1)], [date(2025, 1, 1), date(2026, 3, 1)]),
        (
            MacroFrequency.QUARTERLY,
            1,
            [date(2026, 1, 1), date(2026, 4, 1), date(2026, 7, 1), date(2026, 10, 1)],
            [date(2026, 2, 1), date(2026, 12, 1), date(2026, 4, 15)],
        ),
        (
            MacroFrequency.QUARTERLY,
            4,
            [date(2025, 4, 1), date(2025, 7, 1), date(2025, 10, 1), date(2026, 1, 1)],
            [date(2026, 3, 1), date(2025, 5, 1), date(2025, 4, 2)],
        ),
        (
            MacroFrequency.QUARTERLY,
            2,
            [date(2026, 2, 1), date(2026, 11, 1)],
            [date(2026, 1, 1), date(2026, 4, 1)],
        ),
        (MacroFrequency.MONTHLY, 1, [date(2026, 9, 1)], [date(2026, 9, 2)]),
        (MacroFrequency.MONTHLY, 4, [date(2026, 2, 1), date(2026, 9, 1)], [date(2026, 9, 30)]),
    ],
)
def test_a_period_starts_on_the_first_of_a_month_counted_from_the_year_start(
    frequency: MacroFrequency,
    year_start_month: int,
    starts: list[date],
    does_not_start: list[date],
) -> None:
    series = spec(frequency, year_start_month)

    assert [series.starts_period(day) for day in starts] == [True] * len(starts)
    assert [series.starts_period(day) for day in does_not_start] == [False] * len(does_not_start)
