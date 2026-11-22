"""The sell preview and realised gains, against hand calculations.

The clock is 20 Nov 2026 16:00 IST, so a sale today is in FY 2026-27. The seeded profile is
slab 25%, no surcharge and 4% cess, for FY 2026-27 with nothing realised. Every rate below is
the stored rule's: listed shares and equity-oriented funds 20% short-term and 12.5% long-term
over a ₹1.25 lakh yearly exemption since 23 Jul 2024, a specified debt fund bought from
1 Apr 2023 at the slab rate whatever the holding period, and a gold or silver ETF unit bought
from 1 Apr 2023 and sold from 1 Apr 2025 short-term at the slab rate and long-term after 12
months at 12.5% with no exemption.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from ledger_seed import (
    BUY,
    ELSS_CODE,
    GOLDBEES,
    LIQUID_CODE,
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
    nav,
    scheme,
    trade,
)
from sqlalchemy.orm import Session

from alphapulse.models import Account, Instrument, Scheme
from alphapulse.models.enums import AssetClass, SchemeTaxClass, TaxAssetClass, TaxTerm
from alphapulse.tax.preview import (
    Preview,
    PreviewNotFoundError,
    PreviewRefusedError,
    preview,
    realised_year,
)
from alphapulse.tax.profile import set_tax_profile as save_profile
from alphapulse.tax.profile import tax_profile
from alphapulse.tax.rules import sync_tax_rules
from alphapulse.tax.schemes import set_override
from alphapulse.tax.setoff import Loss

INFY = "INE009A01021"
HDFCBANK = "INE040A01034"
CONFIRMED = "Confirmed from the scheme information document."


@pytest.fixture(autouse=True)
def rules(session: Session) -> None:
    sync_tax_rules(session, now=NOW)


@pytest.fixture
def reliance(session: Session) -> Instrument:
    row = instrument(session, RELIANCE, "RELIANCE")
    close(session, row, date(2026, 11, 19), "1250")
    return row


@pytest.fixture
def shares(session: Session) -> Account:
    return demat(session)


def sell(
    session: Session,
    account: Account,
    target: str,
    quantity: str,
    *,
    price: str | None = None,
    on: date | None = None,
) -> Preview:
    return preview(
        session,
        account_id=account.id,
        target_key=target,
        quantity=D(quantity),
        sale_date=on,
        price=None if price is None else D(price),
        now=NOW,
    )


def profile(session: Session, **changes: object) -> None:
    current, _ = tax_profile(session)
    save_profile(session, replace(current, **changes), now=NOW)  # type: ignore[arg-type]


def debt_fund(session: Session) -> Scheme:
    row = scheme(
        session,
        LIQUID_CODE,
        "Liquid Fund",
        SchemeTaxClass.SPECIFIED_DEBT_FUND,
        None,
        category="Debt Scheme - Liquid Fund",
    )
    nav(session, row, date(2026, 11, 19), "28.75")
    return row


# The plan's five hand cases.


def test_case_1_equity_short_term(session: Session, reliance: Instrument, shares: Account) -> None:
    trade(session, shares, RELIANCE, entry(BUY, date(2026, 6, 1), "10", "1000", "10"))

    found = sell(session, shares, RELIANCE, "10")

    # Price: the latest stored close, ₹1,250 on 19 Nov 2026. Proceeds 10 x 1,250 = 12,500.
    assert (found.price.value, found.price.source, found.price.day) == (
        D(1250),
        "close",
        date(2026, 11, 19),
    )
    assert found.proceeds == D("12500.0000")
    (lot,) = found.worked.lots
    # Gain 12,500 - 10,000 cost - 10 buying fees = 2,490. Held 5 months: short-term.
    assert (lot.item.match.cost, lot.item.match.acquisition_fees, lot.item.gain) == (
        D(10000),
        D(10),
        D(2490),
    )
    assert lot.item.term.term is TaxTerm.SHORT
    # Long-term from the day after 1 Jun 2027: 194 days after 20 Nov 2026.
    assert (lot.item.term.long_term_from, lot.days_to_long_term) == (date(2027, 6, 2), 194)
    figures = found.worked.estimate
    (bucket,) = figures.buckets
    # 20% of 2,490 = 498. Cess 4% of 498 = 19.92. Total 517.92.
    assert (bucket.rule.code, bucket.rate_percent, bucket.tax) == (
        "listed_equity_share.stcg.2024-07-23",
        D(20),
        D("498.0000"),
    )
    assert (figures.surcharge, figures.cess, figures.total) == (D(0), D("19.9200"), D("517.9200"))
    assert figures.complete
    assert found.waiting == ()


def test_case_2_equity_long_term_across_the_exemption_line(
    session: Session, shares: Account
) -> None:
    instrument(session, TCS, "TCS")
    trade(session, shares, TCS, entry(BUY, date(2024, 1, 10), "100", "3000"))

    found = sell(session, shares, TCS, "100", price="4500")

    # Entered price 4,500: proceeds 450,000, cost 300,000, gain 150,000, long-term.
    assert (found.price.source, found.proceeds) == ("entered", D("450000.0000"))
    (lot,) = found.worked.lots
    assert (lot.item.gain, lot.item.term.term) == (D(150000), TaxTerm.LONG)
    (bucket,) = found.worked.estimate.buckets
    # Nothing used this year, so 125,000 of the 150,000 is exempt and 25,000 taxable.
    assert bucket.exemption is not None
    assert (bucket.exemption.available, bucket.exemption.used) == (D(125000), D(125000))
    # 12.5% of 25,000 = 3,125. Cess 4% = 125. Total 3,250.
    assert (bucket.taxable, bucket.rate_percent, bucket.tax) == (D(25000), D("12.5"), D(3125))
    assert (found.worked.estimate.cess, found.worked.estimate.total) == (D(125), D(3250))


def test_case_3_a_lot_one_day_short_of_twelve_months(session: Session, shares: Account) -> None:
    instrument(session, INFY, "INFY")
    trade(session, shares, INFY, entry(BUY, date(2025, 11, 20), "50", "2000"))

    found = sell(session, shares, INFY, "50", price="2400")

    # Bought 20 Nov 2025, sold 20 Nov 2026: exactly 12 months, which is not more than 12, so
    # short-term. Gain 50 x (2,400 - 2,000) = 20,000. 20% = 4,000, cess 160, total 4,160.
    (lot,) = found.worked.lots
    assert (lot.months_held, lot.item.term.term, lot.days_to_long_term) == (12, TaxTerm.SHORT, 1)
    assert found.worked.estimate.total == D(4160)
    # On 21 Nov 2026 it is long-term: 20,000 is inside the 1.25 lakh exemption, so tax 0.
    (wait,) = found.waiting
    assert (wait.on, wait.days, wait.total_now, wait.total_then, wait.change) == (
        date(2026, 11, 21),
        1,
        D(4160),
        D(0),
        D(-4160),
    )


def test_case_4_a_debt_fund_bought_after_1_april_2023(session: Session) -> None:
    # The class comes from the SEBI category alone, which settles it: no override needed.
    debt_fund(session)
    units = folio(session)
    fund(session, units, LIQUID_CODE, entry(BUY, date(2024, 6, 3), "1000", "25.5", stt_paid=False))

    found = sell(session, units, str(LIQUID_CODE), "1000")

    # NAV 28.75: proceeds 28,750, cost 25,500, gain 3,250. Section 50AA: short-term at any
    # holding period, so no long-term date. Slab 25% = 812.50, cess 32.50, total 845.
    assert (found.price.source, found.proceeds) == ("nav", D("28750.0000"))
    (lot,) = found.worked.lots
    assert (lot.item.gain, lot.item.term.term, lot.item.term.long_term_from) == (
        D(3250),
        TaxTerm.SHORT,
        None,
    )
    assert lot.days_to_long_term is None
    (bucket,) = found.worked.estimate.buckets
    assert (bucket.rule.code, bucket.rate_from, bucket.rate_percent, bucket.tax) == (
        "specified_debt_fund.slab.2023-04-01",
        "slab",
        D(25),
        D("812.5000"),
    )
    assert (found.worked.estimate.cess, found.worked.estimate.total) == (D("32.5"), D("845"))
    assert found.waiting == ()


def test_case_5_an_elss_lot_still_locked(session: Session) -> None:
    elss = scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
    nav(session, elss, date(2026, 11, 19), "62.5")
    units = folio(session)
    fund(session, units, ELSS_CODE, entry(BUY, date(2023, 6, 1), "100", "40", stt_paid=False))
    fund(session, units, ELSS_CODE, entry(BUY, date(2024, 3, 15), "200", "50", stt_paid=False))

    found = sell(session, units, str(ELSS_CODE), "300")

    # Proceeds 300 x 62.5 = 18,750, shared 6,250 and 12,500 over the two lots by quantity.
    first, second = found.worked.lots
    # The 2023 lot unlocked on 1 Jun 2026. Gain 6,250 - 4,000 = 2,250, long-term, inside the
    # exemption: tax 0.
    assert (first.locked_until, first.locked, first.item.gain) == (date(2026, 6, 1), False, D(2250))
    # The 2024 lot is locked until 15 Mar 2027: shown with its gain 12,500 - 10,000 = 2,500,
    # and left out of the tax.
    assert (second.locked_until, second.locked, second.item.gain) == (
        date(2027, 3, 15),
        True,
        D(2500),
    )
    figures = found.worked.estimate
    (bucket,) = figures.buckets
    assert (bucket.count, bucket.net_gain, bucket.taxable, figures.total) == (
        1,
        D(2250),
        D(0),
        D(0),
    )


# The rest of the brief's cases.


def test_a_sale_across_several_lots_takes_fifo_shares(
    session: Session, reliance: Instrument, shares: Account
) -> None:
    trade(session, shares, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000", "10"))
    trade(session, shares, RELIANCE, entry(BUY, date(2026, 6, 1), "10", "1200", "12"))

    found = sell(session, shares, RELIANCE, "15", price="1300")

    # Proceeds 15 x 1,300 = 19,500: 13,000 to the first lot, 6,500 to the second.
    first, second = found.worked.lots
    # First lot whole: 13,000 - 10,000 - 10 = 2,990, long-term.
    assert (first.item.match.quantity, first.item.gain, first.item.term.term) == (
        D(10),
        D(2990),
        TaxTerm.LONG,
    )
    # Half the second: cost 6,000, fees 6. 6,500 - 6,000 - 6 = 494, short-term.
    assert (second.item.match.quantity, second.item.match.acquisition_fees, second.item.gain) == (
        D(5),
        D(6),
        D(494),
    )
    figures = found.worked.estimate
    # Short-term 20% of 494 = 98.80. Long-term 2,990 is inside the exemption: 0.
    # Cess 4% of 98.80 = 3.952. Total 102.752.
    assert [bucket.tax for bucket in figures.buckets] == [D(0), D("98.8")]
    assert figures.total == D("102.752")


@pytest.fixture
def gold(session: Session) -> Instrument:
    row = instrument(session, GOLDBEES, "GOLDBEES", AssetClass.GOLD)
    close(session, row, date(2026, 11, 19), "75")
    return row


def test_a_gold_etf_bought_after_april_2025_is_short_term_at_the_slab_rate(
    session: Session, gold: Instrument, shares: Account
) -> None:
    trade(session, shares, GOLDBEES, entry(BUY, date(2025, 11, 20), "100", "60", stt_paid=False))

    found = sell(session, shares, GOLDBEES, "100")

    # Bought 20 Nov 2025, sold 20 Nov 2026: not more than 12 months, short-term. Gain
    # 100 x (75 - 60) = 1,500 at the 25% slab = 375, cess 15, total 390.
    (lot,) = found.worked.lots
    assert (lot.item.gain, lot.item.term.term, lot.days_to_long_term) == (
        D(1500),
        TaxTerm.SHORT,
        1,
    )
    (bucket,) = found.worked.estimate.buckets
    assert (bucket.rule.code, bucket.rate_from, bucket.rate_percent, bucket.tax) == (
        "gold_silver_etf.from-2023.stcg.2025-04-01",
        "slab",
        D(25),
        D(375),
    )
    assert found.worked.estimate.total == D(390)
    # On 21 Nov 2026 it is long-term: 1,500 at 12.5% = 187.50, cess 7.50, total 195.
    (wait,) = found.waiting
    assert (wait.on, wait.total_now, wait.total_then, wait.change) == (
        date(2026, 11, 21),
        D(390),
        D(195),
        D(-195),
    )


def test_a_gold_etf_held_over_12_months_is_long_term_at_12_5_percent(
    session: Session, gold: Instrument, shares: Account
) -> None:
    trade(session, shares, GOLDBEES, entry(BUY, date(2025, 6, 10), "100", "60", stt_paid=False))
    # A unit bought before 1 Apr 2023, outside section 50AA, is long-term after 12 months too.
    trade(session, shares, GOLDBEES, entry(BUY, date(2022, 11, 15), "40", "43.5", stt_paid=False))

    found = sell(session, shares, GOLDBEES, "140")

    # FIFO takes the 2022 lot first: 40 x (75 - 43.5) = 1,260. Then 100 x 15 = 1,500. Both
    # long-term at 12.5% with no exemption: 2,760 x 12.5% = 345, cess 13.80, total 358.80.
    older, newer = found.worked.lots
    assert (older.item.rule.code, older.item.gain) == (  # type: ignore[union-attr]
        "gold_silver_etf.before-2023.ltcg.2024-07-23",
        D(1260),
    )
    assert (newer.item.rule.code, newer.item.gain) == (  # type: ignore[union-attr]
        "gold_silver_etf.from-2023.ltcg.2025-04-01",
        D(1500),
    )
    assert [b.tax for b in found.worked.estimate.buckets] == [D("157.5"), D("187.5")]
    assert all(b.exemption is None for b in found.worked.estimate.buckets)
    assert found.worked.estimate.total == D("358.8")
    assert found.waiting == ()


def test_older_gold_etf_units_sold_in_the_past_stay_unresolved_where_still_true(
    session: Session, gold: Instrument, shares: Account
) -> None:
    trade(session, shares, GOLDBEES, entry(BUY, date(2020, 5, 4), "10", "40", stt_paid=False))
    trade(session, shares, GOLDBEES, entry(SELL, date(2024, 2, 1), "10", "55", stt_paid=False))
    trade(session, shares, GOLDBEES, entry(BUY, date(2023, 6, 1), "10", "50", stt_paid=False))
    trade(session, shares, GOLDBEES, entry(SELL, date(2024, 12, 2), "10", "65", stt_paid=False))

    # A unit bought before 1 Apr 2023 and sold before 23 Jul 2024 after 36 months: 20% with
    # indexation, and the cost inflation index is not stored, so no estimate.
    (older,) = realised_year(session, 2023, TODAY).items
    assert older.item.rule is not None
    assert older.item.rule.code == "gold_silver_etf.before-2023.ltcg.2023-04-01"
    assert older.item.cannot_estimate is not None and "indexation" in older.item.cannot_estimate
    # A unit bought from 1 Apr 2023 and sold before 1 Apr 2025 was a specified fund's: short-term
    # at the slab rate, 10 x 15 = 150 at 25% = 37.50, cess 1.50, total 39.
    year = realised_year(session, 2024, TODAY)
    (newer,) = year.items
    assert (newer.item.rule.code, newer.item.term.term) == (  # type: ignore[union-attr]
        "gold_silver_etf.from-2023.slab.2023-04-01",
        TaxTerm.SHORT,
    )
    assert year.estimate.total == D(39)


def test_a_scheme_whose_category_does_not_settle_its_class_cannot_be_estimated(
    session: Session,
) -> None:
    hybrid = scheme(
        session,
        LIQUID_CODE,
        "Balanced Advantage Fund",
        SchemeTaxClass.NEEDS_REVIEW,
        None,
        category="Hybrid Scheme - Dynamic Asset Allocation or Balanced Advantage",
    )
    nav(session, hybrid, date(2026, 11, 19), "28.75")
    units = folio(session)
    fund(session, units, LIQUID_CODE, entry(BUY, date(2024, 6, 3), "1000", "25.5", stt_paid=False))

    found = sell(session, units, str(LIQUID_CODE), "1000")

    (lot,) = found.worked.lots
    assert lot.item.gain == D(3250) and lot.item.term.term is None
    assert found.tax_class.asset_class is None
    assert lot.item.cannot_estimate == "The scheme's tax class needs review: Seeded for a test."
    assert not found.worked.estimate.complete

    # Kushagra's override settles it.
    set_override(session, LIQUID_CODE, SchemeTaxClass.OTHER_FUND_UNLISTED, CONFIRMED, now=NOW)
    found = sell(session, units, str(LIQUID_CODE), "1000")
    (lot,) = found.worked.lots
    assert (lot.item.term.term, lot.item.rule.code) == (  # type: ignore[union-attr]
        TaxTerm.LONG,
        "other_fund_unlisted.from-2023.ltcg.2025-04-01",
    )
    assert found.worked.estimate.complete


def test_a_share_lot_without_stt_on_its_purchase_cannot_be_estimated(
    session: Session, reliance: Instrument, shares: Account
) -> None:
    trade(session, shares, RELIANCE, entry(BUY, date(2026, 6, 1), "10", "1000", stt_paid=False))

    found = sell(session, shares, RELIANCE, "10")

    (lot,) = found.worked.lots
    assert lot.item.term.term is TaxTerm.SHORT
    assert lot.item.cannot_estimate is not None and "no STT paid" in lot.item.cannot_estimate


def test_waiting_names_only_lots_turning_long_term_within_60_days(
    session: Session, reliance: Instrument, shares: Account
) -> None:
    trade(session, shares, RELIANCE, entry(BUY, date(2025, 12, 21), "10", "1000"))
    trade(session, shares, RELIANCE, entry(BUY, date(2026, 1, 25), "10", "1000"))

    found = sell(session, shares, RELIANCE, "20")

    # Each lot gains 10 x (1,250 - 1,000) = 2,500, short-term now: 20% of 5,000 = 1,000,
    # cess 40, total 1,040. The first is long-term from 22 Dec 2026, in 32 days; the second
    # from 26 Jan 2027, in 67 days, past the window.
    assert found.worked.estimate.total == D(1040)
    (wait,) = found.waiting
    # On 22 Dec the first lot's 2,500 is exempt; the second is still 20%: 500, cess 20.
    assert (wait.on, wait.days, wait.total_then, wait.change) == (
        date(2026, 12, 22),
        32,
        D(520),
        D(-520),
    )
    assert len(wait.lots) == 1 and "21 Dec 2025" in wait.lots[0]


def test_surcharge_and_cess_follow_the_profile(
    session: Session, reliance: Instrument, shares: Account
) -> None:
    profile(session, surcharge_percent=D(10))
    trade(session, shares, RELIANCE, entry(BUY, date(2026, 6, 1), "10", "1000", "10"))

    figures = sell(session, shares, RELIANCE, "10").worked.estimate

    # Tax 498 as in case 1. Surcharge 10% = 49.80. Cess 4% of 547.80 = 21.912.
    # Total 498 + 49.80 + 21.912 = 569.712.
    assert (figures.tax, figures.surcharge, figures.cess, figures.total) == (
        D(498),
        D("49.8"),
        D("21.912"),
        D("569.712"),
    )


def test_the_exemption_already_partly_used_this_year(session: Session, shares: Account) -> None:
    instrument(session, TCS, "TCS")
    profile(session, realised_ltcg_equity=D(50000))
    trade(session, shares, TCS, entry(BUY, date(2024, 1, 10), "100", "3000"))
    trade(session, shares, TCS, entry(SELL, date(2026, 5, 4), "20", "4000"))

    found = sell(session, shares, TCS, "80", price="4500")

    # Used before: 50,000 from the profile and 20 x (4,000 - 3,000) = 20,000 from the May
    # sell, so 125,000 - 70,000 = 55,000 is left.
    used = found.worked.exemption
    assert (used.from_profile, used.from_sells, used.sells, used.used) == (
        D(50000),
        D(20000),
        1,
        D(70000),
    )
    # Gain 80 x 1,500 = 120,000. Taxable 120,000 - 55,000 = 65,000. 12.5% = 8,125.
    # Cess 325. Total 8,450.
    (bucket,) = found.worked.estimate.buckets
    assert bucket.exemption is not None
    assert (bucket.exemption.used_before, bucket.exemption.available) == (D(70000), D(55000))
    assert (bucket.taxable, bucket.tax, found.worked.estimate.total) == (
        D(65000),
        D(8125),
        D(8450),
    )


def test_realised_gains_across_the_23_july_2024_split(session: Session, shares: Account) -> None:
    instrument(session, HDFCBANK, "HDFCBANK")
    trade(session, shares, HDFCBANK, entry(BUY, date(2022, 1, 10), "200", "1000"))
    trade(session, shares, HDFCBANK, entry(SELL, date(2024, 6, 10), "100", "2000"))
    trade(session, shares, HDFCBANK, entry(SELL, date(2024, 9, 10), "100", "1600"))

    year = realised_year(session, 2024, TODAY)

    # June: 100 x 1,000 = 100,000 long-term at 10%. September: 100 x 600 = 60,000 at 12.5%.
    # The year's 1.25 lakh goes to June's gain first (100,000), leaving 25,000 for
    # September's: taxable 35,000 x 12.5% = 4,375. Cess 175. Total 4,550.
    june, september = year.estimate.buckets
    assert (june.rule.code, june.taxable, june.tax) == (
        "listed_equity_share.ltcg.2024-04-01",
        D(0),
        D(0),
    )
    assert september.rule.code == "listed_equity_share.ltcg.2024-07-23"
    assert september.exemption is not None
    assert (september.exemption.available, september.taxable, september.tax) == (
        D(25000),
        D(35000),
        D(4375),
    )
    assert year.estimate.total == D(4550)
    # The profile is for FY 2026-27, so its realised gains are left out of FY 2024-25.
    assert year.exemption.profile_note is not None


def test_realised_gains_for_a_year_by_asset_class_and_term(
    session: Session, reliance: Instrument, shares: Account
) -> None:
    instrument(session, TCS, "TCS")
    trade(session, shares, TCS, entry(BUY, date(2024, 1, 10), "100", "3000"))
    trade(session, shares, TCS, entry(SELL, date(2026, 5, 4), "20", "4000"))
    trade(session, shares, TCS, entry(SELL, date(2026, 3, 2), "10", "3500"))
    trade(session, shares, RELIANCE, entry(BUY, date(2026, 6, 1), "10", "1000", "10"))
    trade(session, shares, RELIANCE, entry(SELL, date(2026, 9, 1), "4", "1300", "4"))

    year = realised_year(session, 2026, TODAY)

    # The March sell is in FY 2025-26 and is left out. TCS in May: 20,000 long-term, exempt.
    # RELIANCE in September: 5,200 - 4 - 4,000 - 4 = 1,192 short-term: 20% = 238.40,
    # cess 9.536, total 247.936.
    assert [(g.asset_class, g.term, g.gain, g.parts) for g in year.groups] == [
        (TaxAssetClass.LISTED_EQUITY_SHARE, TaxTerm.SHORT, D(1192), 1),
        (TaxAssetClass.LISTED_EQUITY_SHARE, TaxTerm.LONG, D(20000), 1),
    ]
    assert [r.item.match.sold_on for r in year.items] == [date(2026, 5, 4), date(2026, 9, 1)]
    assert year.estimate.total == D("247.936")


def test_a_realised_loss_is_set_off_against_the_years_other_gains(
    session: Session, shares: Account
) -> None:
    instrument(session, TCS, "TCS")
    instrument(session, INFY, "INFY")
    trade(session, shares, TCS, entry(BUY, date(2024, 1, 10), "100", "3000"))
    trade(session, shares, TCS, entry(SELL, date(2026, 5, 4), "100", "6000"))
    trade(session, shares, INFY, entry(BUY, date(2026, 5, 4), "100", "1500"))
    trade(session, shares, INFY, entry(SELL, date(2026, 7, 1), "100", "1000"))

    tax = realised_year(session, 2026, TODAY).tax

    # TCS: 100 x 3,000 = 300,000 long-term under 112A. INFY: 100 x -500 = -50,000 short-term
    # under 111A, with no 111A gain to net against, so the whole loss goes against the 112A
    # gain: 300,000 - 50,000 - 125,000 exempt = 125,000 at 12.5% = 15,625, cess 625, total
    # 16,250. Rule by rule, without set-off, it would be 22,750.
    assert [(step.loss, step.charge.exemption, step.amount) for step in tax.steps] == [
        (Loss.SHORT_THIS_YEAR, D(125000), D(50000))
    ]
    (line,) = tax.charges
    assert (line.set_off, line.exemption_used, line.taxable, line.tax) == (
        D(50000),
        D(125000),
        D(125000),
        D(15625),
    )
    assert (tax.complete, tax.total) == (True, D(16250))


def test_a_year_with_no_sells_carries_the_profiles_losses_forward_whole(
    session: Session,
) -> None:
    profile(session, short_term_loss_carried=D(30000), long_term_loss_carried=D(50000))

    year = realised_year(session, 2026, TODAY)

    assert year.items == () and year.groups == ()
    assert (year.tax.total, year.tax.charges, year.tax.steps) == (D(0), (), ())
    assert year.tax.carried_forward(TaxTerm.SHORT) == D(30000)
    assert year.tax.carried_forward(TaxTerm.LONG) == D(50000)


def test_the_profiles_carried_losses_absorb_a_realised_gain(
    session: Session, shares: Account
) -> None:
    instrument(session, TCS, "TCS")
    profile(session, short_term_loss_carried=D(30000), long_term_loss_carried=D(50000))
    trade(session, shares, TCS, entry(BUY, date(2026, 5, 4), "100", "3000"))
    trade(session, shares, TCS, entry(SELL, date(2026, 6, 1), "50", "3500"))

    tax = realised_year(session, 2026, TODAY).tax

    # 50 x 500 = 25,000 short-term under 111A. The carried long-term loss cannot touch it, so
    # 25,000 of the 30,000 short-term loss is used and 5,000 carries forward. No tax.
    assert [(step.loss, step.amount) for step in tax.steps] == [(Loss.SHORT_CARRIED, D(25000))]
    assert tax.total == D(0)
    assert tax.carried_forward(TaxTerm.SHORT) == D(5000)
    assert tax.carried_forward(TaxTerm.LONG) == D(50000)


def test_the_profile_counts_only_in_its_own_financial_year(session: Session) -> None:
    profile(session, financial_year=2025, realised_stcg_slab=D(3000), short_term_loss_carried=D(9))

    this_year = realised_year(session, 2026, TODAY)
    its_year = realised_year(session, 2025, TODAY)

    assert this_year.inputs.profile_note is not None
    assert "FY 2025-26" in this_year.inputs.profile_note
    assert (this_year.inputs.items, this_year.inputs.short_carried_in) == ((), D(0))
    assert this_year.tax.total == D(0)
    # FY 2025-26: 3,000 at the slab less the 9 carried in: 2,991 at 25% = 747.75, cess 29.91.
    assert its_year.inputs.profile_note is None
    assert its_year.tax.total == D("777.66")


def test_a_preview_changes_nothing_stored(
    session: Session, reliance: Instrument, shares: Account
) -> None:
    trade(session, shares, RELIANCE, entry(BUY, date(2026, 6, 1), "10", "1000"))
    before = realised_year(session, 2026, TODAY)

    sell(session, shares, RELIANCE, "10")

    assert realised_year(session, 2026, TODAY).items == before.items == ()


@pytest.mark.parametrize(
    ("quantity", "on", "price", "message"),
    [
        ("11", None, None, "The account holds 10 units, fewer than the 11 asked."),
        ("2.5", None, None, "Shares and ETF units are sold in whole units."),
        ("0", None, None, "The quantity must be above zero"),
        ("10", date(2026, 11, 19), None, "A preview is for a sale from today"),
        ("10", date(2027, 12, 1), None, "A preview reaches at most 365 days ahead."),
        ("10", None, "-1", "The price must be above zero"),
    ],
)
def test_a_preview_that_cannot_be_worked_says_why(
    session: Session,
    reliance: Instrument,
    shares: Account,
    quantity: str,
    on: date | None,
    price: str | None,
    message: str,
) -> None:
    trade(session, shares, RELIANCE, entry(BUY, date(2026, 6, 1), "10", "1000"))

    with pytest.raises(PreviewRefusedError, match=message.replace(".", r"\.")):
        sell(session, shares, RELIANCE, quantity, on=on, price=price)


def test_a_holding_with_no_price_asks_for_one(session: Session, shares: Account) -> None:
    instrument(session, TCS, "TCS")
    trade(session, shares, TCS, entry(BUY, date(2026, 6, 1), "10", "3000"))

    with pytest.raises(PreviewRefusedError, match="No daily close is stored"):
        sell(session, shares, TCS, "10")
    # 10 x (3,100 - 3,000) = 1,000 short-term: 20% = 200, cess 8.
    assert sell(session, shares, TCS, "10", price="3100").worked.estimate.total == Decimal(208)


def test_an_account_without_the_holding_is_not_found(
    session: Session, reliance: Instrument, shares: Account
) -> None:
    with pytest.raises(PreviewNotFoundError, match="has no transaction in RELIANCE"):
        sell(session, shares, RELIANCE, "1")
