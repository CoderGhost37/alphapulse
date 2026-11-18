"""Builds whole AMFI market-cap workbooks with the standard library, in the dialect of AMFI's
files for the six months ended 31 Dec 2025 and 30 Jun 2026, so a test can change one thing.

The rows in `fixtures/amfi/market-cap-rows.tsv` are AMFI's own, copied cell for cell at their
real ranks from those public files: both sides of ranks 100 and 250, the six REIT units, TD
Power, the two issuers with two ISINs each, values in E notation and December's tail rows whose
BSE value is 0 beside a positive average. Every other rank holds a made-up company named
"Synthetic filler", there only because a list ranks every company from 1, and no test treats
one as AMFI data. The document properties and custom XML are made up and carry CANARY, so a
test can prove they never reach the app.
"""

import csv
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DECLARATION = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
CANARY = "canary-staff-name-and-host"
COLUMNS = "ABCDEFGHIJK"

JUN_2026 = date(2026, 6, 30)
DEC_2025 = date(2025, 12, 31)
TITLES = {
    JUN_2026: "Average Market Capitalization of listed companies during the six months ended "
    "30 June 2026",
    DEC_2025: "Average Market Capitalization of listed companies during the six months ended "
    "31 December 2025",
}
SIZES = {JUN_2026: 5427, DEC_2025: 5372}
# Row 2 of both files.
HEADERS = (
    "Sr. No.",
    "Company name",
    "ISIN",
    "BSE Symbol",
    "BSE 6 month Avg Total Market Cap in (Rs. Crs.)",
    "NSE Symbol",
    "NSE 6 month Avg Total Market Cap (Rs. Crs.)",
    "MSEI Symbol",
    "MSEI 6 month Avg Total Market Cap in (Rs Crs.)",
    "Average of All Exchanges (Rs. Cr.)",
    "Categorization as per SEBI Circular dated Oct 6, 2017",
)


@dataclass(frozen=True)
class Row:
    """One company, columns A to K. A value is a number's text as the cell stores it, "-" for
    the dash text, or None for a blank cell.
    """

    rank: int
    name: str
    isin: str
    bse_symbol: str | None
    bse: str | None
    nse_symbol: str | None
    nse: str | None
    msei_symbol: str | None
    msei: str | None
    average: str
    category: str


def _real_rows() -> dict[date, tuple[Row, ...]]:
    path = Path(__file__).parent / "fixtures" / "amfi" / "market-cap-rows.tsv"
    rows: dict[date, list[Row]] = {JUN_2026: [], DEC_2025: []}
    with path.open(newline="") as file:
        for line in csv.DictReader(file, delimiter="\t", quoting=csv.QUOTE_NONE):
            texts = {key: value or None for key, value in line.items()}
            rows[date.fromisoformat(line["period_end"])].append(
                Row(
                    rank=int(line["rank"]),
                    name=line["name"],
                    isin=line["isin"],
                    bse_symbol=texts["bse_symbol"],
                    bse=texts["bse"],
                    nse_symbol=texts["nse_symbol"],
                    nse=texts["nse"],
                    msei_symbol=texts["msei_symbol"],
                    msei=texts["msei"],
                    average=line["average"],
                    category=line["category"],
                )
            )
    return {period: tuple(found) for period, found in rows.items()}


REAL_ROWS = _real_rows()


def check_digit(payload: str) -> str:
    """The ISIN check digit for the first eleven characters."""
    digits = "".join(str(int(character, 36)) for character in payload)
    total = 0
    for position, digit in enumerate(reversed(digits)):
        doubled = int(digit) * (2 - position % 2)
        total += doubled // 10 + doubled % 10
    return str(-total % 10)


def band(rank: int) -> str:
    return "Large Cap" if rank <= 100 else "Mid Cap" if rank <= 250 else "Small Cap"


def filler(rank: int, msei: str | None) -> Row:
    """A made-up company for a rank no real row fills. `msei` is how the dialect leaves a
    missing MSEI value: blank in June 2026, "-" in December 2025.
    """
    # "SY" sits where a real ISIN gives the security type, such as 01 for shares.
    isin = f"INZ{rank:04d}SYN0"
    average = f"{100000 - rank}.25"
    return Row(
        rank=rank,
        name=f"Synthetic filler for rank {rank}",
        isin=isin + check_digit(isin),
        bse_symbol=f"SYN{rank}",
        bse=average,
        nse_symbol="-",
        nse="-",
        msei_symbol="-",
        msei=msei,
        average=average,
        category=band(rank),
    )


@dataclass(frozen=True)
class Raw:
    """A cell written as given: its attributes besides `r`, and what it holds."""

    attributes: str
    body: str


@dataclass(frozen=True)
class Book:
    rows: Sequence[Row]
    title: str
    sheet: str
    headers: Sequence[str] = HEADERS
    # Ranks up to this one are shared RANK formulas, as in the 30 Jun 2026 file.
    formula_ranks_to: int = 0
    # Every average is a shared AVERAGE formula, as in the 30 Jun 2026 file.
    formula_averages: bool = False
    # Cells written as given, by reference such as "J5", in place of what the rows say.
    cells: Mapping[str, Raw] = field(default_factory=dict)
    # More sheets after the list, by name.
    extra_sheets: Sequence[str] = ()

    def with_cell(self, ref: str, cell: Raw) -> "Book":
        return replace(self, cells={**self.cells, ref: cell})

    def with_row(self, row: Row) -> "Book":
        return replace(self, rows=[row if r.rank == row.rank else r for r in self.rows])

    def row(self, rank: int) -> Row:
        return self.rows[rank - 1]

    def first(self, count: int) -> "Book":
        return replace(self, rows=self.rows[:count])


def book(period: date) -> Book:
    """AMFI's list for the period: its real rows at their ranks and filler elsewhere."""
    real = {row.rank: row for row in REAL_ROWS[period]}
    june = period == JUN_2026
    rows = tuple(
        real.get(rank) or filler(rank, None if june else "-")
        for rank in range(1, SIZES[period] + 1)
    )
    return Book(
        rows=rows,
        title=TITLES[period],
        sheet="FINAL" if june else "Sheet1",
        formula_ranks_to=250 if june else 0,
        formula_averages=june,
    )


class _Strings:
    def __init__(self) -> None:
        self.values: list[str] = []
        self.index: dict[str, int] = {}

    def cell(self, ref: str, value: str) -> str:
        if value not in self.index:
            self.index[value] = len(self.values)
            self.values.append(value)
        return f'<c r="{ref}" s="1" t="s"><v>{self.index[value]}</v></c>'

    def part(self) -> bytes:
        items = "".join(
            f'<si><t xml:space="preserve">{escape(value)}</t></si>' for value in self.values
        )
        count = len(self.values)
        return (
            f'{DECLARATION}<sst xmlns="{MAIN}" count="{count}" uniqueCount="{count}">{items}</sst>'
        ).encode()


def _symbol(strings: _Strings, ref: str, value: str | None) -> str:
    return f'<c r="{ref}" s="2"/>' if value is None else strings.cell(ref, value)


def _number(strings: _Strings, ref: str, value: str | None) -> str:
    if value is None or value == "-":
        return _symbol(strings, ref, value)
    return f'<c r="{ref}" s="2"><v>{value}</v></c>'


def _shared(ref: str, index: int, master: tuple[str, str] | None, value: str) -> str:
    """A shared formula with its saved result. The first cell of the range holds the formula
    and the range, and the rest point at it.
    """
    if master is None:
        formula = f'<f t="shared" si="{index}"/>'
    else:
        formula = f'<f t="shared" ref="{master[0]}" si="{index}">{escape(master[1])}</f>'
    return f'<c r="{ref}" s="3">{formula}<v>{value}</v></c>'


def _row(book: Book, row: Row, strings: _Strings) -> dict[str, str]:
    n = row.rank + 2
    last = len(book.rows) + 2
    if row.rank <= book.formula_ranks_to:
        master = (f"A3:A{book.formula_ranks_to + 2}", f"RANK(J3,$J$3:$J${last},0)")
        rank = _shared(f"A{n}", 0, master if row.rank == 1 else None, str(row.rank))
    else:
        rank = f'<c r="A{n}" s="2"><v>{row.rank}</v></c>'
    if book.formula_averages:
        master = (f"J3:J{last}", "AVERAGE(E3,G3,I3)")
        average = _shared(f"J{n}", 1, master if row.rank == 1 else None, row.average)
    else:
        average = f'<c r="J{n}" s="2"><v>{row.average}</v></c>'
    return {
        "A": rank,
        "B": strings.cell(f"B{n}", row.name),
        "C": strings.cell(f"C{n}", row.isin),
        "D": _symbol(strings, f"D{n}", row.bse_symbol),
        "E": _number(strings, f"E{n}", row.bse),
        "F": _symbol(strings, f"F{n}", row.nse_symbol),
        "G": _number(strings, f"G{n}", row.nse),
        "H": _symbol(strings, f"H{n}", row.msei_symbol),
        "I": _number(strings, f"I{n}", row.msei),
        "J": average,
        "K": strings.cell(f"K{n}", row.category),
    }


def _column_order(column: str) -> tuple[int, str]:
    return len(column), column


def _sheet(book: Book, strings: _Strings) -> bytes:
    rows: dict[int, dict[str, str]] = {
        1: {"A": strings.cell("A1", book.title)}
        | {column: f'<c r="{column}1" s="4"/>' for column in COLUMNS[1:]},
        2: {
            column: strings.cell(f"{column}2", header)
            for column, header in zip(COLUMNS, book.headers, strict=True)
        },
    }
    for row in book.rows:
        rows[row.rank + 2] = _row(book, row, strings)
    for ref, raw in book.cells.items():
        column = ref.rstrip("0123456789")
        cells = rows.setdefault(int(ref[len(column) :]), {})
        cells[column] = f'<c r="{ref}" {raw.attributes}>{raw.body}</c>'
    body = "".join(
        f'<row r="{number}">{"".join(cells[c] for c in sorted(cells, key=_column_order))}</row>'
        for number, cells in sorted(rows.items())
    )
    return (
        f'{DECLARATION}<worksheet xmlns="{MAIN}"><dimension ref="A1:K{len(book.rows) + 2}"/>'
        f'<sheetData>{body}</sheetData><mergeCells count="1"><mergeCell ref="A1:K1"/>'
        "</mergeCells></worksheet>"
    ).encode()


def parts(book: Book) -> dict[str, bytes]:
    """Every part of the package by name, for a test to change before `pack`."""
    strings = _Strings()
    names = [book.sheet, *book.extra_sheets]
    sheets = "".join(
        f'<sheet name={quoteattr(name)} sheetId="{index}" r:id="rId{index}"/>'
        for index, name in enumerate(names, start=1)
    )
    sheet_links = "".join(
        f'<Relationship Id="rId{index}" Type="{OFFICE}/worksheet" '
        f'Target="worksheets/sheet{index}.xml"/>'
        for index in range(1, len(names) + 1)
    )
    package = {
        "[Content_Types].xml": (
            f'{DECLARATION}<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types"/>'
        ).encode(),
        "_rels/.rels": (
            f'{DECLARATION}<Relationships xmlns="{PACKAGE}">'
            f'<Relationship Id="rId3" Type="{OFFICE}/extended-properties" '
            'Target="docProps/app.xml"/>'
            f'<Relationship Id="rId2" Type="{PACKAGE}/metadata/core-properties" '
            'Target="docProps/core.xml"/>'
            f'<Relationship Id="rId1" Type="{OFFICE}/officeDocument" Target="xl/workbook.xml"/>'
            f'<Relationship Id="rId4" Type="{OFFICE}/custom-properties" '
            'Target="docProps/custom.xml"/>'
            "</Relationships>"
        ).encode(),
        # The real files name a staff member's folder here.
        "xl/workbook.xml": (
            f'{DECLARATION}<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}">'
            '<x15ac:absPath xmlns:x15ac="http://schemas.microsoft.com/office/spreadsheetml/'
            f'2010/11/ac" url="https://{CANARY}.example/"/>'
            f'<sheets>{sheets}</sheets><calcPr calcId="191029"/></workbook>'
        ).encode(),
        "xl/_rels/workbook.xml.rels": (
            f'{DECLARATION}<Relationships xmlns="{PACKAGE}">{sheet_links}'
            f'<Relationship Id="rId90" Type="{OFFICE}/sharedStrings" Target="sharedStrings.xml"/>'
            f'<Relationship Id="rId91" Type="{OFFICE}/customXml" Target="../customXml/item1.xml"/>'
            "</Relationships>"
        ).encode(),
        "docProps/core.xml": (
            f'{DECLARATION}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/'
            'package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:creator>{CANARY}</dc:creator></cp:coreProperties>"
        ).encode(),
        "docProps/app.xml": (
            f"{DECLARATION}<Properties><Company>{CANARY}</Company></Properties>"
        ).encode(),
        "docProps/custom.xml": (
            f'{DECLARATION}<Properties><property name="Classification">'
            f"<lpwstr>{CANARY}</lpwstr></property></Properties>"
        ).encode(),
        # UTF-16, as in the 30 Jun 2026 file, which the reader would refuse if it opened it.
        "customXml/item1.xml": (
            f'<?xml version="1.0" encoding="UTF-16"?><label host="{CANARY}"/>'.encode("utf-16")
        ),
        "xl/worksheets/sheet1.xml": _sheet(book, strings),
    }
    for index, name in enumerate(book.extra_sheets, start=2):
        package[f"xl/worksheets/sheet{index}.xml"] = (
            f'{DECLARATION}<worksheet xmlns="{MAIN}"><sheetData><row r="1">'
            f"{strings.cell('A1', name)}</row></sheetData></worksheet>"
        ).encode()
    package["xl/sharedStrings.xml"] = strings.part()
    return package


def pack(members: Mapping[str, bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def workbook(book: Book) -> bytes:
    return pack(parts(book))
