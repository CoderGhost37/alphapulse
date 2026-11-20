"""Which AMFI category texts are one category for comparing schemes."""

import pytest

from alphapulse.funds.categories import peer_category, raw_categories


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("Equity Scheme - Flexi Cap Fund", "Equity Schemes - Flexi Cap Fund", True),
        ("Hybrid Scheme - Arbitrage Fund", "Hybrid Schemes  -  Arbitrage Fund", True),
        ("Equity Scheme - Flexi Cap Fund", "equity scheme - flexi cap fund", True),
        ("Equity Scheme - Large Cap Fund", "Equity Scheme - Large & Mid Cap Fund", False),
        (
            "Debt Scheme - Short Duration Fund",
            "Income/Debt Oriented Schemes - Short Term Fund",
            False,
        ),
    ],
)
def test_only_spellings_of_one_category_are_joined(first: str, second: str, same: bool) -> None:
    assert (peer_category(first) == peer_category(second)) is same


def test_no_category_is_no_peer_category() -> None:
    assert peer_category(None) is None
    assert peer_category("  ") is None


def test_raw_categories_lists_the_most_common_spelling_first() -> None:
    texts = raw_categories(
        [
            "Equity Schemes - Flexi Cap Fund",
            "Equity Scheme - Flexi Cap Fund",
            "Equity Scheme - Flexi Cap Fund",
            None,
        ]
    )

    assert texts == {
        "equity scheme - flexi cap fund": [
            "Equity Scheme - Flexi Cap Fund",
            "Equity Schemes - Flexi Cap Fund",
        ]
    }
