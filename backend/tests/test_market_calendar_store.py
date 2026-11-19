"""Loading holiday data into Postgres and reading it back. Every date here is made up."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.market_calendar import Calendar, CalendarEntry, Holiday, SpecialSession
from alphapulse.market_calendar_store import (
    delete_market_day,
    import_holiday_list,
    load_calendar,
    parse_holiday_csv,
    set_market_day,
)
from alphapulse.models import MarketCalendarYear
from alphapulse.models.enums import Source

FETCHED = datetime(2026, 11, 16, 8, 0, tzinfo=UTC)
FRI_20, MON_23, FRI_27 = date(2026, 11, 20), date(2026, 11, 23), date(2026, 11, 27)
MUHURAT = SpecialSession(
    date(2026, 11, 9),
    "test muhurat",
    datetime(2026, 11, 9, 18, 0, tzinfo=IST),
    datetime(2026, 11, 9, 19, 0, tzinfo=IST),
)


def load(engine: Engine) -> Calendar:
    with Session(engine) as session:
        return load_calendar(session)


def import_2026(engine: Engine, entries: list[CalendarEntry], source: Source) -> None:
    with Session(engine) as session:
        import_holiday_list(session, 2026, entries, source, FETCHED)
        session.commit()


def enter_by_hand(engine: Engine, entry: CalendarEntry) -> None:
    with Session(engine) as session:
        set_market_day(session, entry, FETCHED)
        session.commit()


def test_an_empty_table_answers_by_weekday_and_reports_the_year_missing(
    clean_ops: Engine,
) -> None:
    calendar = load(clean_ops)
    assert calendar.is_trading_day(FRI_20)
    assert calendar.years_missing_holidays(date(2026, 11, 16)) == [2026]


def test_an_imported_year_is_loaded_with_its_holidays_and_special_sessions(
    clean_ops: Engine,
) -> None:
    import_2026(clean_ops, [Holiday(FRI_20, "test holiday"), MUHURAT], Source.UPSTOX)

    calendar = load(clean_ops)
    assert not calendar.is_trading_day(FRI_20)
    assert calendar.is_open(datetime(2026, 11, 9, 18, 30, tzinfo=IST))
    assert calendar.years_missing_holidays(date(2026, 11, 16)) == []


def test_a_reimport_replaces_that_sources_rows_for_the_year(clean_ops: Engine) -> None:
    import_2026(clean_ops, [Holiday(FRI_20, "test holiday")], Source.UPSTOX)
    import_2026(clean_ops, [Holiday(FRI_27, "test holiday")], Source.UPSTOX)

    calendar = load(clean_ops)
    assert calendar.is_trading_day(FRI_20)
    assert not calendar.is_trading_day(FRI_27)


def test_loading_the_list_already_stored_writes_nothing_and_keeps_when_it_was_loaded(
    clean_ops: Engine,
) -> None:
    enter_by_hand(clean_ops, Holiday(MON_23, "entered by hand"))
    listed: list[CalendarEntry] = [Holiday(FRI_20, "test holiday"), MUHURAT, Holiday(MON_23, "x")]
    later, latest = FETCHED + timedelta(days=1), FETCHED + timedelta(days=2)

    def reload(entries: list[CalendarEntry], at: datetime) -> tuple[int, datetime]:
        with Session(clean_ops) as session, session.begin():
            written = import_holiday_list(session, 2026, entries, Source.UPSTOX, at)
            return written, session.get_one(MarketCalendarYear, 2026).fetched_at

    assert reload(listed, FETCHED) == (2, FETCHED)
    assert reload(listed, later) == (0, FETCHED)
    assert reload(listed[:1], latest) == (1, latest)
    assert load(clean_ops).entries == {
        FRI_20: Holiday(FRI_20, "test holiday"),
        MON_23: Holiday(MON_23, "entered by hand"),
    }


def test_a_manual_entry_survives_a_later_import(clean_ops: Engine) -> None:
    enter_by_hand(clean_ops, Holiday(MON_23, "entered by hand"))
    sync_says_open = SpecialSession(
        MON_23,
        "from the sync",
        datetime(2026, 11, 23, 9, 15, tzinfo=IST),
        datetime(2026, 11, 23, 15, 30, tzinfo=IST),
    )
    import_2026(clean_ops, [sync_says_open], Source.UPSTOX)
    import_2026(clean_ops, [], Source.UPSTOX)

    assert load(clean_ops).entries[MON_23] == Holiday(MON_23, "entered by hand")
    with Session(clean_ops) as session:
        assert delete_market_day(session, MON_23)
        assert not delete_market_day(session, MON_23)
        session.commit()
    assert load(clean_ops).is_trading_day(MON_23)


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        ([Holiday(date(2027, 1, 26), "test holiday")], "days outside 2026: 2027-01-26"),
        ([Holiday(FRI_20, "a"), Holiday(FRI_20, "b")], "days listed twice: 2026-11-20"),
    ],
)
def test_an_import_refuses_days_that_do_not_belong_to_its_year(
    clean_ops: Engine, entries: list[CalendarEntry], message: str
) -> None:
    with Session(clean_ops) as session, pytest.raises(ValueError, match=message):
        import_holiday_list(session, 2026, entries, Source.MANUAL, FETCHED)


def test_a_csv_lists_holidays_and_special_sessions_in_ist() -> None:
    text = (
        "date,description,opens,closes\n"
        "2026-11-20,test holiday,,\n"
        "2026-11-09,test muhurat,18:00,19:00\n"
    )
    assert parse_holiday_csv(text) == [Holiday(FRI_20, "test holiday"), MUHURAT]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("day,name\n2026-11-20,x\n", "expected the header"),
        ("date,description,opens,closes\n2026-11-20,x,,\n2026-11-31,y,,\n", "line 3"),
        ("date,description,opens,closes\n2026-11-09,x,18:00,7pm\n", "line 2"),
    ],
)
def test_a_malformed_csv_is_refused_with_its_line(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_holiday_csv(text)
