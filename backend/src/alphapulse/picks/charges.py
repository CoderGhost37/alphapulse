"""The estimated charges on one equity delivery trade at Groww. Pure.

The constants are Groww's equity delivery schedule as known on `CHECKED_ON`. Groww's pricing
pages refuse this server, so on that day they could not be checked against Groww's own page.
They are estimates: a Groww contract note states what was charged.

GST is on brokerage, the exchange charge, the SEBI charge and the DP charge, never on STT or
stamp duty. The DP charge is per stock sold. Each part is rounded to the paisa.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

CHECKED_ON = date(2026, 11, 25)

BROKERAGE_PCT = Decimal("0.1")
BROKERAGE_MAX = Decimal(20)
BROKERAGE_MIN = Decimal(5)
STT_PCT = Decimal("0.1")
STAMP_DUTY_PCT = Decimal("0.015")
EXCHANGE_PCT = Decimal("0.00297")
SEBI_PCT = Decimal("0.0001")
INVESTOR_PROTECTION_PCT = Decimal("0.0001")
GST_PCT = Decimal(18)
DP_CHARGE = Decimal(20)

PAISA = Decimal("0.01")
HUNDRED = Decimal(100)
ZERO = Decimal(0)


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class Charges:
    brokerage: Decimal
    stt: Decimal
    stamp_duty: Decimal
    exchange: Decimal
    sebi: Decimal
    investor_protection: Decimal
    dp: Decimal
    gst: Decimal

    @property
    def total(self) -> Decimal:
        return (
            self.brokerage
            + self.stt
            + self.stamp_duty
            + self.exchange
            + self.sebi
            + self.investor_protection
            + self.dp
            + self.gst
        )


def _paise(value: Decimal) -> Decimal:
    return value.quantize(PAISA, rounding=ROUND_HALF_UP)


def _pct(amount: Decimal, percent: Decimal) -> Decimal:
    return _paise(amount * percent / HUNDRED)


def charges(side: Side, amount: Decimal) -> Charges:
    """The charges on buying or selling `amount` rupees of one stock for delivery."""
    if amount <= 0:
        raise ValueError("a trade's amount is above zero")
    brokerage = min(BROKERAGE_MAX, max(BROKERAGE_MIN, _pct(amount, BROKERAGE_PCT)))
    exchange = _pct(amount, EXCHANGE_PCT)
    sebi = _pct(amount, SEBI_PCT)
    dp = DP_CHARGE if side is Side.SELL else ZERO
    return Charges(
        brokerage=brokerage,
        stt=_pct(amount, STT_PCT),
        stamp_duty=_pct(amount, STAMP_DUTY_PCT) if side is Side.BUY else ZERO,
        exchange=exchange,
        sebi=sebi,
        investor_protection=_pct(amount, INVESTOR_PROTECTION_PCT),
        dp=dp,
        gst=_pct(brokerage + exchange + sebi + dp, GST_PCT),
    )
