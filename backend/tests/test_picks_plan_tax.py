"""The tax of a fund picks plan's sales, worked together once, against hand calculations.

The day is 20 Nov 2026, in FY 2026-27. The seeded profile is slab 25%, no surcharge and 4%
cess, with nothing realised. Listed shares are taxed 20% short-term and 12.5% long-term over a
₹1.25 lakh yearly exemption.
"""

from datetime import date, timedelta

import pytest
from ledger_seed import (
    BUY,
    NOW,
    RELIANCE,
    SELL,
    TCS,
    TODAY,
    D,
    close,
    demat,
    entry,
    instrument,
    trade,
)
from picks_seed import groww
from sqlalchemy.orm import Session

from alphapulse.models import Account, Instrument, Transaction
from alphapulse.models.enums import PlanTaxRefusal, Source, TransactionType
from alphapulse.tax.plan import (
    PlannedSale,
    PlanTax,
    no_lots_reason,
    none_estimated_reason,
    plan_tax,
)
from alphapulse.tax.preview import stt_reason
from alphapulse.tax.rules import sync_tax_rules

INFY = "INE009A01021"
HDFCBANK = "INE040A01034"


@pytest.fixture(autouse=True)
def rules(session: Session) -> None:
    sync_tax_rules(session, now=NOW)


@pytest.fixture
def account(session: Session) -> Account:
    return demat(session)


def holding(
    session: Session, account: Account, isin: str, symbol: str, buys: list[tuple[date, str, str]]
) -> Instrument:
    row = instrument(session, isin, symbol)
    for on, quantity, price in buys:
        trade(session, account, isin, entry(BUY, on, quantity, price))
    return row


def synced(session: Session, held: list[tuple[Instrument, str]]) -> None:
    groww(session, TODAY, [(row.id, quantity, None) for row, quantity in held])


def sell(
    session: Session, account: Account, *sales: tuple[Instrument, str, str], on: date = TODAY
) -> PlanTax:
    return plan_tax(
        session,
        account,
        [PlannedSale(row.id, D(quantity), D(price)) for row, quantity, price in sales],
        on,
    )


def test_two_long_term_sales_share_one_yearly_exemption(session: Session, account: Account) -> None:
    tcs = holding(session, account, TCS, "TCS", [(date(2024, 1, 10), "100", "3000")])
    infy = holding(session, account, INFY, "INFY", [(date(2024, 2, 1), "100", "2000")])
    synced(session, [(tcs, "100"), (infy, "100")])

    found = sell(session, account, (tcs, "100", "4500"), (infy, "100", "2500"))

    assert (found.sales[tcs.id].long_gain, found.sales[tcs.id].short_gain) == (D(150000), D(0))
    assert found.sales[infy.id].long_gain == D(50000)
    # 200,000 long-term together, 125,000 of it exempt once: 12.5% of 75,000 = 9,375, cess 375.
    # Each sale given the whole exemption would come to 3,250.
    assert (found.tax, found.exemption_used, found.unestimated) == (D(9750), D(125000), 0)
    assert found.trades_through == date(2024, 2, 1)


def test_a_sale_with_no_lots_is_not_estimated_and_the_rest_still_are(
    session: Session, account: Account
) -> None:
    tcs = holding(session, account, TCS, "TCS", [(date(2024, 1, 10), "100", "3000")])
    hdfc = instrument(session, HDFCBANK, "HDFCBANK")
    synced(session, [(tcs, "100"), (hdfc, "10")])

    found = sell(session, account, (tcs, "100", "4500"), (hdfc, "10", "1700"))

    assert found.sales[hdfc.id].refused == no_lots_reason("HDFCBANK")
    assert found.sales[hdfc.id].refused_kind is PlanTaxRefusal.TRADES
    assert (found.sales[hdfc.id].short_gain, found.sales[hdfc.id].long_gain) == (None, None)
    # TCS alone: 150,000 long-term, 25,000 above the exemption, 3,125 and cess 125.
    assert (found.tax, found.unestimated) == (D(3250), 1)


def test_a_trim_takes_the_oldest_lot_first_and_splits_its_gain_by_term(
    session: Session, account: Account
) -> None:
    tcs = holding(
        session,
        account,
        TCS,
        "TCS",
        [(date(2024, 1, 10), "60", "3000"), (date(2026, 6, 1), "40", "4000")],
    )
    synced(session, [(tcs, "100")])

    found = sell(session, account, (tcs, "70", "4500"))

    # FIFO: all 60 of the 2024 lot (90,000 long-term) and 10 of the 2026 lot (5,000 short-term).
    trim = found.sales[tcs.id]
    assert (trim.long_gain, trim.short_gain, trim.refused) == (D(90000), D(5000), None)
    # The long-term gain is inside the exemption. 20% of 5,000 = 1,000, cess 40.
    assert (found.tax, found.exemption_used) == (D(1040), D(90000))
    # The 2026 lot turns long-term on 2 Jun 2027, beyond 60 days.
    assert (trim.long_term_on, trim.long_term_shares, trim.wait_saves) == (None, None, None)


def test_the_plans_stored_price_is_used_not_the_latest_close(
    session: Session, account: Account
) -> None:
    reliance = instrument(session, RELIANCE, "RELIANCE")
    close(session, reliance, date(2026, 11, 19), "1250")
    trade(session, account, RELIANCE, entry(BUY, date(2026, 6, 1), "10", "1000", "10"))
    synced(session, [(reliance, "10")])

    found = sell(session, account, (reliance, "10", "1500"))

    # 10 x 1,500 = 15,000, less 10,000 cost and 10 buying fees: 4,990 short-term. At the close
    # it would be 2,490. 20% of 4,990 = 998, cess 39.92.
    assert found.sales[reliance.id].short_gain == D(4990)
    assert found.tax == D("1037.92")


def test_a_sale_turning_long_term_soon_says_when_and_what_waiting_saves(
    session: Session, account: Account
) -> None:
    infy = holding(session, account, INFY, "INFY", [(date(2025, 12, 1), "50", "2000")])
    synced(session, [(infy, "50")])

    found = sell(session, account, (infy, "50", "2400"))

    sale = found.sales[infy.id]
    # 20,000 short-term now: 4,000 and cess 160. From 2 Dec 2026 it is long-term and inside the
    # exemption, so waiting saves all of it.
    assert found.tax == D(4160)
    assert (sale.long_term_on, sale.long_term_shares, sale.wait_saves) == (
        date(2026, 12, 2),
        D(50),
        D(4160),
    )


def test_lots_that_disagree_with_groww_give_the_previews_reason(
    session: Session, account: Account
) -> None:
    tcs = holding(session, account, TCS, "TCS", [(date(2024, 1, 10), "100", "3000")])
    synced(session, [(tcs, "120")])

    found = sell(session, account, (tcs, "120", "4500"))

    refused = found.sales[tcs.id].refused
    assert refused is not None and refused.startswith("Groww reported 120 units")
    # No sale is estimable, so there is no total, not a total of nothing.
    assert (found.tax, found.unestimated, found.exemption_used) == (None, 1, None)
    assert found.refused == none_estimated_reason(1)


def test_lots_that_do_not_add_up_give_their_own_reason_not_the_upload_advice(
    session: Session, account: Account
) -> None:
    tcs = holding(session, account, TCS, "TCS", [(date(2024, 1, 10), "100", "3000")])
    # Past the ledger's own refusal, as a bad import could leave: a sale of more than was bought.
    session.add(
        Transaction(
            account_id=account.id,
            instrument_id=tcs.id,
            type=TransactionType.SELL,
            trade_date=date(2024, 6, 3),
            quantity=D(150),
            price=D(3500),
            amount=D(525000),
            source=Source.MANUAL,
            source_ref="made-up-oversell",
        )
    )
    session.flush()
    synced(session, [(tcs, "100")])

    found = sell(session, account, (tcs, "100", "4500"))

    sale = found.sales[tcs.id]
    assert sale.refused is not None and sale.refused.startswith("The holding's lots do not add up")
    assert sale.refused_kind is PlanTaxRefusal.LOT


def test_a_lot_with_no_stt_is_not_estimated_and_says_it_is_the_lot(
    session: Session, account: Account
) -> None:
    tcs = instrument(session, TCS, "TCS")
    trade(session, account, TCS, entry(BUY, date(2024, 1, 10), "100", "3000", stt_paid=False))
    synced(session, [(tcs, "100")])

    found = sell(session, account, (tcs, "100", "4500"))

    sale = found.sales[tcs.id]
    assert (sale.refused, sale.refused_kind) == (stt_reason(date(2024, 1, 10)), PlanTaxRefusal.LOT)


def test_a_loss_on_one_sale_is_set_off_against_a_gain_on_another(
    session: Session, account: Account
) -> None:
    tcs = holding(session, account, TCS, "TCS", [(date(2026, 6, 1), "100", "3000")])
    infy = holding(session, account, INFY, "INFY", [(date(2026, 6, 1), "100", "2000")])
    synced(session, [(tcs, "100"), (infy, "100")])

    found = sell(session, account, (tcs, "100", "2800"), (infy, "100", "2500"))

    assert (found.sales[tcs.id].short_gain, found.sales[infy.id].short_gain) == (
        D(-20000),
        D(50000),
    )
    # 30,000 short-term together: 20% is 6,000, cess 240.
    assert found.tax == D(6240)


def test_a_loss_against_a_gain_already_realised_this_year_lowers_the_tax(
    session: Session, account: Account
) -> None:
    holding(session, account, INFY, "INFY", [(date(2026, 5, 4), "100", "2000")])
    trade(session, account, INFY, entry(SELL, date(2026, 8, 3), "100", "2500"))
    tcs = holding(session, account, TCS, "TCS", [(date(2026, 6, 1), "100", "3000")])
    synced(session, [(tcs, "100")])

    found = sell(session, account, (tcs, "100", "2800"))

    # 50,000 realised short-term gain taxed 10,400. With the 20,000 loss: 30,000, taxed 6,240.
    assert (found.tax, found.unestimated) == (D(-4160), 0)


def test_a_lot_at_a_loss_turning_long_term_gives_no_waiting_advice(
    session: Session, account: Account
) -> None:
    infy = holding(session, account, INFY, "INFY", [(date(2025, 12, 1), "50", "2400")])
    tcs = holding(session, account, TCS, "TCS", [(date(2026, 6, 1), "100", "3000")])
    synced(session, [(infy, "50"), (tcs, "100")])

    found = sell(session, account, (infy, "50", "2000"), (tcs, "100", "3500"))

    # The 20,000 short-term loss sets off the 50,000 gain now. Long-term from 2 Dec 2026 it could
    # not, so waiting would raise the tax.
    loss = found.sales[infy.id]
    assert loss.short_gain == D(-20000)
    assert (loss.long_term_on, loss.long_term_shares, loss.wait_saves) == (None, None, None)
    assert found.tax == D(6240)


def test_a_long_term_day_in_the_next_financial_year_saves_nothing_this_year(
    session: Session, account: Account
) -> None:
    infy = holding(session, account, INFY, "INFY", [(date(2026, 4, 6), "50", "2000")])
    synced(session, [(infy, "50")])

    found = sell(session, account, (infy, "50", "2400"), on=date(2027, 3, 15))

    sale = found.sales[infy.id]
    assert (sale.long_term_on, sale.long_term_shares, sale.wait_saves) == (
        date(2027, 4, 7),
        D(50),
        None,
    )


def test_waiting_saves_nothing_while_a_sale_is_not_estimated(
    session: Session, account: Account
) -> None:
    infy = holding(session, account, INFY, "INFY", [(date(2025, 12, 1), "50", "2000")])
    hdfc = instrument(session, HDFCBANK, "HDFCBANK")
    synced(session, [(infy, "50"), (hdfc, "10")])

    found = sell(session, account, (infy, "50", "2400"), (hdfc, "10", "1700"))

    sale = found.sales[infy.id]
    assert (sale.long_term_on, sale.wait_saves, found.unestimated) == (date(2026, 12, 2), None, 1)


def test_a_sale_entered_by_hand_today_uses_its_lots_before_the_planned_one(
    session: Session, account: Account
) -> None:
    tcs = holding(
        session,
        account,
        TCS,
        "TCS",
        [(date(2024, 1, 10), "100", "100"), (TODAY - timedelta(days=60), "100", "150")],
    )
    trade(session, account, TCS, entry(SELL, TODAY, "100", "200"))
    synced(session, [(tcs, "100")])

    found = sell(session, account, (tcs, "100", "200"))

    # The 100 long-term shares are already sold, so the plan sells the short-term ones.
    assert (found.sales[tcs.id].long_gain, found.sales[tcs.id].short_gain) == (D(0), D(5000))
    # 20% of 5,000 is 1,000, and cess 40.
    assert found.tax == D(1040)
