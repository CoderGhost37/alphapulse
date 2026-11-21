"""Exit load schedules: the tier that applies on a redemption date, and entering, replacing and
clearing a schedule, each audited.
"""

from datetime import date
from decimal import Decimal

import pytest
from ledger_seed import LIQUID_CODE, NOW, scheme
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.ledger.errors import InvalidEntryError, NotFoundError
from alphapulse.models import AuditLog, ExitLoadTier
from alphapulse.models.enums import ExitLoadUnit, SchemeTaxClass
from alphapulse.tax.exit_loads import (
    Schedule,
    Tier,
    applied,
    clear_schedule,
    load_amount,
    schedule_of,
    set_schedule,
)

D = Decimal
URL = "https://example.com/sid.pdf"
DAYS, MONTHS = ExitLoadUnit.DAYS, ExitLoadUnit.MONTHS


def schedule(unit: ExitLoadUnit, *tiers: tuple[int, str], note: str | None = None) -> Schedule:
    return Schedule(
        unit=unit,
        tiers=tuple(Tier(within, D(percent)) for within, percent in tiers),
        document_url=URL,
        checked_on=date(2026, 11, 20),
        note=note,
    )


def test_a_day_tier_includes_its_last_day() -> None:
    one_year = schedule(DAYS, (365, "1"))
    bought = date(2025, 11, 20)

    on_the_day = applied(one_year, bought, date(2026, 11, 20))
    after = applied(one_year, bought, date(2026, 11, 21))

    # 20 Nov 2025 plus 365 days is 20 Nov 2026, the last day of the tier.
    assert (on_the_day.percent, on_the_day.ends_on, on_the_day.changes_on) == (
        D(1),
        date(2026, 11, 20),
        date(2026, 11, 21),
    )
    assert on_the_day.next_percent == D(0)
    assert (after.tier, after.percent, after.ends_on, after.next_percent) == (
        None,
        D(0),
        None,
        None,
    )


def test_a_day_tier_counts_days_across_a_leap_year() -> None:
    one_year = schedule(DAYS, (365, "1"))
    # 2028 is a leap year, so 365 days after 1 Mar 2027 is 29 Feb 2028.
    assert applied(one_year, date(2027, 3, 1), date(2028, 2, 29)).percent == D(1)
    assert applied(one_year, date(2027, 3, 1), date(2028, 3, 1)).percent == D(0)


def test_month_tiers_end_on_the_same_day_or_the_month_end() -> None:
    graded = schedule(MONTHS, (12, "1"), (24, "0.5"))

    assert applied(graded, date(2025, 1, 15), date(2026, 1, 15)).percent == D(1)
    second = applied(graded, date(2025, 1, 15), date(2026, 1, 16))
    assert (second.percent, second.tier, second.ends_on, second.next_percent) == (
        D("0.5"),
        Tier(24, D("0.5")),
        date(2027, 1, 15),
        D(0),
    )
    assert applied(graded, date(2025, 1, 15), date(2027, 1, 16)).percent == D(0)
    # 12 months after 29 Feb 2024 ends on 28 Feb 2025.
    assert applied(graded, date(2024, 2, 29), date(2025, 2, 28)).percent == D(1)
    assert applied(graded, date(2024, 2, 29), date(2025, 3, 1)).percent == D("0.5")


def test_graded_day_tiers_pick_the_first_that_covers_the_redemption() -> None:
    liquid = schedule(DAYS, (1, "0.007"), (2, "0.0065"), (6, "0.0045"))
    bought = date(2026, 11, 2)

    assert [applied(liquid, bought, date(2026, 11, day)).percent for day in (2, 3, 4, 8, 9)] == [
        D("0.007"),
        D("0.007"),
        D("0.0065"),
        D("0.0045"),
        D(0),
    ]


def test_the_load_is_half_to_even_at_four_places() -> None:
    # 1234.5678 x 0.0045% = 0.05555555... rounds to 0.0556.
    assert load_amount(D("1234.5678"), D("0.0045")) == D("0.0556")
    assert load_amount(D("1200"), D("1")) == D("12.0000")


@pytest.fixture
def liquid(session: Session) -> int:
    scheme(session, LIQUID_CODE, "Liquid Fund", SchemeTaxClass.SPECIFIED_DEBT_FUND, None)
    return LIQUID_CODE


def audits(session: Session) -> list[AuditLog]:
    return list(
        session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "exit_load_schedule")
            .order_by(AuditLog.id)
        )
    )


def test_entering_replacing_and_clearing_are_audited(session: Session, liquid: int) -> None:
    entered = schedule(MONTHS, (12, "1"), (24, "0.5"), note="10% of units free each year.")

    found, stored = set_schedule(session, liquid, entered, now=NOW)
    assert stored.tiers == (Tier(12, D(1)), Tier(24, D("0.5")))
    assert stored.describe() == "1% within 12 months; 0.5% within 24 months; nil after 24 months."
    # The same values again change nothing.
    set_schedule(session, liquid, entered, now=NOW)
    set_schedule(session, liquid, schedule(MONTHS, (12, "1")), now=NOW)
    clear_schedule(session, liquid, now=NOW)

    rows = audits(session)
    assert [row.action for row in rows] == ["exit_load_set", "exit_load_set", "exit_load_clear"]
    assert rows[0].before is None
    assert rows[0].after == {
        "amfi_code": liquid,
        "unit": "months",
        "tiers": [{"within": 12, "load_percent": "1"}, {"within": 24, "load_percent": "0.5"}],
        "document_url": URL,
        "checked_on": "2026-11-20",
        "note": "10% of units free each year.",
    }
    assert rows[1].before == rows[0].after
    assert rows[1].after is not None and len(rows[1].after["tiers"]) == 1
    assert rows[2].after is None
    assert schedule_of(session, found.id) is None
    assert session.scalars(select(ExitLoadTier)).all() == []


@pytest.mark.parametrize(
    ("entered", "message"),
    [
        (schedule(DAYS), "at least one tier"),
        (schedule(DAYS, (0, "1")), "from 1 to 3660 days"),
        (schedule(MONTHS, (121, "1")), "from 1 to 120 months"),
        (schedule(DAYS, (365, "0")), "above 0%"),
        (schedule(DAYS, (365, "1.00005")), "more than 4 decimal places"),
        (schedule(DAYS, (365, "1"), (365, "0.5")), "must be longer than tier 1's"),
        (schedule(DAYS, (30, "1"), (365, "1")), "must be below tier 1's"),
    ],
)
def test_a_wrong_schedule_is_refused_with_the_reason(
    session: Session, liquid: int, entered: Schedule, message: str
) -> None:
    with pytest.raises(InvalidEntryError, match=message):
        set_schedule(session, liquid, entered, now=NOW)
    assert audits(session) == []


def test_the_link_and_the_checked_date_are_checked(session: Session, liquid: int) -> None:
    base = schedule(DAYS, (365, "1"))
    with pytest.raises(InvalidEntryError, match="web address"):
        set_schedule(
            session,
            liquid,
            Schedule(base.unit, base.tiers, "sid.pdf", base.checked_on, None),
            now=NOW,
        )
    with pytest.raises(InvalidEntryError, match="after today"):
        set_schedule(
            session, liquid, Schedule(base.unit, base.tiers, URL, date(2026, 11, 21), None), now=NOW
        )
    with pytest.raises(InvalidEntryError, match="Keep it to 500"):
        set_schedule(
            session,
            liquid,
            Schedule(base.unit, base.tiers, URL, base.checked_on, "x" * 501),
            now=NOW,
        )


def test_an_unknown_scheme_or_a_missing_schedule_is_not_found(
    session: Session, liquid: int
) -> None:
    with pytest.raises(NotFoundError, match="No scheme has the AMFI code 1"):
        set_schedule(session, 1, schedule(DAYS, (365, "1")), now=NOW)
    with pytest.raises(NotFoundError, match="No exit load is entered"):
        clear_schedule(session, liquid, now=NOW)
