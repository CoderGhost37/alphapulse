"""The fund picks messages from literals: the digest's key, and the price alerts stored before
they were dropped.
"""

from datetime import date

import pytest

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
