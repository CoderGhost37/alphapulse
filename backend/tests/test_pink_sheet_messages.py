from dataclasses import replace

import pytest
from pink_workbook import Book, workbook

from alphapulse.macro.catalogue import PINK_SHEET_COMMODITIES
from alphapulse.macro.parse import MacroParseError
from alphapulse.macro.pink_sheet import read


def test_out_of_order_month_keeps_its_four_digit_year() -> None:
    content = workbook(replace(Book(), periods=["2026M09", "0999M01"]))

    with pytest.raises(MacroParseError) as caught:
        read(content, PINK_SHEET_COMMODITIES)

    assert str(caught.value) == ("Monthly Prices A8 is 0999M01, not the month after Sep 2026")
