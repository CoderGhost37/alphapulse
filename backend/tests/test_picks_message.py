"""The fund picks messages from literals: the digest's key, and the price alerts stored before
they were dropped.
"""

from datetime import date

import pytest

from alphapulse.picks.digest import PicksDigest, telegram_body
from alphapulse.picks.message import MESSAGE, PicksBackInRange, PicksGoodPrice, digest_key

# As the picks_prices job stored them, until 24 and 25 Nov 2026.
STORED_GOOD_PRICE = {
    "message": "good_price",
    "month": "2026-10-01",
    "isin": "INE062A01020",
    "name": "State Bank of India",
    "action": "buy",
    "price": "801.00",
    "traded_at": "2026-11-25T05:01:05Z",
    "shares": 42,
    "amount": "33642.00",
    "month_low": "804.00",
}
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


def test_the_digest_has_one_key_per_month_file_and_wording() -> None:
    assert digest_key(date(2026, 10, 1), "0123456789abcdef" * 4) == (
        "fund_picks:2026-10:0123456789ab:v2"
    )


@pytest.mark.parametrize(
    ("stored", "kind"),
    [(STORED_GOOD_PRICE, PicksGoodPrice), (STORED_BACK_IN_RANGE, PicksBackInRange)],
)
def test_a_price_alert_stored_before_they_were_dropped_still_reads(
    stored: dict[str, object], kind: type[PicksGoodPrice | PicksBackInRange]
) -> None:
    found = MESSAGE.validate_python(stored)

    assert isinstance(found, kind)
    assert (found.name, found.isin) == (stored["name"], stored["isin"])


def _line(action: str, n: int) -> dict[str, object]:
    return {
        "action": action,
        "isin": f"INE{n:09d}",
        "name": f"{action.upper()}{n}",
        "shares": "1",
        "amount": "100.0000",
        "close": "100.00",
    }


def test_the_telegram_digest_shows_every_kind_of_order_however_many_sells() -> None:
    sells = [_line("sell", n) for n in range(8)]
    buys = [_line("buy", n) for n in range(8, 11)]
    digest = PicksDigest.model_validate(
        {
            "message": "digest",
            "month": "2026-10-01",
            "file_sha256": "0" * 64,
            "previous_month": "2026-09-01",
            "schemes_read": 328,
            "schemes_expected": 333,
            "entered": [],
            "left": [],
            "holdings_as_of": "2026-11-23",
            "counts": {"sell": 8, "buy": 3},
            "lines": [*sells, *buys],
        }
    )

    text = "\n\n".join(telegram_body(digest))

    assert "SELL4" in text and "SELL5" not in text
    assert "- and 3 more" in text
    assert all(f"BUY{n}" in text for n in range(8, 11))
