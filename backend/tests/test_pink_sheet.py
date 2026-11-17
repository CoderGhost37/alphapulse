"""Reading the World Bank Pink Sheet workbook: prices, the publication date, definitions and
credit, and every way a workbook outside the known layout is refused.
"""

import gzip
import warnings
import zipfile
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal

import httpx2
import pytest
from pink_workbook import (
    FOLDER,
    OTHER_LINKS,
    PERIODS,
    WORKBOOK_URL,
    Book,
    Column,
    Raw,
    Site,
    Text,
    months,
    pack,
    page,
    parts,
    workbook,
)

from alphapulse.macro.catalogue import PINK_SHEET_COMMODITIES, Commodity
from alphapulse.macro.http import Download, MacroResponseError, macro_client
from alphapulse.macro.parse import MacroParseError, Point
from alphapulse.macro.pink_sheet import PAGE_URL, download, read
from alphapulse.raw_store import XLSX_MEDIA_TYPE

DUBAI, COAL, LNG, ALUMINIUM, COPPER, GOLD, SILVER, UREA, DAP = PINK_SHEET_COMMODITIES


def prices(book: Book, commodity: Commodity) -> list[Point]:
    sheet = read(workbook(book), PINK_SHEET_COMMODITIES)
    (found,) = [item for item in sheet.commodities if item.spec.code == f"pink:{commodity.slug}"]
    return found.points


def test_reads_each_commodity_from_2000_with_the_workbook_date_definition_and_credit() -> None:
    sheet = read(workbook(), PINK_SHEET_COMMODITIES)

    assert sheet.published_on == date(2026, 11, 3)
    assert [item.spec.code for item in sheet.commodities] == [
        "pink:crude_oil_dubai",
        "pink:coal_australia",
        "pink:lng_japan",
        "pink:aluminum",
        "pink:copper",
        "pink:gold",
        "pink:silver",
        "pink:urea",
        "pink:dap",
    ]
    dubai, coal, lng, *_, dap = sheet.commodities
    assert (dubai.spec.name, dubai.spec.unit, dubai.spec.frequency, dubai.spec.geography) == (
        "Crude oil, Dubai",
        "US$ a barrel, monthly average",
        "monthly",
        "WLD",
    )
    assert coal.spec.unit == "US$ a metric ton, monthly average"
    assert lng.spec.unit == "US$ a million Btu, monthly average"
    # The builder prices Dubai at 100 in Nov 1999, one more each month; DAP at 900.
    assert dubai.points == [
        Point(date(2000, 1, 1), Decimal(102)),
        Point(date(2000, 2, 1), Decimal(103)),
        Point(date(2000, 3, 1), Decimal(104)),
        Point(date(2000, 4, 1), Decimal(105)),
    ]
    assert [point.value for point in dap.points] == [
        Decimal(902),
        Decimal(903),
        Decimal(904),
        Decimal(905),
    ]
    assert dubai.note.definition == "Crude oil, Dubai test definition of crude_oil_dubai"
    assert dubai.note.attribution.splitlines() == [
        "The World Bank: Commodity Prices - History and Projections: Test provider for "
        "crude_oil_dubai.",
        "The World Bank data catalogue lists this dataset under Creative Commons Attribution 4.0 "
        "(CC BY 4.0): https://datacatalog.worldbank.org/search/dataset/0038238/"
        "commodity-prices-history-and-projections",
        "AlphaPulse keeps selected series from January 2000 and rounds each value to 15 "
        "significant digits.",
    ]


@pytest.mark.parametrize(
    ("cell", "value"),
    [
        ("135.19999999999999", "135.2"),
        ("65.400000000000006", "65.4"),
        ("7.0000000000000007E-2", "0.07"),
        ("14326", "14326"),
        ("2.5499999999999998", "2.55"),
        # Sixteen significant digits ending in 5 round to the even fifteenth.
        ("0.1000000000000005", "0.100000000000000"),
        ("0.1000000000000015", "0.100000000000002"),
        ("-3.5", "-3.5"),
    ],
)
def test_a_price_keeps_fifteen_significant_digits_of_its_text(cell: str, value: str) -> None:
    book = Book().with_cell(SILVER.header, "2000M02", cell)

    point = prices(book, SILVER)[1]

    assert point.period_start == date(2000, 2, 1)
    assert type(point.value) is Decimal
    assert point.value == Decimal(value)


def test_a_missing_month_has_no_point_never_zero() -> None:
    book = (
        Book()
        .with_cell(DUBAI.header, "2000M02", Text("…"))
        .with_cell(DUBAI.header, "2000M03", Text("..."))
        .with_cell(DUBAI.header, "2000M04", Text(".."))
    )
    gold = next(item for item in book.columns if item.header == GOLD.header)
    absent = {period: cell for period, cell in gold.cells.items() if period != "2000M02"}
    book = replace(
        book, columns=[replace(c, cells=absent) if c is gold else c for c in book.columns]
    )

    assert [point.period_start for point in prices(book, DUBAI)] == [date(2000, 1, 1)]
    assert [point.period_start for point in prices(book, GOLD)] == [
        date(2000, 1, 1),
        date(2000, 3, 1),
        date(2000, 4, 1),
    ]


def test_headers_may_carry_spaces_and_the_editorial_double_star() -> None:
    edited = {UREA.header: "Urea ", COAL.header: "Coal, Australian **", GOLD.header: " Gold"}
    book = Book(columns=[replace(c, header=edited.get(c.header, c.header)) for c in Book().columns])

    sheet = read(workbook(book), PINK_SHEET_COMMODITIES)

    assert all(len(item.points) == 4 for item in sheet.commodities)


def test_errors_outside_the_chosen_columns_and_months_are_never_read() -> None:
    rice = Column("Rice, Thai 25% ", "($/mt)", {"2000M01": Raw('t="e"', "<v>#VALUE!</v>")})
    book = Book(columns=[*Book().columns, rice]).with_cell(
        DUBAI.header, "1999M12", Raw('t="e"', "<v>#N/A</v>")
    )

    assert len(prices(book, DUBAI)) == 4


def test_sheets_are_found_by_name_through_the_workbook_links() -> None:
    moved = Book(
        sheets=(
            ("Description", "worksheets/sheet1.xml"),
            ("Monthly Prices", "/xl/worksheets/prices.xml"),
            ("Mismatch Details", "worksheets/sheet9.xml"),
        )
    )

    assert read(workbook(moved), PINK_SHEET_COMMODITIES) == read(workbook(), PINK_SHEET_COMMODITIES)


def renamed(header: str, to: str) -> Callable[[Book], Book]:
    return lambda book: replace(
        book, columns=[replace(c, header=to) if c.header == header else c for c in book.columns]
    )


def with_cell(header: str, period: str, cell: str | Text | Raw) -> Callable[[Book], Book]:
    return lambda book: book.with_cell(header, period, cell)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        pytest.param(
            renamed(DUBAI.header, "Crude oil, Dubai Fateh"),
            "row 5 has 0 columns named 'Crude oil, Dubai'",
            id="renamed-header",
        ),
        pytest.param(
            lambda book: replace(
                book, columns=[*book.columns, Column("Gold **", "($/troy oz)", {})]
            ),
            "row 5 has 2 columns named 'Gold'",
            id="two-columns",
        ),
        pytest.param(
            lambda book: replace(
                book,
                columns=[
                    replace(c, unit="($/kg)") if c.header == "Silver" else c for c in book.columns
                ],
            ),
            "H6 gives 'Silver' the text '($/kg)', not the unit '($/troy oz)'",
            id="other-unit",
        ),
        pytest.param(
            lambda book: replace(
                book,
                columns=[
                    replace(c, unit="($/mt) ") if c.header == "Copper" else c for c in book.columns
                ],
            ),
            "F6 gives 'Copper' the text '($/mt) ', not the unit '($/mt)'",
            id="unit-not-exact",
        ),
        pytest.param(
            with_cell(DUBAI.header, "2000M02", Raw('t="e"', "<v>#VALUE!</v>")),
            "Monthly Prices B10 holds the error '#VALUE!', not a price",
            id="error",
        ),
        pytest.param(
            with_cell(DUBAI.header, "2000M02", Raw("", "<f>B9+1</f><v>103</v>")),
            "B10 holds a formula, not a price",
            id="formula",
        ),
        pytest.param(
            with_cell(DUBAI.header, "2000M02", Raw('t="inlineStr"', "<is><t>103</t></is>")),
            "B10 holds an inline string, not a price",
            id="inline-string",
        ),
        pytest.param(
            with_cell(DUBAI.header, "2000M02", Text("n/a")),
            "B10 holds the text 'n/a', not a price",
            id="other-text",
        ),
        pytest.param(
            with_cell(DUBAI.header, "2000M02", "NaN"),
            "B10 holds the number NaN, not a price",
            id="not-a-number",
        ),
        pytest.param(
            with_cell(DUBAI.header, "2000M02", "1E+999999999"),
            "B10 holds the number 1E+999999999, not a price",
            id="huge-exponent",
        ),
        pytest.param(
            with_cell(DUBAI.header, "2000M02", Raw('t="s"', "<v>9999</v>")),
            "B10 points at shared string '9999', which is missing",
            id="no-such-string",
        ),
        pytest.param(
            lambda book: replace(
                book,
                columns=[
                    replace(c, cells={p: Text("…") for p in PERIODS}) if c.header == "DAP" else c
                    for c in book.columns
                ],
            ),
            "has no price for 'DAP' from Jan 2000",
            id="no-price",
        ),
        pytest.param(
            lambda book: replace(book, periods=[*PERIODS[:3], *months("2000M03", 3)]),
            "A10 is 2000M03, not the month after Jan 2000",
            id="month-skipped",
        ),
        pytest.param(
            lambda book: replace(book, periods=[*PERIODS[:3], *months("2000M01", 3)]),
            "A10 is 2000M01, not the month after Jan 2000",
            id="month-repeated",
        ),
        pytest.param(
            lambda book: replace(book, period_cells=[Text(p.replace("M", "-")) for p in PERIODS]),
            "A7 holds the text '1999-11', not a month",
            id="not-a-month",
        ),
        pytest.param(
            lambda book: replace(book, first_data_row=8),
            "A8 holds a month, but the months run from row 7",
            id="late-start",
        ),
        pytest.param(
            lambda book: replace(book, extra_rows={14: {"A": Text("2000M05")}}),
            "A14 holds a month, but the months run from row 7 with no gap and ended before row 14",
            id="month-after-gap",
        ),
        pytest.param(
            lambda book: replace(book, extra_rows={13: {"C": "5"}}),
            "row 13 has prices but no month",
            id="price-after-months",
        ),
        pytest.param(
            lambda book: replace(book, updated=Text("Updated on 3 November 2026")),
            "A4 says 'Updated on 3 November 2026', not Updated on <Month> <day>, <year>",
            id="date-format",
        ),
        pytest.param(
            lambda book: replace(book, updated=Text("Updated on February 30, 2026")),
            "A4 says 'Updated on February 30, 2026'",
            id="no-such-date",
        ),
        pytest.param(
            lambda book: replace(book, updated="46329"),
            "Monthly Prices A4 holds the number 46329, not text",
            id="date-as-number",
        ),
        pytest.param(
            lambda book: replace(book, title="monthly prices in real 2010 US dollars"),
            "A2 says 'monthly prices in real 2010 US dollars', not monthly prices in nominal US "
            "dollars",
            id="not-nominal",
        ),
        pytest.param(
            lambda book: replace(
                book, descriptions=[d for d in book.descriptions if "gold" not in d[0]]
            ),
            "Description has 0 definitions starting 'Gold,'",
            id="no-definition",
        ),
        pytest.param(
            lambda book: replace(
                book, descriptions=[*book.descriptions, ("Gold, futures", "Another provider.")]
            ),
            "Description has 2 definitions starting 'Gold,'",
            id="two-definitions",
        ),
        pytest.param(
            lambda book: replace(book, sources_header="Source"),
            "Description row 2 has 0 Sources columns",
            id="no-sources-column",
        ),
        pytest.param(
            lambda book: replace(book, sheets=book.sheets[:2]),
            "the workbook has no sheet named 'Description'",
            id="no-description",
        ),
        pytest.param(
            lambda book: replace(
                book,
                sheets=(
                    ("Monthly Prices", "../../prices.xml"),
                    ("Description", "worksheets/d.xml"),
                ),
            ),
            "links to '../../prices.xml', outside the workbook",
            id="outside-the-package",
        ),
    ],
)
def test_a_workbook_outside_the_known_layout_is_refused(
    change: Callable[[Book], Book], reason: str
) -> None:
    with pytest.raises(MacroParseError) as raised:
        read(workbook(change(Book())), PINK_SHEET_COMMODITIES)

    assert reason in str(raised.value)


def edited(name: str, old: bytes, new: bytes) -> dict[str, bytes]:
    members = parts()
    assert old in members[name]
    return {**members, name: members[name].replace(old, new, 1)}


def duplicated() -> bytes:
    members = list(parts().items())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        return pack([*members, ("xl/sharedStrings.xml", parts()["xl/sharedStrings.xml"])])


def padded_sheet() -> bytes:
    sheet = parts()["xl/worksheets/sheet2.xml"]
    return pack(
        {
            **parts(),
            "xl/worksheets/sheet2.xml": sheet.replace(
                b"<sheetData>", b"<sheetData>" + b" " * 4 * 2**20
            ),
        }
    )


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        pytest.param(b"PK\x03\x04 not really", "the workbook is not a ZIP file", id="not-a-zip"),
        pytest.param(duplicated, "the workbook has two parts with one name", id="duplicate-part"),
        pytest.param(
            lambda: pack(
                edited("xl/sharedStrings.xml", b"<sst", b'<!DOCTYPE sst [<!ENTITY a "a">]><sst')
            ),
            "xl/sharedStrings.xml has a DOCTYPE, entity, comment or CDATA",
            id="doctype",
        ),
        pytest.param(
            lambda: pack(
                {
                    **parts(),
                    "xl/sharedStrings.xml": parts()["xl/sharedStrings.xml"]
                    .decode()
                    .replace("UTF-8", "UTF-16")
                    .encode("utf-16"),
                }
            ),
            "xl/sharedStrings.xml is not UTF-8 XML",
            id="utf-16",
        ),
        pytest.param(
            lambda: pack(
                edited("xl/sharedStrings.xml", b'encoding="UTF-8"', b'encoding="ISO-8859-1"')
            ),
            "xl/sharedStrings.xml is not UTF-8 XML",
            id="latin-1",
        ),
        pytest.param(
            lambda: pack(parts(), zipfile.ZIP_STORED).replace(
                b"Series Description", b"Series Descriptiom"
            ),
            "xl/sharedStrings.xml cannot be unzipped: Bad CRC-32",
            id="bad-crc",
        ),
        pytest.param(
            padded_sheet,
            "xl/worksheets/sheet2.xml unzips to",
            id="compression-ratio",
        ),
        pytest.param(
            lambda: pack(edited("xl/worksheets/sheet2.xml", b"</sheetData>", b"")),
            "xl/worksheets/sheet2.xml is not well-formed XML",
            id="malformed",
        ),
        pytest.param(
            lambda: pack(
                edited(
                    "xl/_rels/workbook.xml.rels",
                    b'Target="worksheets/sheet2.xml"',
                    b'Target="https://example.org/sheet2.xml" TargetMode="External"',
                )
            ),
            "links to 'https://example.org/sheet2.xml', outside the workbook",
            id="external-sheet",
        ),
        pytest.param(
            lambda: pack(
                edited("xl/worksheets/sheet2.xml", b'<c r="B7">', b'<c r="B7"/><c r="B7">')
            ),
            "Monthly Prices has two cells named B7",
            id="two-cells-one-name",
        ),
        pytest.param(
            lambda: pack(edited("xl/worksheets/sheet2.xml", b'<c r="B7">', b'<c r="B8">')),
            "Monthly Prices row 7 has a cell named 'B8'",
            id="cell-in-another-row",
        ),
        pytest.param(
            lambda: pack({k: v for k, v in parts().items() if k != "xl/worksheets/sheet4.xml"}),
            "the workbook has no part xl/worksheets/sheet4.xml",
            id="missing-part",
        ),
    ],
)
def test_a_package_outside_the_known_dialect_is_refused(
    content: bytes | Callable[[], bytes], reason: str
) -> None:
    data = content() if callable(content) else content

    with pytest.raises(MacroParseError) as raised:
        read(data, PINK_SHEET_COMMODITIES)

    assert reason in str(raised.value)


def fetch(site: Site) -> Download:
    with macro_client(httpx2.MockTransport(site)) as client:
        return download(client)


def test_download_takes_the_one_monthly_workbook_the_page_links_to() -> None:
    site = Site()
    site.page = httpx2.Response(
        200,
        # The same link twice, once scheme-relative with a fragment, beside the other files.
        content=page(*OTHER_LINKS, WORKBOOK_URL, f"{WORKBOOK_URL.removeprefix('https:')}#xls"),
        headers={"Content-Type": "text/html;charset=utf-8"},
    )

    fetched = fetch(site)

    assert fetched == Download(WORKBOOK_URL, site.workbooks[WORKBOOK_URL], XLSX_MEDIA_TYPE)
    assert [str(request.url) for request in site.requests] == [PAGE_URL, WORKBOOK_URL]


@pytest.mark.parametrize(
    ("links", "reason"),
    [
        pytest.param(OTHER_LINKS, "links to 0 monthly workbooks, not one", id="none"),
        pytest.param(
            (WORKBOOK_URL, WORKBOOK_URL.replace("74e8be41", "00000000")),
            "links to 2 monthly workbooks, not one",
            id="two",
        ),
        pytest.param(
            (WORKBOOK_URL.replace("https:", "http:"),),
            "links to 0 monthly workbooks",
            id="plain-http",
        ),
        pytest.param(
            (WORKBOOK_URL.replace("thedocs.worldbank.org", "thedocs.worldbank.org.example.com"),),
            "links to 0 monthly workbooks",
            id="other-host",
        ),
        pytest.param(
            ("/en/research/CMO-Historical-Data-Monthly.xlsx",),
            "links to 0 monthly workbooks",
            id="page-host",
        ),
        pytest.param(
            (f"{FOLDER}/CMO-Historical-Data-Annual.xlsx",),
            "links to 0 monthly workbooks",
            id="annual",
        ),
    ],
)
def test_a_page_without_exactly_one_monthly_workbook_link_fails(
    links: tuple[str, ...], reason: str
) -> None:
    site = Site()
    site.page = httpx2.Response(200, content=page(*links), headers={"Content-Type": "text/html"})

    with pytest.raises(MacroResponseError, match=reason):
        fetch(site)

    assert [str(request.url) for request in site.requests] == [PAGE_URL]


def gzipped(content: bytes, content_type: str) -> httpx2.Response:
    return httpx2.Response(
        200,
        content=gzip.compress(content),
        headers={"Content-Type": content_type, "Content-Encoding": "gzip"},
    )


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        pytest.param(
            lambda site: setattr(site, "page", httpx2.Response(403)),
            f"{PAGE_URL} answered HTTP 403",
            id="refused",
        ),
        pytest.param(
            lambda site: setattr(
                site, "page", httpx2.Response(302, headers={"Location": WORKBOOK_URL})
            ),
            f"{PAGE_URL} answered HTTP 302",
            id="redirect-not-followed",
        ),
        pytest.param(
            lambda site: setattr(
                site,
                "page",
                httpx2.Response(200, content=b"{}", headers={"Content-Type": "application/json"}),
            ),
            "sent application/json, not text/html",
            id="page-not-html",
        ),
        pytest.param(
            lambda site: setattr(
                site, "page", gzipped(page(WORKBOOK_URL) + b" " * 2 * 2**20, "text/html")
            ),
            f"{PAGE_URL} sent more than 2097152 bytes",
            id="page-too-big",
        ),
        pytest.param(
            lambda site: setattr(site, "workbook_type", "application/octet-stream"),
            "sent application/octet-stream, not application/vnd.openxmlformats",
            id="workbook-not-xlsx",
        ),
        pytest.param(
            lambda site: site.publish(b"<html>Just a moment...</html>"),
            "sent a workbook that is not a ZIP file",
            id="not-a-zip",
        ),
    ],
)
def test_a_refused_or_unexpected_response_fails(
    change: Callable[[Site], None], reason: str
) -> None:
    site = Site()
    change(site)

    with pytest.raises(MacroResponseError, match=reason):
        fetch(site)


def test_a_workbook_that_unzips_past_its_cap_on_the_wire_fails() -> None:
    site = Site()
    bomb = gzipped(b"PK\x03\x04" + b"\0" * 8 * 2**20, XLSX_MEDIA_TYPE)

    def answer(request: httpx2.Request) -> httpx2.Response:
        return bomb if request.url.host == "thedocs.worldbank.org" else site(request)

    with (
        macro_client(httpx2.MockTransport(answer)) as client,
        pytest.raises(MacroResponseError, match=f"{WORKBOOK_URL} sent more than 8388608 bytes"),
    ):
        download(client)
