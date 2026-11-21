"""The sell preview with an exit load entered, against a hand calculation.

The clock is 20 Nov 2026 16:00 IST. An equity-oriented fund, its class confirmed, charges 1%
within 12 months of allotment and 0.5% within 24 months, nil after. Two lots of 100 units at
₹10 straddle the first tier's end on the sale date: one allotted 19 Nov 2025, past 12 months,
and one allotted 20 Nov 2025, whose 12 months end on the sale date itself.
"""

from datetime import date

import pytest
from ledger_seed import BUY, ELSS_CODE, NOW, D, entry, folio, fund, nav, scheme
from sqlalchemy.orm import Session

from alphapulse.models import Account
from alphapulse.models.enums import ExitLoadUnit, SchemeTaxClass, TaxTerm
from alphapulse.tax.exit_loads import Schedule, Tier, set_schedule
from alphapulse.tax.preview import Preview, preview
from alphapulse.tax.rules import sync_tax_rules
from alphapulse.tax.schemes import set_override

CODE = ELSS_CODE + 1


@pytest.fixture
def units(session: Session) -> Account:
    sync_tax_rules(session, now=NOW)
    row = scheme(
        session, CODE, "Flexi Cap Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, None, "Equity Scheme"
    )
    nav(session, row, date(2026, 11, 19), "12")
    set_override(
        session, CODE, SchemeTaxClass.EQUITY_ORIENTED_FUND, "Checked the document.", now=NOW
    )
    account = folio(session)
    fund(session, account, CODE, entry(BUY, date(2025, 11, 19), "100", "10", stt_paid=False))
    fund(session, account, CODE, entry(BUY, date(2025, 11, 20), "100", "10", stt_paid=False))
    return account


def enter_load(session: Session) -> None:
    set_schedule(
        session,
        CODE,
        Schedule(
            unit=ExitLoadUnit.MONTHS,
            tiers=(Tier(12, D(1)), Tier(24, D("0.5"))),
            document_url="https://example.com/sid.pdf",
            checked_on=date(2026, 11, 20),
            note=None,
        ),
        now=NOW,
    )


def sell(session: Session, account: Account, quantity: str) -> Preview:
    return preview(
        session,
        account_id=account.id,
        target_key=str(CODE),
        quantity=D(quantity),
        sale_date=None,
        price=None,
        now=NOW,
    )


def test_without_a_schedule_the_gain_has_no_load(session: Session, units: Account) -> None:
    found = sell(session, units, "200")

    assert found.exit_load is None
    assert found.load_waiting == ()
    assert [lot.load for lot in found.worked.lots] == [None, None]
    assert found.worked.exit_load == D(0)
    # 1,200 - 1,000 on each lot.
    assert [lot.item.gain for lot in found.worked.lots] == [D(200), D(200)]


def test_each_lot_pays_its_own_tier_and_the_load_comes_off_its_gain(
    session: Session, units: Account
) -> None:
    enter_load(session)

    found = sell(session, units, "200")

    # Proceeds 200 x ₹12 = 2,400, shared 1,200 to each lot.
    assert found.proceeds == D("2400.0000")
    older, newer = found.worked.lots
    # Allotted 19 Nov 2025: 12 months ended 19 Nov 2026, so 0.5% within 24 months: ₹6. It
    # drops to nil from 20 Nov 2027, 365 days on.
    assert older.load is not None
    assert (older.load.applied.percent, older.load.amount) == (D("0.5"), D("6.0000"))
    assert (older.load.applied.changes_on, older.load.days_to_change) == (date(2027, 11, 20), 365)
    assert older.load.next_amount == D("0.0000")
    # Allotted 20 Nov 2025: its 12 months end today, so 1%: ₹12. 0.5% (₹6) from tomorrow.
    assert newer.load is not None
    assert (newer.load.applied.percent, newer.load.amount) == (D(1), D("12.0000"))
    assert (newer.load.applied.changes_on, newer.load.days_to_change) == (date(2026, 11, 21), 1)
    assert newer.load.next_amount == D("6.0000")
    assert found.worked.exit_load == D(18)
    # Gain is the consideration net of the load, less cost: 1,200 - 6 - 1,000 and
    # 1,200 - 12 - 1,000.
    assert (older.item.gain, newer.item.gain) == (D(194), D(188))
    # The older lot is long-term (from 20 Nov 2026), inside the 1.25 lakh exemption, so no tax.
    # The newer is short-term: 20% of 188 = 37.6, cess 4% = 1.504, total 39.104.
    assert (older.item.term.term, newer.item.term.term) == (TaxTerm.LONG, TaxTerm.SHORT)
    assert found.worked.estimate.total == D("39.1040")


def test_waiting_lines_show_the_load_and_the_tax_at_the_same_price(
    session: Session, units: Account
) -> None:
    enter_load(session)

    found = sell(session, units, "200")

    first, second = found.load_waiting
    assert (first.on, first.days, first.load_now, first.load_then, first.change) == (
        date(2026, 11, 21),
        1,
        D(12),
        D(6),
        D(-6),
    )
    assert len(first.lots) == 1 and "20 Nov 2025" in first.lots[0]
    assert (second.on, second.days, second.change) == (date(2027, 11, 20), 365, D(-6))
    # Tomorrow the newer lot is long-term and pays 0.5%: gain 194, exempt, so tax falls to 0.
    (wait,) = found.waiting
    assert (wait.on, wait.total_now, wait.total_then, wait.change) == (
        date(2026, 11, 21),
        D("39.1040"),
        D(0),
        D("-39.1040"),
    )


def test_a_partial_sale_pays_the_load_only_on_the_lot_it_reaches(
    session: Session, units: Account
) -> None:
    enter_load(session)

    found = sell(session, units, "150")

    # FIFO: all 100 of the older lot (₹1,200, 0.5% = ₹6) and 50 of the newer (₹600, 1% = ₹6).
    assert [lot.load.amount for lot in found.worked.lots if lot.load] == [D(6), D(6)]
    assert found.worked.exit_load == D(12)
