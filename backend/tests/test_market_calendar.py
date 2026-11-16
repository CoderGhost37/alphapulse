"""The calendar's date maths. Every holiday here is made up for the test."""

from datetime import UTC, date, datetime, time, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from alphapulse.clock import IST
from alphapulse.market_calendar import Calendar, Holiday, SpecialSession


def ist(day: date, hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm, ss), IST)


def holidays(*days: str) -> Calendar:
    return Calendar.of([Holiday(date.fromisoformat(d), "test holiday") for d in days])


def special(day: str, opens: tuple[int, int], closes: tuple[int, int]) -> SpecialSession:
    on = date.fromisoformat(day)
    return SpecialSession(on, "test special session", ist(on, *opens), ist(on, *closes))


THU, FRI, SAT, SUN, MON, TUE = (date(2026, 11, d) for d in (19, 20, 21, 22, 23, 24))


def test_a_friday_holiday_bridges_thursday_to_monday() -> None:
    calendar = holidays("2026-11-20")
    assert not calendar.is_trading_day(FRI)
    assert calendar.next_trading_day(THU) == MON
    assert calendar.previous_trading_day(MON) == THU


def test_a_monday_holiday_bridges_friday_to_tuesday() -> None:
    calendar = holidays("2026-11-23")
    assert calendar.next_trading_day(FRI) == TUE
    assert calendar.previous_trading_day(TUE) == FRI


def test_consecutive_holidays_are_skipped_together() -> None:
    calendar = holidays("2026-11-26", "2026-11-27")
    assert calendar.next_trading_day(date(2026, 11, 25)) == date(2026, 11, 30)
    assert calendar.previous_trading_day(date(2026, 11, 30)) == date(2026, 11, 25)


def test_trading_days_carry_across_a_year_boundary() -> None:
    assert Calendar.of().next_trading_day(date(2027, 12, 31)) == date(2028, 1, 3)
    assert Calendar.of().previous_trading_day(date(2028, 1, 3)) == date(2027, 12, 31)
    with_new_years_eve_off = holidays("2027-12-31")
    assert with_new_years_eve_off.previous_trading_day(date(2028, 1, 3)) == date(2027, 12, 30)


def test_weekends_are_closed_unless_a_special_session_opens_them() -> None:
    saturday_session = Calendar.of([special("2026-11-21", (9, 15), (15, 30))])
    assert not Calendar.of().is_trading_day(SAT)
    assert saturday_session.is_trading_day(SAT)
    assert not saturday_session.is_trading_day(SUN)
    assert saturday_session.next_trading_day(FRI) == SAT


def test_the_regular_session_opens_at_0915_and_closes_at_1530_ist() -> None:
    calendar = Calendar.of()
    assert not calendar.is_open(ist(MON, 9, 14, 59))
    assert calendar.is_open(ist(MON, 9, 15))
    assert calendar.is_open(ist(MON, 15, 29, 59))
    assert not calendar.is_open(ist(MON, 15, 30))
    assert calendar.is_open(datetime(2026, 11, 23, 3, 45, tzinfo=UTC))
    assert not calendar.is_open(ist(SAT, 11, 0))


def test_a_muhurat_session_opens_a_holiday_for_its_own_hour() -> None:
    muhurat = special("2026-11-09", (18, 0), (19, 0))
    calendar = Calendar.of([muhurat])
    diwali = muhurat.day
    assert not calendar.is_open(ist(diwali, 10, 0))
    assert calendar.is_open(ist(diwali, 18, 30))
    session = calendar.next_session(ist(diwali, 8, 0))
    assert (session.opens_at, session.closes_at) == (muhurat.opens_at, muhurat.closes_at)
    assert session.special == "test special session"


def test_next_session_is_the_current_one_until_it_closes() -> None:
    calendar = Calendar.of()
    assert calendar.next_session(ist(FRI, 8, 0)).day == FRI
    assert calendar.next_session(ist(FRI, 12, 0)).day == FRI
    after_close = calendar.next_session(ist(FRI, 15, 30))
    assert (after_close.day, after_close.opens_at) == (MON, ist(MON, 9, 15))


def test_a_naive_instant_is_refused() -> None:
    with pytest.raises(ValueError, match="naive"):
        Calendar.of().is_open(datetime(2026, 11, 23, 10, 0))  # noqa: DTZ001


def test_a_year_without_a_holiday_list_is_reported() -> None:
    empty = Calendar.of()
    loaded = Calendar.of(loaded_years=[2026])
    assert empty.years_missing_holidays(date(2026, 11, 16)) == [2026]
    assert empty.years_missing_holidays(date(2026, 12, 1)) == [2026, 2027]
    assert loaded.years_missing_holidays(date(2026, 11, 16)) == []
    assert loaded.years_missing_holidays(date(2026, 12, 1)) == [2027]


FIRST, LAST = date(2025, 12, 1), date(2028, 1, 31)
days = st.dates(min_value=FIRST, max_value=LAST)


@st.composite
def calendars(draw: st.DrawFn) -> tuple[Calendar, set[date], set[date]]:
    """A calendar plus the holidays and special-session days it was built from."""
    closed = draw(st.sets(days, max_size=60))
    opened = draw(st.sets(days, max_size=10)) - closed
    entries = [Holiday(d, "test holiday") for d in closed] + [
        SpecialSession(d, "test special session", ist(d, 18, 0), ist(d, 19, 0)) for d in opened
    ]
    return Calendar.of(entries), closed, opened


def trades(day: date, closed: set[date], opened: set[date]) -> bool:
    return day in opened or (day.weekday() < 5 and day not in closed)


@given(calendars(), days)
def test_next_trading_day_is_the_first_trading_day_after(
    built: tuple[Calendar, set[date], set[date]], day: date
) -> None:
    calendar, closed, opened = built
    following = calendar.next_trading_day(day)
    assert following > day
    assert trades(following, closed, opened)
    between = (day + timedelta(days=n) for n in range(1, (following - day).days))
    assert not any(trades(d, closed, opened) for d in between)


@given(calendars(), days)
def test_previous_trading_day_is_the_last_trading_day_before(
    built: tuple[Calendar, set[date], set[date]], day: date
) -> None:
    calendar, closed, opened = built
    preceding = calendar.previous_trading_day(day)
    assert preceding < day
    assert trades(preceding, closed, opened)
    between = (preceding + timedelta(days=n) for n in range(1, (day - preceding).days))
    assert not any(trades(d, closed, opened) for d in between)


@given(calendars(), days)
def test_stepping_back_then_forward_returns_to_a_trading_day(
    built: tuple[Calendar, set[date], set[date]], day: date
) -> None:
    calendar, closed, opened = built
    assert calendar.is_trading_day(day) == trades(day, closed, opened)
    if calendar.is_trading_day(day):
        assert calendar.next_trading_day(calendar.previous_trading_day(day)) == day


@given(calendars(), days, st.integers(min_value=0, max_value=24 * 60 - 1))
def test_the_market_is_open_only_inside_that_days_session(
    built: tuple[Calendar, set[date], set[date]], day: date, minute: int
) -> None:
    calendar, closed, opened = built
    at = ist(day, minute // 60, minute % 60)
    if day in opened:
        expected = time(18, 0) <= at.time() < time(19, 0)
    else:
        expected = trades(day, closed, opened) and time(9, 15) <= at.time() < time(15, 30)
    assert calendar.is_open(at) == expected
    assert calendar.is_open(at.astimezone(UTC)) == expected
