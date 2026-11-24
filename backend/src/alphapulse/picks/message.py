"""Every fund picks message, as a `fund_picks` suggestion stores it in `detail`: the monthly
digest, and the good price alert for a stock he would buy or add today. `key`, `words` and
`telegram_text` each handle every message built now, so a new one is a type error until all
three do. `MESSAGE` also reads the back in range alert, built until 24 Nov 2026.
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
PRICE_NOT_A_LIMIT = (
    "Buys on the list are at the market, so this is a reminder, not a price to wait for."
)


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
    """The last trade is at or below the lowest price of the fund month. A reminder of a buy or
    add still to place, never a price to wait for.
    """

    message: Literal["good_price"]
    month_low: Decimal


class PicksBackInRange(_PriceAlert):
    """Never built since 24 Nov 2026, when the month's high stopped being a buy limit. Kept so
    the alerts stored before then still read.
    """

    message: Literal["back_in_range"]
    month_high: Decimal


PicksMessage = Annotated[
    PicksDigest | PicksGoodPrice | PicksBackInRange, Field(discriminator="message")
]
MESSAGE: TypeAdapter[PicksDigest | PicksGoodPrice | PicksBackInRange] = TypeAdapter(PicksMessage)


def digest_key(month: date, file_sha256: str) -> str:
    return f"fund_picks:{month:%Y-%m}:{file_sha256[:12]}"


def price_key(month: date, isin: str) -> str:
    return f"picks_price:{month:%Y-%m}:good_price:{isin}"


def key(message: PicksDigest | PicksGoodPrice) -> str:
    """The suggestion's key: a digest once per month file, a good price once per stock and fund
    month however often the price crosses.
    """
    match message:
        case PicksDigest(month=month, file_sha256=sha):
            return digest_key(month, sha)
        case PicksGoodPrice(month=month, isin=isin):
            return price_key(month, isin)
        case _:
            assert_never(message)


def words(message: PicksDigest | PicksGoodPrice) -> tuple[str, str]:
    """The suggestion's headline and action."""
    match message:
        case PicksDigest(month=month):
            return f"{month_name(month)} fund picks are ready", PICKS_ACTION
        case PicksGoodPrice(name=name):
            return f"Good price: {name}", PRICE_ACTION
        case _:
            assert_never(message)


def _order(alert: PicksGoodPrice) -> str:
    plural = "share" if alert.shares == 1 else "shares"
    match alert.action:
        case "buy":
            return (
                f"If you have not bought it yet, it is on your buy list: about "
                f"{inr(alert.amount)} ({alert.shares} {plural})."
            )
        case "add":
            return (
                f"If you have not added to it yet, it is on your list to add to: about "
                f"{inr(alert.amount)} ({alert.shares} more {plural})."
            )


def telegram_text(message: PicksDigest | PicksGoodPrice, headline: str, action: str) -> str:
    match message:
        case PicksDigest():
            return "\n\n".join([headline, *telegram_body(message), action, PICKS_WHERE])
        case PicksGoodPrice(month=month, price=price, month_low=low):
            said = (
                f"Now {inr(price, 2)}, at or below {inr(low, 2)}, the lowest price it traded at "
                f"in {calendar.month_name[month.month]}, the month funds disclosed."
            )
            return "\n".join(
                [headline, said, _order(message), PRICE_NOT_A_LIMIT, f"{action} {PICKS_WHERE}"]
            )
        case _:
            assert_never(message)
