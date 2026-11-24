from datetime import date
from pathlib import Path

import pytest
from ledger_seed import (
    BUY,
    ELSS_CODE,
    GOLDBEES,
    NOW,
    RELIANCE,
    SELL,
    TCS,
    TODAY,
    D,
    close,
    demat,
    entry,
    folio,
    fund,
    instrument,
    listed_action,
    nav,
    scheme,
    trade,
)
from sqlalchemy.orm import Session

from alphapulse.holdings.lots import lot_sheet
from alphapulse.holdings.valuation import HoldingValue, PriceKind, portfolio
from alphapulse.ledger import actions
from alphapulse.lots.store import InstrumentHolding, SchemeHolding
from alphapulse.models import Instrument
from alphapulse.models.enums import (
    AssetClass,
    CorporateActionType,
    ListedAction,
    SchemeTaxClass,
    TaxTerm,
)
from alphapulse.tax.rules import stored_rules, sync_tax_rules

YESTERDAY = date(2026, 11, 19)


@pytest.fixture
def reliance(session: Session) -> Instrument:
    return instrument(session, RELIANCE, "RELIANCE")


def by_label(session: Session) -> dict[str, HoldingValue]:
    book = portfolio(session, NOW)
    return {row.label: row for group in book.accounts for row in group.holdings}


def test_a_holding_is_valued_at_its_latest_close_or_nav_with_gain_and_weight(
    session: Session, reliance: Instrument
) -> None:
    elss = scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
    shares, units = demat(session), folio(session)
    trade(session, shares, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000", "10"))
    trade(session, shares, RELIANCE, entry(SELL, date(2025, 9, 1), "4", "1300", "4"))
    fund(session, units, ELSS_CODE, entry(BUY, date(2024, 1, 15), "100", "40", stt_paid=False))
    close(session, reliance, date(2026, 11, 18), "1200")
    close(session, reliance, YESTERDAY, "1250")
    close(session, reliance, date(2026, 11, 21), "9999")
    nav(session, elss, YESTERDAY, "50")

    book = portfolio(session, NOW)
    rows = by_label(session)
    share, scheme_row = rows["RELIANCE"], rows["Tax Saver Fund"]

    assert (share.quantity, share.cost, share.fees, share.invested) == (
        D(6),
        D(6000),
        D(6),
        D(6006),
    )
    assert share.price is not None
    assert (share.price.kind, share.price.value, share.price.day, share.price.stale) == (
        PriceKind.CLOSE,
        D(1250),
        YESTERDAY,
        None,
    )
    assert (share.value, share.gain, share.gain_percent) == (D(7500), D(1494), D("24.8751"))
    assert share.realised_gain == D(5200) - 4 - 4000 - 4
    assert share.asset_class == "equity"
    assert scheme_row.price is not None and scheme_row.price.kind is PriceKind.NAV
    assert (scheme_row.value, scheme_row.gain, scheme_row.asset_class) == (
        D(5000),
        D(1000),
        "equity_oriented_fund",
    )
    assert (share.weight, scheme_row.weight) == (D(60), D(40))
    assert (book.totals.invested, book.totals.value, book.totals.gain) == (
        D(10006),
        D(12500),
        D(2494),
    )
    assert [group.totals.value for group in book.accounts] == [D(7500), D(5000)]


def test_a_holding_without_a_price_says_so_and_is_never_zero(
    session: Session, reliance: Instrument
) -> None:
    instrument(session, TCS, "TCS")
    account = demat(session)
    trade(session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000"))
    trade(session, account, TCS, entry(BUY, date(2025, 1, 10), "5", "4000"))
    close(session, reliance, YESTERDAY, "1100")

    book = portfolio(session, NOW)
    tcs = by_label(session)["TCS"]

    assert (tcs.price, tcs.value, tcs.gain, tcs.weight) == (None, None, None, None)
    assert tcs.missing_price is not None and "No daily bar is stored for TCS" in tcs.missing_price
    assert tcs.xirr.percent is None and tcs.xirr.reason == tcs.missing_price
    assert (book.totals.value, book.totals.unpriced, book.totals.invested) == (
        D(11000),
        1,
        D(30000),
    )
    assert (book.totals.priced_invested, book.totals.gain) == (D(10000), D(1000))
    assert book.totals.xirr.percent is None
    assert book.totals.xirr.reason == (
        "1 holding has no price, so the total has no value today to close the flows."
    )
    assert by_label(session)["RELIANCE"].weight == D(100)


def test_holdings_are_listed_largest_value_first_and_unpriced_last(
    session: Session, reliance: Instrument
) -> None:
    tcs = instrument(session, TCS, "TCS")
    instrument(session, GOLDBEES, "GOLDBEES")
    account = demat(session)
    trade(session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000"))
    trade(session, account, TCS, entry(BUY, date(2025, 1, 10), "5", "4000"))
    trade(session, account, GOLDBEES, entry(BUY, date(2025, 1, 10), "100", "60"))
    close(session, reliance, YESTERDAY, "1100")
    close(session, tcs, YESTERDAY, "4000")

    [group] = portfolio(session, NOW).accounts

    assert [row.label for row in group.holdings] == ["TCS", "RELIANCE", "GOLDBEES"]


def test_a_price_more_than_seven_days_old_is_marked_stale(
    session: Session, reliance: Instrument
) -> None:
    trade(session, demat(session), RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000"))
    close(session, reliance, date(2026, 11, 12), "1100")

    row = by_label(session)["RELIANCE"]

    assert row.value == D(11000)
    assert row.price is not None and row.price.stale is not None
    assert row.price.stale.startswith("The latest stored close is from 12 Nov 2026")


def test_xirr_matches_a_hand_case(session: Session, reliance: Instrument) -> None:
    # 1,000 in on 20 Nov 2025 and 1,100 worth on 20 Nov 2026, 365 days later: exactly 10%.
    trade(session, demat(session), RELIANCE, entry(BUY, date(2025, 11, 20), "100", "9.9", "10"))
    close(session, reliance, YESTERDAY, "11")

    book = portfolio(session, NOW)
    row = by_label(session)["RELIANCE"]

    assert row.xirr.percent == D("10.0000")
    assert [(flow.on, flow.amount) for flow in row.xirr.flows] == [
        (date(2025, 11, 20), D(-1000)),
        (TODAY, D(1100)),
    ]
    assert row.xirr.npv_residual is not None and abs(row.xirr.npv_residual) < D("1e-6")
    assert book.totals.xirr.percent == D("10.0000")


def test_xirr_counts_a_sell_and_leaves_out_a_reinvested_dividend(session: Session) -> None:
    elss = scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
    account = folio(session)
    fund(session, account, ELSS_CODE, entry(BUY, date(2024, 11, 20), "100", "10"))
    fund(session, account, ELSS_CODE, entry(SELL, date(2025, 11, 20), "50", "11"))
    reinvested = entry(
        BUY.__class__.DIVIDEND_REINVESTMENT, date(2026, 1, 5), "1", "11.5", stt_paid=False
    )
    fund(session, account, ELSS_CODE, reinvested)
    nav(session, elss, YESTERDAY, "12")

    row = by_label(session)["Tax Saver Fund"]

    assert [(flow.on, flow.amount) for flow in row.xirr.flows] == [
        (date(2024, 11, 20), D(-1000)),
        (date(2025, 11, 20), D(550)),
        (TODAY, D(612)),
    ]
    # Exactly 365 and 730 days, so 1000 = 550 v + 612 v**2 with v = 1 / (1 + r): a quadratic.
    v = (-550 + (D(550) ** 2 + 4 * 612 * 1000).sqrt()) / (2 * 612)
    assert row.xirr.percent == ((1 / v - 1) * 100).quantize(D("0.0001"))


@pytest.fixture
def rules(session: Session) -> None:
    sync_tax_rules(session, now=NOW)


@pytest.mark.usefixtures("rules")
@pytest.mark.parametrize(
    ("bought", "term", "days_to_long"),
    [
        (date(2025, 11, 20), TaxTerm.SHORT, 1),
        (date(2025, 11, 19), TaxTerm.LONG, 0),
        (date(2025, 12, 20), TaxTerm.SHORT, 31),
    ],
)
def test_a_lot_turns_long_term_the_day_after_twelve_calendar_months(
    session: Session, reliance: Instrument, bought: date, term: TaxTerm, days_to_long: int
) -> None:
    account = demat(session)
    trade(session, account, RELIANCE, entry(BUY, bought, "10", "1000"))

    sheet = lot_sheet(
        session, InstrumentHolding(account.id, reliance.id), reliance, stored_rules(session), TODAY
    )

    (lot,) = sheet.open_lots
    assert (lot.term.term, lot.days_to_long_term, lot.term.reason) == (term, days_to_long, None)
    assert lot.term.rule_code is not None and lot.term.rule_code.startswith("listed_equity_share")
    assert lot.months_held == (12 if bought.month == 11 else 11)
    assert lot.stt_paid


@pytest.mark.usefixtures("rules")
def test_a_gold_etf_lot_takes_the_listed_unit_period(session: Session) -> None:
    gold = instrument(session, GOLDBEES, "GOLDBEES", AssetClass.GOLD)
    account = demat(session)
    trade(session, account, GOLDBEES, entry(BUY, date(2026, 1, 10), "100", "60"))

    sheet = lot_sheet(
        session, InstrumentHolding(account.id, gold.id), gold, stored_rules(session), TODAY
    )

    (lot,) = sheet.open_lots
    assert (lot.term.term, lot.term.rule_code, lot.term.long_term_from) == (
        TaxTerm.SHORT,
        "gold_silver_etf.from-2023.stcg.2025-04-01",
        date(2027, 1, 11),
    )


@pytest.mark.usefixtures("rules")
def test_an_elss_lot_has_its_lock_date_and_a_review_class_has_no_term(session: Session) -> None:
    elss = scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
    hybrid = scheme(session, 100001, "Balanced Fund", SchemeTaxClass.NEEDS_REVIEW, None)
    account = folio(session)
    fund(session, account, ELSS_CODE, entry(BUY, date(2024, 2, 29), "10", "40", stt_paid=False))
    fund(session, account, 100001, entry(BUY, date(2024, 2, 29), "10", "40", stt_paid=False))
    rules = stored_rules(session)

    locked = lot_sheet(session, SchemeHolding(account.id, elss.id), elss, rules, TODAY)
    review = lot_sheet(session, SchemeHolding(account.id, hybrid.id), hybrid, rules, TODAY)

    assert locked.open_lots[0].lot.locked_until == date(2027, 2, 28)
    assert locked.open_lots[0].term.term is TaxTerm.LONG
    assert review.open_lots[0].lot.locked_until is None
    assert review.tax_class.reason is not None
    assert review.open_lots[0].term.reason == review.tax_class.reason


@pytest.mark.usefixtures("rules")
def test_realised_matches_carry_their_gain_and_the_term_on_the_sale_date(
    session: Session, reliance: Instrument
) -> None:
    account = demat(session)
    trade(session, account, RELIANCE, entry(BUY, date(2024, 1, 10), "10", "1000", "10"))
    trade(session, account, RELIANCE, entry(BUY, date(2025, 3, 10), "10", "1200"))
    trade(session, account, RELIANCE, entry(SELL, date(2025, 6, 2), "15", "1500", "15"))

    sheet = lot_sheet(
        session, InstrumentHolding(account.id, reliance.id), reliance, stored_rules(session), TODAY
    )

    assert [
        (m.match.acquired_on, m.match.quantity, m.match.proceeds, m.match.cost, m.gain, m.term.term)
        for m in sheet.matches
    ] == [
        (date(2024, 1, 10), D(10), D(15000), D(10000), D(15000 - 10 - 10000 - 10), TaxTerm.LONG),
        (date(2025, 3, 10), D(5), D(7500), D(6000), D(7500 - 5 - 6000), TaxTerm.SHORT),
    ]
    assert sheet.matches[0].origin.startswith("Buy on 10 Jan 2024 (transaction ")


def test_a_split_upstox_lists_and_nobody_entered_is_flagged_until_confirmed(
    session: Session, reliance: Instrument, tmp_path: Path
) -> None:
    account = demat(session)
    trade(session, account, RELIANCE, entry(BUY, date(2026, 1, 10), "10", "2000"))
    listed_action(session, tmp_path, reliance, ListedAction.SPLIT, date(2026, 6, 2), (1, 2))
    listed_action(session, tmp_path, reliance, ListedAction.BONUS, date(2025, 6, 2), (1, 1))
    close(session, reliance, YESTERDAY, "1100")

    (pending,) = by_label(session)["RELIANCE"].pending_actions
    assert pending.startswith(
        "Upstox lists a 1:2 split with ex-date 2 Jun 2026 that is not entered"
    )

    actions.add_action(
        session, reliance, CorporateActionType.SPLIT, date(2026, 6, 2), 1, 2, now=NOW
    )
    row = by_label(session)["RELIANCE"]
    assert (row.pending_actions, row.quantity, row.value, row.cost) == (
        (),
        D(20),
        D(22000),
        D(20000),
    )
