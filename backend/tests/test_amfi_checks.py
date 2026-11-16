"""Each NAVAll check passes and fails on the cases the real file produces."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from alphapulse.amfi import checks
from alphapulse.amfi.checks import Outcome
from alphapulse.amfi.store import NavMove
from alphapulse.clock import IST
from alphapulse.market_calendar import Calendar, Holiday

FRIDAY = date(2026, 11, 13)
SUNDAY = date(2026, 11, 15)
MONDAY = date(2026, 11, 16)
NO_HOLIDAYS = Calendar.of(loaded_years=[2026])


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


def move(nav: str, previous: str = "100") -> NavMove:
    return NavMove(1, "Fund", MONDAY, Decimal(nav), FRIDAY, Decimal(previous))


def test_a_business_days_navs_are_due_from_23_00_ist() -> None:
    assert checks.expected_nav_date(at(MONDAY, 22, 59), NO_HOLIDAYS) == FRIDAY
    assert checks.expected_nav_date(at(MONDAY, 23, 0), NO_HOLIDAYS) == MONDAY
    assert checks.expected_nav_date(at(SUNDAY, 23, 30), NO_HOLIDAYS) == FRIDAY
    holiday = Calendar.of([Holiday(MONDAY, "test holiday")], [2026])
    assert checks.expected_nav_date(at(MONDAY, 23, 30), holiday) == FRIDAY
    assert checks.business_date(at(MONDAY, 7, 30), NO_HOLIDAYS) == MONDAY
    assert checks.business_date(at(SUNDAY, 7, 30), NO_HOLIDAYS) == FRIDAY


def test_row_count_passes_within_ten_percent_and_fails_beyond() -> None:
    assert checks.row_count(14_455, 14_000).outcome is Outcome.PASSED
    failed = checks.row_count(12_000, 14_455)
    assert failed.outcome is Outcome.FAILED
    assert failed.details["change"] == "-0.1698"
    assert checks.row_count(None, 14_455).outcome is Outcome.SKIPPED
    assert checks.row_count(14_455, None).outcome is Outcome.SKIPPED


def test_nav_moves_flag_large_moves_without_rejecting_them() -> None:
    assert checks.nav_moves([move("105"), move("91")]).outcome is Outcome.PASSED
    flagged = checks.nav_moves([move("105"), move("85"), move("112")])
    assert flagged.outcome is Outcome.FAILED
    assert flagged.details["flagged"] == 2
    assert [m["change"] for m in flagged.details["largest"]] == ["-0.1500", "0.1200"]
    assert checks.nav_moves(None).outcome is Outcome.SKIPPED


def test_freshness_ignores_sunday_publishers_and_closed_schemes() -> None:
    closed = [date(2018, 12, 31)] * 5_600
    publishing = [FRIDAY] * 8_086 + [SUNDAY] * 712
    result = checks.freshness([*closed, *publishing, None], FRIDAY, [])

    assert result.outcome is Outcome.PASSED
    assert (result.details["fresh"], result.details["publishing"]) == (8_798, 8_798)


def test_freshness_fails_when_most_publishing_schemes_lack_the_expected_day() -> None:
    thursday = FRIDAY - timedelta(days=1)
    result = checks.freshness([FRIDAY] * 700 + [thursday] * 8_000, FRIDAY, [])

    assert result.outcome is Outcome.FAILED
    assert result.details["share"] == "0.0805"
    assert checks.freshness([], FRIDAY, []).outcome is Outcome.FAILED


def test_freshness_works_without_a_holiday_list_and_says_so() -> None:
    result = checks.freshness([FRIDAY] * 10, FRIDAY, [2026])

    assert result.outcome is Outcome.PASSED
    assert "No holiday list is loaded for 2026" in result.summary
    assert result.details["years_without_holidays"] == [2026]


def test_dormant_counts_old_schemes_and_fails_only_on_a_jump() -> None:
    old = [date(2020, 1, 1)] * 300
    latest = [*old, FRIDAY, None]

    first = checks.dormant(latest, FRIDAY, None)
    assert (first.outcome, first.details["dormant"], first.details["without_nav"]) == (
        Outcome.PASSED,
        300,
        1,
    )
    assert checks.dormant(latest, FRIDAY, 250).outcome is Outcome.PASSED
    jumped = checks.dormant(latest, FRIDAY, 150)
    assert jumped.outcome is Outcome.FAILED
    assert "150 went dormant" in jumped.summary
