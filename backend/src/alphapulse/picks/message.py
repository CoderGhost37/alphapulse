"""Every fund picks message, as a `fund_picks` suggestion stores it in `detail`. Only the monthly
digest is built. `MESSAGE` also reads the price alerts stored before 25 Nov 2026, so the inbox
still shows one.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter

from alphapulse.picks.digest import PicksDigest, month_name, telegram_body

PICKS_ACTION = (
    "Consider these changes to follow what India's fund managers hold. Every order is at the "
    "market, about the last close, and you place each one yourself."
)
PICKS_WHERE = "Open Today in AlphaPulse for why."


class _PriceAlert(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    month: date
    isin: str
    name: str
    action: Literal["buy", "add"]
    price: Decimal
    traded_at: AwareDatetime
    shares: int
    amount: Decimal


class PicksGoodPrice(_PriceAlert):
    """Built until 25 Nov 2026, when a trade at or below the fund month's low stopped being
    worth an alert.
    """

    message: Literal["good_price"]
    month_low: Decimal


class PicksBackInRange(_PriceAlert):
    """Built until 24 Nov 2026, when the month's high stopped being a buy limit."""

    message: Literal["back_in_range"]
    month_high: Decimal


PicksMessage = Annotated[
    PicksDigest | PicksGoodPrice | PicksBackInRange, Field(discriminator="message")
]
MESSAGE: TypeAdapter[PicksDigest | PicksGoodPrice | PicksBackInRange] = TypeAdapter(PicksMessage)


def digest_key(month: date, file_sha256: str) -> str:
    return f"fund_picks:{month:%Y-%m}:{file_sha256[:12]}"


def headline(digest: PicksDigest) -> str:
    return f"{month_name(digest.month)} fund picks are ready"


def telegram_text(digest: PicksDigest, headline: str, action: str) -> str:
    return "\n\n".join([headline, *telegram_body(digest), action, PICKS_WHERE])
