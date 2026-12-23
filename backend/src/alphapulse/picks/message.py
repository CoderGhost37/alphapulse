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
PICKS_WHERE = "Open Fund picks in AlphaPulse for why."
# Raise it when the digest's words change: the next `suggestions` run then sends the current
# month again under a new key, and closes the copy in the old words. 2 since 25 Nov 2026, when
# the October digest still told him to wait on 17 of 22 buys and adds; 3 since 23 Dec 2026,
# when Today stopped showing the fund picks plan and the digest points to Fund picks.
DIGEST_WORDING = 3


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
    """Once per month file and wording."""
    return f"fund_picks:{month:%Y-%m}:{file_sha256[:12]}:v{DIGEST_WORDING}"


def headline(digest: PicksDigest) -> str:
    return f"{month_name(digest.month)} fund picks are ready"


def telegram_text(digest: PicksDigest, headline: str, action: str) -> str:
    return "\n\n".join([headline, *telegram_body(digest), action, PICKS_WHERE])
