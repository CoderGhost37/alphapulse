"""Builds small Pink Sheet workbooks with the standard library, laid out as the World Bank's
monthly file is (checked against the file of 3 Nov 2026), so a test can change one thing.
"""

import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from io import BytesIO
from xml.sax.saxutils import escape, quoteattr

import httpx2

from alphapulse.macro.catalogue import PINK_SHEET_COMMODITIES, Commodity
from alphapulse.macro.pink_sheet import PAGE_URL
from alphapulse.raw_store import XLSX_MEDIA_TYPE

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DECLARATION = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


@dataclass(frozen=True)
class Text:
    """A shared-string cell."""

    value: str


@dataclass(frozen=True)
class Raw:
    """A cell written as given: its attributes besides `r`, and what it holds."""

    attributes: str
    body: str


# A number's text as Excel writes it, a shared string, or anything else.
Cell = str | Text | Raw


@dataclass(frozen=True)
class Column:
    header: str
    unit: str
    # By period, such as "2000M01". A period that is not here has no cell.
    cells: Mapping[str, Cell]


def months(first: str, count: int) -> list[str]:
    year, month = int(first[:4]), int(first[5:])
    names = []
    for _ in range(count):
        names.append(f"{year}M{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return names


PERIODS = months("1999M11", 6)


def column(commodity: Commodity, base: int) -> Column:
    """A column with a distinct price each month, in the commodity's header and unit."""
    return Column(
        commodity.header,
        commodity.unit_label,
        {period: str(base + index) for index, period in enumerate(PERIODS)},
    )


def definitions() -> list[tuple[str, str]]:
    return [
        (
            f"{item.definition_starts} test definition of {item.slug}",
            f"Test provider for {item.slug}.",
        )
        for item in PINK_SHEET_COMMODITIES
    ]


@dataclass(frozen=True)
class Book:
    columns: Sequence[Column] = field(
        default_factory=lambda: [
            column(item, 100 * (index + 1)) for index, item in enumerate(PINK_SHEET_COMMODITIES)
        ]
    )
    periods: Sequence[str] = field(default_factory=lambda: list(PERIODS))
    # Column A's period cells, row by row, when a test needs a cell that is not a month.
    period_cells: Sequence[Cell] | None = None
    first_data_row: int = 7
    # Rows after the months, by row number, then column letter.
    extra_rows: Mapping[int, Mapping[str, Cell]] = field(default_factory=dict)
    title: str = "monthly prices in nominal US dollars, 1960 to present"
    updated: Cell = Text("Updated on November 03, 2026")
    # The Description sheet's definitions and their providers, one row each from row 4.
    descriptions: Sequence[tuple[str, str]] = field(default_factory=definitions)
    sources_header: str = "Sources"
    # Each sheet's name and the target its relationship gives, in workbook order.
    sheets: Sequence[tuple[str, str]] = (
        ("Mismatch Details", "worksheets/sheet1.xml"),
        ("Monthly Prices", "worksheets/sheet2.xml"),
        ("Description", "worksheets/sheet4.xml"),
    )

    def with_cell(self, header: str, period: str, cell: Cell) -> "Book":
        return replace(
            self,
            columns=[
                replace(item, cells={**item.cells, period: cell}) if item.header == header else item
                for item in self.columns
            ],
        )


def letters(number: int) -> str:
    name = ""
    while number:
        number, rest = divmod(number - 1, 26)
        name = chr(65 + rest) + name
    return name


class _Strings:
    def __init__(self) -> None:
        self.values: list[str] = []

    def cell(self, ref: str, value: Cell) -> str:
        if isinstance(value, Text):
            self.values.append(value.value)
            return f'<c r="{ref}" t="s"><v>{len(self.values) - 1}</v></c>'
        if isinstance(value, Raw):
            return f'<c r="{ref}" {value.attributes}>{value.body}</c>'
        return f'<c r="{ref}"><v>{value}</v></c>'

    def part(self) -> bytes:
        items = "".join(f"<si><t>{escape(value)}</t></si>" for value in self.values)
        count = len(self.values)
        return (
            f'{DECLARATION}<sst xmlns="{MAIN}" count="{count}" uniqueCount="{count}">{items}</sst>'
        ).encode()


def _sheet(rows: Mapping[int, Mapping[str, str]]) -> bytes:
    body = "".join(
        f'<row r="{number}">{"".join(cells.values())}</row>'
        for number, cells in sorted(rows.items())
    )
    return (
        f'{DECLARATION}<worksheet xmlns="{MAIN}"><sheetData>{body}</sheetData></worksheet>'.encode()
    )


def _prices(book: Book, strings: _Strings) -> bytes:
    rows: dict[int, dict[str, str]] = {
        1: {"A": strings.cell("A1", Text("World Bank Commodity Price Data (The Pink Sheet)"))},
        2: {"A": strings.cell("A2", Text(book.title))},
        3: {
            "A": strings.cell(
                "A3", Text("(monthly series are available only in nominal US dollars)")
            )
        },
        4: {"A": strings.cell("A4", book.updated)},
        5: {},
        6: {},
    }
    for index, item in enumerate(book.columns, start=2):
        name = letters(index)
        rows[5][name] = strings.cell(f"{name}5", Text(item.header))
        rows[6][name] = strings.cell(f"{name}6", Text(item.unit))
    period_cells = book.period_cells or [Text(period) for period in book.periods]
    for offset, (period, label) in enumerate(zip(book.periods, period_cells, strict=True)):
        number = book.first_data_row + offset
        row = {"A": strings.cell(f"A{number}", label)}
        for index, item in enumerate(book.columns, start=2):
            if period in item.cells:
                name = letters(index)
                row[name] = strings.cell(f"{name}{number}", item.cells[period])
        rows[number] = row
    for number, cells in book.extra_rows.items():
        rows[number] = {
            name: strings.cell(f"{name}{number}", value) for name, value in cells.items()
        }
    return _sheet(rows)


def _description(book: Book, strings: _Strings) -> bytes:
    rows: dict[int, dict[str, str]] = {
        1: {"A": strings.cell("A1", Text("World Bank Commodity Price Data (The Pink Sheet)"))},
        2: {
            "A": strings.cell("A2", Text("Series Description")),
            "T": strings.cell("T2", Text(book.sources_header)),
        },
        3: {"A": strings.cell("A3", Text("Energy"))},
    }
    for number, (definition, sources) in enumerate(book.descriptions, start=4):
        rows[number] = {
            "A": strings.cell(f"A{number}", Text("   *")),
            "B": strings.cell(f"B{number}", Text(definition)),
            "T": strings.cell(f"T{number}", Text(sources)),
            # The real sheet holds numbers far to the right of its text.
            "CI": strings.cell(f"CI{number}", "1"),
        }
    return _sheet(rows)


def parts(book: Book | None = None) -> dict[str, bytes]:
    """Every part of the package by name, for a test to change before `pack`."""
    book = book or Book()
    strings = _Strings()
    sheet_parts = {
        "Mismatch Details": _sheet({1: {"A": strings.cell("A1", Text("Mismatch Details"))}}),
        "Monthly Prices": _prices(book, strings),
        "Description": _description(book, strings),
    }
    sheets = "".join(
        f'<sheet name={quoteattr(name)} sheetId="{index}" r:id="rId{index}"/>'
        for index, (name, _) in enumerate(book.sheets, start=1)
    )
    links = "".join(
        f'<Relationship Id="rId{index}" Type="{OFFICE}/worksheet" Target={quoteattr(target)}/>'
        for index, (_, target) in enumerate(book.sheets, start=1)
    )
    workbook_links = (
        f'{DECLARATION}<Relationships xmlns="{RELATIONSHIPS}">{links}'
        f'<Relationship Id="rId8" Type="{OFFICE}/sharedStrings" Target="sharedStrings.xml"/>'
        f'<Relationship Id="rId9" Type="{OFFICE}/customXml" Target="../customXml/item1.xml"/>'
        "</Relationships>"
    )
    package = {
        "[Content_Types].xml": f'{DECLARATION}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'.encode(),
        "_rels/.rels": (
            f'{DECLARATION}<Relationships xmlns="{RELATIONSHIPS}">'
            f'<Relationship Id="rId1" Type="{OFFICE}/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ).encode(),
        "xl/workbook.xml": (
            f'{DECLARATION}<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}">'
            f"<sheets>{sheets}</sheets></workbook>"
        ).encode(),
        "xl/_rels/workbook.xml.rels": workbook_links.encode(),
        # The real file's only UTF-16 part, which the reader never needs.
        "customXml/item1.xml": '<?xml version="1.0" encoding="UTF-16"?><b:Sources/>'.encode(
            "utf-16"
        ),
    }
    for name, target in book.sheets:
        path = target[1:] if target.startswith("/") else f"xl/{target}"
        package[path] = sheet_parts[name]
    package["xl/sharedStrings.xml"] = strings.part()
    return package


def pack(
    members: Mapping[str, bytes] | Sequence[tuple[str, bytes]],
    compression: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    items = members.items() if isinstance(members, Mapping) else members
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, data in items:
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=compression)
    return buffer.getvalue()


def workbook(book: Book | None = None) -> bytes:
    return pack(parts(book))


# The links the commodity markets page had on 18 Nov 2026, beside the monthly workbook.
FOLDER = "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related"
WORKBOOK_URL = f"{FOLDER}/CMO-Historical-Data-Monthly.xlsx"
OTHER_LINKS = (
    f"{FOLDER}/CMO-Historical-Data-Annual.xlsx",
    f"{FOLDER}/CMO-Pink-Sheet-November-2026.pdf",
    "https://thedocs.worldbank.org/en/doc/2ac43f46629cf90c2ea5b8929a343593-0050012026/related/"
    "CMO-October-2026-Forecasts.pdf",
    "/en/research/commodity-markets#1",
)


def page(*links: str) -> bytes:
    anchors = "".join(f"<li><a href={quoteattr(link)}>A link</a></li>" for link in links)
    return f"<!DOCTYPE html><html><body><ul>{anchors}</ul></body></html>".encode()


class Site:
    """The commodity markets page and the workbook it links to. Tests swap either response."""

    def __init__(self) -> None:
        self.page = httpx2.Response(
            200,
            content=page(WORKBOOK_URL, *OTHER_LINKS),
            headers={"Content-Type": "text/html;charset=utf-8"},
        )
        self.workbooks = {WORKBOOK_URL: workbook()}
        self.workbook_type = XLSX_MEDIA_TYPE
        self.requests: list[httpx2.Request] = []

    def publish(self, content: bytes) -> None:
        self.workbooks[WORKBOOK_URL] = content

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if str(request.url) == PAGE_URL:
            return self.page
        content = self.workbooks.get(str(request.url))
        if content is None:
            return httpx2.Response(404)
        return httpx2.Response(200, content=content, headers={"Content-Type": self.workbook_type})
