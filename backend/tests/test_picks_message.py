"""The fund picks messages from literals: each one's key and its Telegram words."""

from datetime import date, datetime
from decimal import Decimal

from alphapulse.clock import IST
from alphapulse.picks.digest import PicksDigest
from alphapulse.picks.message import (
    MESSAGE,
    PicksBackInRange,
    PicksGoodPrice,
    key,
    telegram_text,
    words,
)

D = Decimal
OCTOBER = date(2026, 10, 1)
TRADED = datetime(2026, 11, 24, 10, 31, 5, tzinfo=IST)
SBI = PicksGoodPrice(
    message="good_price",
    month=OCTOBER,
    isin="INE062A01020",
    name="State Bank of India",
    action="buy",
    price=D("801.00"),
    traded_at=TRADED,
    shares=42,
    amount=D("33642.00"),
    month_low=D("804.00"),
)
ETERNAL = PicksGoodPrice(
    message="good_price",
    month=OCTOBER,
    isin="INE758T01015",
    name="Eternal",
    action="add",
    price=D("296.10"),
    traded_at=TRADED,
    shares=1,
    amount=D("296.10"),
    month_low=D("297.00"),
)
# As the picks_prices job stored it before 24 Nov 2026.
STORED_BACK_IN_RANGE = {
    "message": "back_in_range",
    "month": "2026-10-01",
    "isin": "INE758T01015",
    "name": "Eternal",
    "action": "add",
    "price": "317.45",
    "traded_at": "2026-11-24T05:01:05Z",
    "shares": 1,
    "amount": "317.45",
    "month_high": "318.00",
}
DIGEST = PicksDigest(
    message="digest",
    month=OCTOBER,
    file_sha256="0123456789abcdef" * 4,
    previous_month=None,
    schemes_read=330,
    schemes_expected=333,
    entered=[],
    left=[],
    holdings_as_of=None,
    counts={},
    lines=[],
)


def said(message: PicksDigest | PicksGoodPrice) -> str:
    return telegram_text(message, *words(message))


def test_a_good_price_is_a_reminder_of_todays_order_and_never_a_reason_to_wait() -> None:
    assert said(SBI) == (
        "Good price: State Bank of India\n"
        "Now ₹801.00, at or below ₹804.00, the lowest price it traded at in October, the month "
        "funds disclosed.\n"
        "If you have not bought it yet, it is on your buy list: about ₹33,642 (42 shares).\n"
        "Buys on the list are at the market, so this is a reminder, not a price to wait for.\n"
        "You place the order yourself. Open Today in AlphaPulse for why."
    )


def test_a_good_price_on_an_add_says_more_shares() -> None:
    assert (
        "If you have not added to it yet, it is on your list to add to: about ₹296 (1 more share)."
    ) in said(ETERNAL).split("\n")


def test_a_good_price_has_one_key_per_stock_and_fund_month_and_the_digest_one_per_file() -> None:
    assert key(SBI) == "picks_price:2026-10:good_price:INE062A01020"
    assert key(DIGEST) == "fund_picks:2026-10:0123456789ab"


def test_a_stored_message_reads_back_as_its_own_kind() -> None:
    for message in (SBI, ETERNAL, DIGEST):
        assert MESSAGE.validate_python(message.model_dump(mode="json")) == message


def test_a_back_in_range_alert_stored_before_the_buy_limit_went_still_reads() -> None:
    found = MESSAGE.validate_python(STORED_BACK_IN_RANGE)

    assert isinstance(found, PicksBackInRange)
    assert (found.name, found.month_high) == ("Eternal", D("318.00"))
