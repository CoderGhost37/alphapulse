"""The estimated Groww charges on one equity delivery trade, against hand calculations."""

from decimal import Decimal

import pytest

from alphapulse.picks.charges import Charges, Side, charges

D = Decimal


def test_a_buy_pays_stamp_duty_and_no_dp_charge() -> None:
    found = charges(Side.BUY, D(10000))

    # Brokerage 0.1% = 10, inside 5 to 20. STT 0.1% = 10. Stamp 0.015% = 1.50. Exchange
    # 0.00297% = 0.297, so 0.30. SEBI and investor protection 0.0001% = 0.01 each. GST 18% of
    # 10 + 0.30 + 0.01 = 1.8558, so 1.86.
    assert found == Charges(
        brokerage=D("10.00"),
        stt=D("10.00"),
        stamp_duty=D("1.50"),
        exchange=D("0.30"),
        sebi=D("0.01"),
        investor_protection=D("0.01"),
        dp=D(0),
        gst=D("1.86"),
    )
    assert found.total == D("23.68")


def test_a_sale_caps_brokerage_and_pays_the_dp_charge_with_gst_on_it() -> None:
    found = charges(Side.SELL, D(100000))

    # Brokerage 0.1% = 100, capped at 20. STT 100. No stamp duty. Exchange 2.97. SEBI and
    # investor protection 0.10 each. DP 20. GST 18% of 20 + 2.97 + 0.10 + 20 = 7.7526, so 7.75.
    assert (found.brokerage, found.stt, found.stamp_duty, found.dp, found.gst) == (
        D(20),
        D("100.00"),
        D(0),
        D(20),
        D("7.75"),
    )
    assert found.total == D("150.92")


def test_a_small_trade_pays_the_minimum_brokerage() -> None:
    found = charges(Side.BUY, D(1000))

    # Brokerage 0.1% = 1, raised to 5. GST 18% of 5 + 0.03 = 0.9054, so 0.91.
    assert (found.brokerage, found.gst, found.total) == (D(5), D("0.91"), D("7.09"))


def test_stt_and_stamp_duty_carry_no_gst() -> None:
    bigger = charges(Side.BUY, D(200000))
    found = charges(Side.BUY, D(100000))

    # Doubling the amount doubles STT and stamp duty, while brokerage stays at the cap, so the
    # GST moves only with the exchange and SEBI charges.
    assert (bigger.stt, bigger.stamp_duty) == (2 * found.stt, 2 * found.stamp_duty)
    taxed = bigger.brokerage + bigger.exchange + bigger.sebi + bigger.dp
    assert bigger.gst == (taxed * D("0.18")).quantize(D("0.01"))


def test_a_trade_of_nothing_is_refused() -> None:
    with pytest.raises(ValueError, match="above zero"):
        charges(Side.SELL, D(0))
