"""Capital loss set-off and carried-forward losses, against hand calculations.

The set-off tests use the seeded profile (slab 25%, no surcharge, 4% cess) and the charges a
sale in FY 2026-27 meets: short-term at the slab, 20% under 111A, 12.5% under 112A over a
₹1.25 lakh yearly exemption, and 12.5% under 112. The preview tests run at 20 Nov 2026 16:00
IST against the stored rules.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from ledger_seed import BUY, GOLDBEES, NOW, SELL, TCS, D, close, demat, entry, instrument, trade
from sqlalchemy.orm import Session

from alphapulse.models import Account, Instrument
from alphapulse.models.enums import AssetClass, TaxTerm
from alphapulse.tax.preview import Preview, preview
from alphapulse.tax.profile import SEEDED_PROFILE, TaxProfile, tax_profile
from alphapulse.tax.profile import set_tax_profile as save_profile
from alphapulse.tax.rules import sync_tax_rules
from alphapulse.tax.setoff import Charge, Loss, YearItem, YearTax, year_tax

SLAB = Charge(TaxTerm.SHORT, D(25), "slab", None, "slab")
STCG_111A = Charge(TaxTerm.SHORT, D(20), "rule", None, "111A")
LTCG_112A = Charge(TaxTerm.LONG, D("12.5"), "rule", D(125000), "112A")
LTCG_112 = Charge(TaxTerm.LONG, D("12.5"), "rule", None, "112")


def year(
    *items: tuple[str, Charge],
    profile: TaxProfile = SEEDED_PROFILE,
    short_carried: str = "0",
    long_carried: str = "0",
) -> YearTax:
    entered = [YearItem("sale", "an item", D(gain), charge, None) for gain, charge in items]
    return year_tax(entered, profile, short_carried=D(short_carried), long_carried=D(long_carried))


def steps(result: YearTax) -> list[tuple[Loss, str, Decimal]]:
    return [(step.loss, step.charge.section, step.amount) for step in result.steps]


def carried(result: YearTax) -> tuple[Decimal, Decimal]:
    return result.carried_forward(TaxTerm.SHORT), result.carried_forward(TaxTerm.LONG)


def test_a_short_term_loss_goes_first_against_the_slab_gain_at_25_percent() -> None:
    result = year(("-10000", STCG_111A), ("10000", SLAB), ("10000", STCG_111A))

    # Against the slab gain it saves 25%, against the 111A gain 20%. So the slab gain is
    # wiped and the 111A gain of 10,000 pays 2,000, cess 80, total 2,080.
    assert steps(result) == [(Loss.SHORT_THIS_YEAR, "slab", D(10000))]
    assert (result.tax, result.total) == (D(2000), D(2080))
    assert carried(result) == (D(0), D(0))


def test_a_short_term_loss_goes_against_111a_when_the_slab_is_lower() -> None:
    low = replace(SEEDED_PROFILE, slab_percent=D(5))
    slab = replace(SLAB, rate_percent=D(5))

    result = year(("-10000", slab), ("10000", slab), ("10000", STCG_111A), profile=low)

    # The 111A gain saves 20% and the slab gain 5%: 10,000 at 5% = 500, cess 20, total 520.
    assert steps(result) == [(Loss.SHORT_THIS_YEAR, "111A", D(10000))]
    assert result.total == D(520)


def test_a_short_term_loss_also_absorbs_long_term_gains() -> None:
    result = year(("-3000", SLAB), ("10000", LTCG_112))

    # 10,000 - 3,000 = 7,000 at 12.5% = 875, cess 35, total 910.
    assert steps(result) == [(Loss.SHORT_THIS_YEAR, "112", D(3000))]
    assert result.total == D(910)


def test_a_long_term_loss_is_set_off_only_against_long_term_gains() -> None:
    result = year(("-10000", LTCG_112), ("8000", SLAB), ("3000", LTCG_112A))

    # Only the 3,000 long-term gain can take it; 7,000 is carried forward. The slab gain of
    # 8,000 pays 25% = 2,000, cess 80, total 2,080.
    assert steps(result) == [(Loss.LONG_THIS_YEAR, "112A", D(3000))]
    assert result.total == D(2080)
    assert carried(result) == (D(0), D(7000))


def test_the_112a_exemption_applies_after_set_off() -> None:
    result = year(("-20000", SLAB), ("150000", LTCG_112A))

    # 150,000 - 20,000 = 130,000, of which 125,000 is exempt: 5,000 at 12.5% = 625, cess 25.
    (line,) = result.charges
    assert (line.set_off, line.remaining, line.exemption_used, line.taxable) == (
        D(20000),
        D(130000),
        D(125000),
        D(5000),
    )
    assert result.total == D(650)


def test_a_long_term_loss_goes_against_a_112_gain_before_an_exempt_112a_gain() -> None:
    result = year(("-20000", LTCG_112A), ("100000", LTCG_112A), ("20000", LTCG_112))

    # The 112A gain sits inside the exemption, so a loss there saves nothing. Against the 112
    # gain it saves 12.5%, and the tax is nil.
    assert steps(result) == [(Loss.LONG_THIS_YEAR, "112", D(20000))]
    assert result.total == D(0)


def test_this_years_losses_are_set_off_before_the_losses_carried_in() -> None:
    result = year(("-5000", SLAB), ("8000", SLAB), short_carried="10000")

    # This year's 5,000 first, then 3,000 of the 10,000 carried in; 7,000 carries on.
    assert steps(result) == [
        (Loss.SHORT_THIS_YEAR, "slab", D(5000)),
        (Loss.SHORT_CARRIED, "slab", D(3000)),
    ]
    assert result.total == D(0)
    assert carried(result) == (D(7000), D(0))


def test_this_years_short_term_loss_leaves_long_term_gains_to_a_carried_long_term_loss() -> None:
    low = replace(SEEDED_PROFILE, slab_percent=D(5))
    slab = replace(SLAB, rate_percent=D(5))

    result = year(
        ("-10000", slab), ("10000", slab), ("10000", LTCG_112), profile=low, long_carried="10000"
    )

    # Taken alone, this year's loss would save most against the 12.5% gain. But then the
    # carried long-term loss, which can take only long-term gains, would find none. So this
    # year's loss takes the slab gain and the carried loss the 112 gain: no tax at all.
    assert steps(result) == [
        (Loss.SHORT_THIS_YEAR, "slab", D(10000)),
        (Loss.LONG_CARRIED, "112", D(10000)),
    ]
    assert result.total == D(0)
    assert carried(result) == (D(0), D(0))


def test_a_long_term_loss_is_used_before_a_short_term_one_when_the_tax_is_the_same() -> None:
    result = year(("-10000", SLAB), ("-10000", LTCG_112), ("10000", LTCG_112))

    # Either loss wipes the gain. The short-term one carries forward, since it can later
    # absorb any gain.
    assert steps(result) == [(Loss.LONG_THIS_YEAR, "112", D(10000))]
    assert carried(result) == (D(10000), D(0))


def test_an_item_that_cannot_be_estimated_leaves_the_year_incomplete() -> None:
    result = year_tax(
        [
            YearItem("sale", "a lot", D(-100), None, "Rule x needs review."),
            YearItem("sale", "another", D(500), SLAB, None),
        ],
        SEEDED_PROFILE,
    )

    assert result.cannot_estimate == ("Rule x needs review.",)
    assert not result.complete


# Through the preview, with stored rules.


@pytest.fixture(autouse=True)
def rules(session: Session) -> None:
    sync_tax_rules(session, now=NOW)


@pytest.fixture
def shares(session: Session) -> Account:
    return demat(session)


@pytest.fixture
def gold(session: Session) -> Instrument:
    row = instrument(session, GOLDBEES, "GOLDBEES", AssetClass.GOLD)
    close(session, row, date(2026, 11, 19), "75")
    return row


def profile(session: Session, **changes: object) -> None:
    current, _ = tax_profile(session)
    save_profile(session, replace(current, **changes), now=NOW)  # type: ignore[arg-type]


def sell(session: Session, account: Account, target: str, quantity: str) -> Preview:
    return preview(
        session,
        account_id=account.id,
        target_key=target,
        quantity=D(quantity),
        sale_date=None,
        price=None,
        now=NOW,
    )


def test_a_gold_etf_loss_is_worth_the_tax_it_saves_on_the_profiles_gains(
    session: Session, gold: Instrument, shares: Account
) -> None:
    profile(session, realised_stcg_slab=D(3000), realised_ltcg_other=D(10000))
    trade(session, shares, GOLDBEES, entry(BUY, date(2024, 10, 1), "100", "90", stt_paid=False))
    trade(session, shares, GOLDBEES, entry(BUY, date(2026, 2, 2), "100", "80", stt_paid=False))

    found = sell(session, shares, GOLDBEES, "200")

    # Long-term lot: 100 x (75 - 90) = -1,500. Short-term lot: 100 x (75 - 80) = -500.
    view = found.worked.year
    assert [item.gain for item in view.items if item.source == "sale"] == [D(-1500), D(-500)]
    # Without the sale: 3,000 at 25% = 750 and 10,000 at 12.5% = 1,250; 2,000, cess 80, 2,080.
    assert view.without_sale.total == D(2080)
    # With it: the short-term 500 takes the slab gain (25%), the long-term 1,500 the 112 gain.
    # 2,500 at 25% = 625 and 8,500 at 12.5% = 1,062.5: 1,687.5, cess 67.5, total 1,755.
    assert [(s.loss, s.charge.term, s.amount) for s in view.with_sale.steps] == [
        (Loss.SHORT_THIS_YEAR, TaxTerm.SHORT, D(500)),
        (Loss.LONG_THIS_YEAR, TaxTerm.LONG, D(1500)),
    ]
    assert view.with_sale.total == D(1755)
    assert view.sale_tax == D(-325)
    # The sale alone, rule by rule, shows only that its losses are taxed at nothing.
    assert found.worked.estimate.total == D(0)


def test_a_net_loss_sale_with_nothing_to_absorb_it_carries_forward(
    session: Session, gold: Instrument, shares: Account
) -> None:
    trade(session, shares, GOLDBEES, entry(BUY, date(2024, 10, 1), "100", "90", stt_paid=False))

    view = sell(session, shares, GOLDBEES, "100").worked.year

    assert view.sale_tax == D(0)
    assert view.with_sale.carried_forward(TaxTerm.LONG) == D(1500)
    assert view.with_sale.steps == ()


def test_the_profiles_carried_losses_absorb_the_sales_gain(
    session: Session, shares: Account
) -> None:
    close(session, instrument(session, TCS, "TCS"), date(2026, 11, 19), "4000")
    profile(session, short_term_loss_carried=D(30000), long_term_loss_carried=D(50000))
    trade(session, shares, TCS, entry(BUY, date(2026, 5, 4), "100", "3000"))
    trade(session, shares, TCS, entry(BUY, date(2026, 5, 5), "50", "3000"))
    trade(session, shares, TCS, entry(SELL, date(2026, 6, 1), "50", "3500"))

    view = sell(session, shares, TCS, "100").worked.year

    # The June sell: 50 x 500 = 25,000 short-term at 20%. The sale: 100 x 1,000 = 100,000
    # short-term at 20%. The carried long-term loss cannot touch short-term gains, so the
    # 30,000 short-term loss is all that is used: without the sale it takes the 25,000 (no
    # tax) and carries 5,000; with the sale it takes all 30,000, leaving 95,000 at 20% =
    # 19,000, cess 760, total 19,760.
    assert view.without_sale.total == D(0)
    assert view.with_sale.total == D(19760)
    assert view.sale_tax == D(19760)
    assert view.with_sale.carried_forward(TaxTerm.SHORT) == D(0)
    assert view.with_sale.carried_forward(TaxTerm.LONG) == D(50000)


def test_a_profile_for_another_year_is_left_out_of_the_year_view(
    session: Session, gold: Instrument, shares: Account
) -> None:
    profile(session, financial_year=2025, realised_stcg_slab=D(3000), short_term_loss_carried=D(9))
    trade(session, shares, GOLDBEES, entry(BUY, date(2024, 10, 1), "100", "60", stt_paid=False))

    view = sell(session, shares, GOLDBEES, "100").worked.year

    assert view.profile_note is not None and "FY 2025-26" in view.profile_note
    assert [item.source for item in view.items] == ["sale"]
    assert view.short_carried_in == D(0)
    # 100 x 15 = 1,500 at 12.5% = 187.5, cess 7.5.
    assert view.sale_tax == D(195)
