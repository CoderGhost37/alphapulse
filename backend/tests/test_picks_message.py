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
ETERNAL = PicksBackInRange(
    message="back_in_range",
    month=OCTOBER,
    isin="INE758T01015",
    name="Eternal",
    action="add",
    price=D("317.45"),
    traded_at=TRADED,
    shares=1,
    amount=D("317.45"),
    month_high=D("318.00"),
)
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


def said(message: PicksDigest | PicksGoodPrice | PicksBackInRange) -> str:
    return telegram_text(message, *words(message))


def test_a_good_price_says_no_fund_paid_less_and_sizes_todays_order() -> None:
    assert said(SBI) == (
        "Good price: State Bank of India\n"
        "Now ₹801.00. That is at or below ₹804.00, the lowest price it traded at in October, "
        "the month funds disclosed. No fund could have paid less that month.\n"
        "It is on your buy list: about ₹33,642 (42 shares).\n"
        "You place the order yourself. Open Today in AlphaPulse for why."
    )


def test_back_in_range_names_the_lists_ceiling_and_an_add_says_more_shares() -> None:
    assert said(ETERNAL) == (
        "Back in range: Eternal\n"
        "Now ₹317.45. The October list said to wait for ₹318.00 or lower.\n"
        "It is on your list to add to: about ₹317 (1 more share).\n"
        "You place the order yourself. Open Today in AlphaPulse for why."
    )


def test_each_level_has_one_key_per_stock_and_fund_month_and_the_digest_one_per_file() -> None:
    assert key(SBI) == "picks_price:2026-10:good_price:INE062A01020"
    assert key(ETERNAL) == "picks_price:2026-10:back_in_range:INE758T01015"
    assert key(DIGEST) == "fund_picks:2026-10:0123456789ab"


def test_a_stored_message_reads_back_as_its_own_kind() -> None:
    for message in (SBI, ETERNAL, DIGEST):
        assert MESSAGE.validate_python(message.model_dump(mode="json")) == message
