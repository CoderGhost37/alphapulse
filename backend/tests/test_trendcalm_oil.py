"""Brent in rupees against a year earlier: the ratio, the month it is for, and the revision
each value is read at."""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import Engine
from sqlalchemy.orm import Session
from trendcalm_seed import fred

from alphapulse.trendcalm import oil, store

OCT_25, SEP_26, OCT_26 = date(2025, 10, 1), date(2026, 9, 1), date(2026, 10, 1)


def test_the_ratio_is_a_barrel_in_rupees_over_the_same_a_year_before() -> None:
    brent = {OCT_25: Decimal("64"), OCT_26: Decimal("120")}
    rupees = {OCT_25: Decimal("88"), OCT_26: Decimal("97.6")}

    found = oil.reading(brent, rupees)

    assert found == oil.Oil(OCT_26, OCT_25, (120 * 97.6) / (64 * 88))


def test_the_month_is_the_latest_that_both_series_and_the_year_before_have() -> None:
    brent = {date(2025, 9, 1): Decimal("70"), OCT_25: Decimal("64"), SEP_26: Decimal("105")}
    rupees = {
        date(2025, 9, 1): Decimal("88"),
        OCT_25: Decimal("88"),
        SEP_26: Decimal("96"),
        # The rupee's October is out before Brent's.
        OCT_26: Decimal("97.6"),
    }

    found = oil.reading(brent, rupees)

    assert found is not None
    assert (found.month, found.year_before) == (SEP_26, date(2025, 9, 1))
    assert found.ratio == (105 * 96) / (70 * 88)


def test_there_is_no_reading_without_a_month_and_the_year_before_in_both_series() -> None:
    assert oil.reading({}, {}) is None
    assert oil.reading({OCT_26: Decimal("120")}, {OCT_26: Decimal("97.6")}) is None
    assert (
        oil.reading(
            {OCT_25: Decimal("64"), OCT_26: Decimal("120")},
            {OCT_26: Decimal("97.6")},
        )
        is None
    )


def test_the_stored_reading_takes_each_months_latest_revision(clean_ops: Engine) -> None:
    first, revised = datetime(2026, 11, 5, tzinfo=UTC), datetime(2026, 11, 20, tzinfo=UTC)
    with Session(clean_ops) as session:
        fred(
            session,
            oil.BRENT,
            [(OCT_25, "64", first), (OCT_26, "100", first), (OCT_26, "120", revised)],
        )
        fred(session, oil.RUPEES_PER_DOLLAR, [(OCT_25, "88", first), (OCT_26, "97.6", first)])

        found = store.oil_reading(session)

    assert found == oil.Oil(OCT_26, OCT_25, (120 * 97.6) / (64 * 88))


def test_the_stored_reading_is_none_before_fred_is_read(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        assert store.oil_reading(session) is None
