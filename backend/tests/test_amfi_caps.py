"""Reading AMFI's market-cap list: exact averages and ranks as saved, SEBI's categories, and
every way a file outside the known layout is refused.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from amfi_workbook import (
    CANARY,
    DEC_2025,
    JUN_2026,
    REAL_ROWS,
    Book,
    Raw,
    Row,
    book,
    pack,
    parts,
    workbook,
)

from alphapulse.models.enums import CapCategory
from alphapulse.universe.amfi_caps import CapEntry, CapFileError, read_cap_file

LABELS = {
    "Large Cap": CapCategory.LARGE,
    "Mid Cap": CapCategory.MID,
    "Small Cap": CapCategory.SMALL,
}
JUN_BOOK = book(JUN_2026)
JUN_FILE = read_cap_file(workbook(JUN_BOOK))
DEC_FILE = read_cap_file(workbook(book(DEC_2025)))
# Enough rows for a full list, so a refusal test changes one thing on a small file.
SHORT = JUN_BOOK.first(260)


@pytest.mark.parametrize(
    ("period", "size", "counts"),
    [
        (JUN_2026, 5427, {CapCategory.LARGE: 100, CapCategory.MID: 150, CapCategory.SMALL: 5177}),
        (DEC_2025, 5372, {CapCategory.LARGE: 100, CapCategory.MID: 150, CapCategory.SMALL: 5122}),
    ],
)
def test_reads_every_real_row_exactly_at_its_rank(
    period: date, size: int, counts: dict[CapCategory, int]
) -> None:
    found = JUN_FILE if period == JUN_2026 else DEC_FILE

    assert found.period_end == period
    assert len(found.entries) == size
    assert Counter(entry.category for entry in found.entries) == counts
    for row in REAL_ROWS[period]:
        entry = found.entries[row.rank - 1]
        assert entry == CapEntry(
            rank=row.rank,
            isin=row.isin,
            company_name=row.name,
            category=LABELS[row.category],
            average_crore=Decimal(row.average),
        )
        # The same digits and exponent as the cell's text: nothing rounded or normalised.
        assert entry.average_crore.as_tuple() == Decimal(row.average).as_tuple()


def test_saved_formula_results_are_used_as_they_are() -> None:
    first, last = JUN_FILE.entries[0], JUN_FILE.entries[-1]

    assert (first.rank, first.average_crore) == (1, Decimal("1873286.7750478899"))
    assert str(last.average_crore) == "0.024500000000000001"


def test_an_average_is_kept_beside_a_bse_value_of_zero() -> None:
    tail = DEC_FILE.entries[5362]

    assert (tail.rank, tail.isin) == (5363, "INE721V01019")
    assert tail.average_crore == Decimal("0.00049799999999999996")


@pytest.mark.parametrize(
    ("period", "rank", "category"),
    [
        (JUN_2026, 100, CapCategory.LARGE),
        (JUN_2026, 101, CapCategory.MID),
        (JUN_2026, 250, CapCategory.MID),
        (JUN_2026, 251, CapCategory.SMALL),
        (DEC_2025, 100, CapCategory.LARGE),
        (DEC_2025, 101, CapCategory.MID),
        (DEC_2025, 250, CapCategory.MID),
        (DEC_2025, 251, CapCategory.SMALL),
    ],
)
def test_ranks_at_the_edges_of_the_bands(period: date, rank: int, category: CapCategory) -> None:
    found = JUN_FILE if period == JUN_2026 else DEC_FILE

    assert found.entries[rank - 1].category is category


def test_reit_units_and_issuers_with_two_isins_keep_their_own_rows() -> None:
    by_isin = {entry.isin: entry for entry in JUN_FILE.entries}

    reits = [entry for entry in JUN_FILE.entries if entry.isin[7:9] == "25"]
    assert [(entry.rank, entry.category) for entry in reits] == [
        (195, CapCategory.MID),
        (220, CapCategory.MID),
        (242, CapCategory.MID),
        (265, CapCategory.SMALL),
        (296, CapCategory.SMALL),
        (314, CapCategory.SMALL),
    ]
    assert [by_isin[isin].rank for isin in ("INE039O01029", "INE039O01011")] == [1050, 1051]
    assert [by_isin[isin].rank for isin in ("INE268L01046", "INE268L01020")] == [3452, 3454]


def test_document_properties_never_reach_the_list() -> None:
    assert CANARY in str(parts(SHORT))
    assert CANARY not in repr(read_cap_file(workbook(SHORT)))


def number(value: str) -> Raw:
    return Raw('s="2"', f"<v>{value}</v>")


def text(value: str) -> Raw:
    return Raw('t="inlineStr"', f"<is><t>{value}</t></is>")


def row(rank: int, change: Callable[[Row], Row]) -> Callable[[Book], Book]:
    return lambda b: b.with_row(change(b.row(rank)))


def cell(ref: str, raw: Raw) -> Callable[[Book], Book]:
    return lambda b: b.with_cell(ref, raw)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        pytest.param(
            cell("A5", Raw('s="3"', '<f t="shared" si="0"/>')),
            "FINAL A5 holds a formula with no cached result, not a rank",
            id="rank-formula-no-cache",
        ),
        pytest.param(
            cell("J5", Raw('t="e"', "<f>AVERAGE(E5,G5,I5)</f><v>#DIV/0!</v>")),
            "FINAL J5 holds a formula with the error '#DIV/0!', not an average market cap",
            id="error-cache",
        ),
        pytest.param(
            cell("J5", Raw('t="str"', "<f>TEXT(E5)</f><v>1116490.6</v>")),
            "FINAL J5 holds a formula with the text '1116490.6', not an average market cap",
            id="string-cache",
        ),
        pytest.param(
            cell("J5", Raw('t="b"', "<f>E5&gt;0</f><v>1</v>")),
            "FINAL J5 holds a formula with the boolean '1', not an average market cap",
            id="boolean-cache",
        ),
        pytest.param(
            cell("J5", Raw("", "<f>E5</f>")),
            "FINAL J5 holds a formula with no cached result",
            id="average-no-cache",
        ),
        pytest.param(
            cell("E5", Raw("", "<f>J5</f><v>1113793.5644059698</v>")),
            "FINAL E5 holds a formula; only Sr. No. and the average may be formulas",
            id="formula-in-an-exchange-column",
        ),
        pytest.param(
            cell("K5", Raw('t="str"', '<f>"Large Cap"</f><v>Large Cap</v>')),
            "FINAL K5 holds a formula; only Sr. No. and the average may be formulas",
            id="formula-category",
        ),
        pytest.param(
            cell("C5", Raw('t="str"', '<f>"INE397D01024"</f><v>INE397D01024</v>')),
            "FINAL C5 holds a formula",
            id="formula-isin",
        ),
        pytest.param(
            lambda b: replace(b, extra_sheets=["Notes"]),
            "the workbook has 2 sheets, not one",
            id="two-sheets",
        ),
        pytest.param(
            lambda b: replace(
                b, headers=[*b.headers[:6], "NSE 6 month Avg Total Market Cap", *b.headers[7:]]
            ),
            "FINAL G2 holds the text 'NSE 6 month Avg Total Market Cap', not the header "
            "'NSE 6 month Avg Total Market Cap (Rs. Crs.)'",
            id="changed-header",
        ),
        pytest.param(
            lambda b: replace(b, title="Average Market Capitalization of listed companies"),
            "FINAL A1 says 'Average Market Capitalization of listed companies', not",
            id="title-without-period",
        ),
        pytest.param(
            lambda b: replace(b, title=b.title.replace("30 June", "15 June")),
            "during the six months ended 15 June 2026', not",
            id="period-not-half-year-end",
        ),
        pytest.param(
            cell("A1", number("46203")),
            "FINAL A1 holds the number 46203, not the title",
            id="title-not-text",
        ),
        pytest.param(
            cell("C1", text("as of July")),
            "FINAL C1 holds an inline string; row 1 holds the title",
            id="more-than-the-title",
        ),
        pytest.param(
            cell("A5", number("4")),
            "FINAL A5 holds Sr. No. 4, not 3; ranks run from 1 in row 3 with no gap or repeat",
            id="rank-gap",
        ),
        pytest.param(
            cell("A5", number("2.5")),
            "FINAL A5 holds Sr. No. 2.5, not 3",
            id="rank-not-whole",
        ),
        pytest.param(
            lambda b: replace(b, rows=[r for r in b.rows if r.rank != 3]),
            "FINAL row 6 lists a company, but the list runs from row 3 with no gap",
            id="row-gap",
        ),
        pytest.param(
            cell("A300", number("298")),
            "FINAL row 300 lists a company, but the list runs from row 3 with no gap and ended "
            "before row 300",
            id="row-after-the-end",
        ),
        pytest.param(
            row(3, lambda r: replace(r, isin="INE397D01025")),
            "FINAL C5 holds 'INE397D01025', not an ISIN with a valid check digit",
            id="check-digit",
        ),
        pytest.param(
            row(3, lambda r: replace(r, isin="ine397d01024")),
            "not an ISIN with a valid check digit",
            id="isin-shape",
        ),
        pytest.param(
            row(3, lambda r: replace(r, isin="INE040A01034")),
            "FINAL C5 repeats INE040A01034, listed in row 4",
            id="repeated-isin",
        ),
        pytest.param(
            cell("C5", number("12")),
            "FINAL C5 holds the number 12, not an ISIN",
            id="isin-not-text",
        ),
        pytest.param(
            row(3, lambda r: replace(r, name="  ")),
            "FINAL B5 holds a blank company name",
            id="blank-name",
        ),
        pytest.param(
            cell("B5", Raw('s="2"', "")),
            "FINAL B5 is empty, not a company name",
            id="no-name",
        ),
        pytest.param(
            row(3, lambda r: replace(r, category="Micro Cap")),
            "FINAL K5 holds 'Micro Cap', not 'Large Cap' or 'Mid Cap' or 'Small Cap'",
            id="unknown-category",
        ),
        pytest.param(
            row(101, lambda r: replace(r, category="Large Cap")),
            "FINAL K103 says 'Large Cap', but SEBI puts rank 101 in 'Mid Cap'",
            id="rank-101-as-large",
        ),
        pytest.param(
            row(100, lambda r: replace(r, category="Mid Cap")),
            "SEBI puts rank 100 in 'Large Cap'",
            id="rank-100-as-mid",
        ),
        pytest.param(
            row(251, lambda r: replace(r, category="Mid Cap")),
            "SEBI puts rank 251 in 'Small Cap'",
            id="rank-251-as-mid",
        ),
        pytest.param(
            row(250, lambda r: replace(r, category="Small Cap")),
            "SEBI puts rank 250 in 'Mid Cap'",
            id="rank-250-as-small",
        ),
        pytest.param(
            row(3, lambda r: replace(r, average="0")),
            "FINAL J5 holds the average 0, which is not above zero",
            id="average-zero",
        ),
        pytest.param(
            cell("J5", number("-1.5")),
            "FINAL J5 holds the average -1.5, which is not above zero",
            id="average-negative",
        ),
        pytest.param(
            cell("J5", number("0." + "1" * 25)),
            "has more than 14 digits before the point or 24 after it; averages are kept "
            "exactly, never rounded",
            id="25-decimal-places",
        ),
        pytest.param(
            cell("J5", number("123456789012345.5")),
            "more than 14 digits before the point",
            id="15-digits-before-the-point",
        ),
        pytest.param(
            cell("J5", number("NaN")),
            "FINAL J5 holds the number NaN, not an average market cap",
            id="average-not-a-decimal",
        ),
        pytest.param(
            cell("J5", Raw('s="1" t="s"', "<v>0</v>")),
            "FINAL J5 holds the text",
            id="average-text",
        ),
        pytest.param(
            cell("J5", Raw('s="2"', "")),
            "FINAL J5 is empty, not an average market cap",
            id="no-average",
        ),
        pytest.param(
            cell("E5", number("-2")),
            "FINAL E5 holds the number -2, not a market cap, '-' or a blank",
            id="negative-exchange-value",
        ),
        pytest.param(
            cell("G5", text("n/a")),
            "FINAL G5 holds an inline string, not a market cap, '-' or a blank",
            id="exchange-value-text",
        ),
        pytest.param(
            cell("D5", number("500325")),
            "FINAL D5 holds the number 500325, not a symbol or '-'",
            id="symbol-not-text",
        ),
        pytest.param(
            cell("L5", number("1")),
            "FINAL L5 is outside columns A to K",
            id="cell-past-k",
        ),
        pytest.param(
            lambda b: b.first(250),
            "FINAL ranks 250 companies; AMFI's full list ranks at least 251",
            id="too-short",
        ),
    ],
)
def test_a_file_outside_the_known_layout_is_refused(
    change: Callable[[Book], Book], reason: str
) -> None:
    with pytest.raises(CapFileError) as raised:
        read_cap_file(workbook(change(SHORT)))

    assert reason in str(raised.value)
    assert CANARY not in str(raised.value)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        pytest.param(b"PK\x03\x04 not really", "the workbook is not a ZIP file", id="not-a-zip"),
        pytest.param(b"Sr. No.,Company name\n", "the workbook is not a ZIP file", id="csv"),
        pytest.param(
            pack({k: v for k, v in parts(SHORT).items() if k != "xl/sharedStrings.xml"}),
            "the workbook has no part xl/sharedStrings.xml",
            id="missing-part",
        ),
    ],
)
def test_a_package_that_is_not_a_workbook_is_refused(content: bytes, reason: str) -> None:
    with pytest.raises(CapFileError, match=reason):
        read_cap_file(content)


def test_a_zero_exchange_value_and_dashes_are_accepted_and_dropped() -> None:
    changed = SHORT.with_row(replace(SHORT.row(3), bse="0", nse="-", msei=None, nse_symbol="-"))

    entry = read_cap_file(workbook(changed)).entries[2]

    assert entry.average_crore == Decimal("1116490.6064029848")


def test_an_average_that_fills_every_stored_digit_is_kept_exactly() -> None:
    widest = "12345678901234.123456789012345678901234"

    entry = read_cap_file(workbook(SHORT.with_cell("J5", number(widest)))).entries[2]

    assert entry.average_crore.as_tuple() == Decimal(widest).as_tuple()
    assert len(entry.average_crore.as_tuple().digits) == 38
