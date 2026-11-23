"""Every fund picks message, as a `fund_picks` suggestion stores it in `detail`: the monthly
digest, and the two price alerts for a stock he would buy or add today. `key`, `words` and
`telegram_text` each handle every message, so a new one is a type error until all three do.
"""

import calendar
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, assert_never

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter

from alphapulse.picks.digest import PicksDigest, inr, month_name, telegram_body

PICKS_ACTION = (
    "Consider these changes to follow what India's fund managers hold. The prices come from "
    "stored closes and the funds' month, and you place every order yourself."
)
PRICE_ACTION = "You place the order yourself."
PICKS_WHERE = "Open Today in AlphaPulse for why."

PriceLevel = Literal["good_price", "back_in_range"]


class _PriceAlert(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # The fund month whose range the price was compared with.
    month: date
    isin: str
    name: str
    action: Literal["buy", "add"]
    # The last trade.
    price: Decimal
    traded_at: AwareDatetime
    # Today's order at the last close.
    shares: int
    # The shares at the last trade.
    amount: Decimal


class PicksGoodPrice(_PriceAlert):
    """The last trade is at or below the lowest price of the fund month."""

    message: Literal["good_price"]
    month_low: Decimal


class PicksBackInRange(_PriceAlert):
    """The digest said to wait, and the last trade is at or below the fund month's high."""

    message: Literal["back_in_range"]
    month_high: Decimal


PriceAlert = PicksGoodPrice | PicksBackInRange
PicksMessage = Annotated[
    PicksDigest | PicksGoodPrice | PicksBackInRange, Field(discriminator="message")
]
MESSAGE: TypeAdapter[PicksDigest | PicksGoodPrice | PicksBackInRange] = TypeAdapter(PicksMessage)


def digest_key(month: date, file_sha256: str) -> str:
    return f"fund_picks:{month:%Y-%m}:{file_sha256[:12]}"


def price_key(level: PriceLevel, month: date, isin: str) -> str:
    return f"picks_price:{month:%Y-%m}:{level}:{isin}"


def key(message: PicksDigest | PriceAlert) -> str:
    """The suggestion's key: a digest once per month file, each price alert once per stock and
    fund month however often the price crosses.
    """
    match message:
        case PicksDigest(month=month, file_sha256=sha):
            return digest_key(month, sha)
        case PicksGoodPrice() | PicksBackInRange():
            return price_key(message.message, message.month, message.isin)
        case _:
            assert_never(message)


def words(message: PicksDigest | PriceAlert) -> tuple[str, str]:
    """The suggestion's headline and action."""
    match message:
        case PicksDigest(month=month):
            return f"{month_name(month)} fund picks are ready", PICKS_ACTION
        case PicksGoodPrice(name=name):
            return f"Good price: {name}", PRICE_ACTION
        case PicksBackInRange(name=name):
            return f"Back in range: {name}", PRICE_ACTION
        case _:
            assert_never(message)


def _order(alert: PriceAlert) -> str:
    plural = "share" if alert.shares == 1 else "shares"
    match alert.action:
        case "buy":
            return f"It is on your buy list: about {inr(alert.amount)} ({alert.shares} {plural})."
        case "add":
            return (
                f"It is on your list to add to: about {inr(alert.amount)} "
                f"({alert.shares} more {plural})."
            )


def telegram_text(message: PicksDigest | PriceAlert, headline: str, action: str) -> str:
    match message:
        case PicksDigest():
            return "\n\n".join([headline, *telegram_body(message), action, PICKS_WHERE])
        case PicksGoodPrice(month=month, price=price, month_low=low):
            said = (
                f"Now {inr(price, 2)}. That is at or below {inr(low, 2)}, the lowest price it "
                f"traded at in {calendar.month_name[month.month]}, the month funds disclosed. "
                "No fund could have paid less that month."
            )
        case PicksBackInRange(month=month, price=price, month_high=high):
            said = (
                f"Now {inr(price, 2)}. The {calendar.month_name[month.month]} list said to wait "
                f"for {inr(high, 2)} or lower."
            )
        case _:
            assert_never(message)
    return "\n".join([headline, said, _order(message), f"{action} {PICKS_WHERE}"])
