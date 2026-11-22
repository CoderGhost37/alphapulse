"""Builds a Groww stocks trade export with the standard library, in the dialect of the export
for 1 Apr 2026 to 22 Nov 2026: shared strings for text, plain numbers for quantity and value,
blank rows 3 and 5 and the header on row 6. Every name, code, id and figure is made up.
"""

import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from xml.sax.saxutils import escape

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'
HEADERS = (
    "Stock name",
    "Symbol",
    "ISIN",
    "Type",
    "Quantity",
    "Value",
    "Exchange",
    "Exchange Order Id",
    "Execution date and time",
    "Order status",
)
PERIOD = "Order history for stocks from 01-04-2026 to 22-11-2026"
HOLDER = "Asha Example"
CLIENT_CODE = "9990001112"
COLUMNS = "ABCDEFGHIJ"


@dataclass(frozen=True)
class Line:
    """One row under the header. Quantity and value are a number's text as the cell stores
    it; a value of None leaves the cell blank.
    """

    isin: str | None
    symbol: str
    side: str
    quantity: str | None
    value: str | None
    at: str
    ref: str
    exchange: str = "NSE"
    status: str | None = "Executed"
    name: str | None = None


def line(
    stock: tuple[str, str],
    side: str,
    quantity: str,
    value: str,
    at: str,
    ref: str,
    **changes: str | None,
) -> Line:
    """A row for a `(isin, symbol)` pair, such as `line(ALPHA, "BUY", "5.0", "500.0", ...)`."""
    return Line(stock[0], stock[1], side, quantity, value, at, ref, **changes)  # type: ignore[arg-type]


class _Strings:
    def __init__(self) -> None:
        self.values: list[str] = []
        self.index: dict[str, int] = {}

    def cell(self, ref: str, value: str | None) -> str:
        if value is None:
            return ""
        if value not in self.index:
            self.index[value] = len(self.values)
            self.values.append(value)
        return f'<c r="{ref}" t="s"><v>{self.index[value]}</v></c>'

    def part(self) -> bytes:
        items = "".join(f"<si><t>{escape(value)}</t></si>" for value in self.values)
        count = len(self.values)
        return (
            f'{DECLARATION}<sst count="{count}" uniqueCount="{count}" xmlns="{MAIN}">{items}</sst>'
        ).encode()


def _number(ref: str, value: str | None) -> str:
    return "" if value is None else f'<c r="{ref}" t="n"><v>{value}</v></c>'


def _row(number: int, cells: Sequence[str]) -> str:
    body = "".join(cells)
    return f'<row r="{number}">{body}</row>' if body else f'<row r="{number}"/>'


def workbook(
    lines: Sequence[Line],
    *,
    period: str | None = PERIOD,
    headers: Sequence[str] = HEADERS,
    sheets: Sequence[str] = ("Sheet1",),
) -> bytes:
    strings = _Strings()
    rows = [
        _row(1, [strings.cell("A1", "Name"), strings.cell("B1", HOLDER)]),
        _row(2, [strings.cell("A2", "Unique Client Code"), strings.cell("B2", CLIENT_CODE)]),
        _row(3, []),
        _row(4, [strings.cell("A4", period)]),
        _row(5, []),
        _row(
            6, [strings.cell(f"{c}6", header) for c, header in zip(COLUMNS, headers, strict=True)]
        ),
    ]
    for number, item in enumerate(lines, 7):
        texts = {
            "A": item.name or f"{item.symbol} TEST LIMITED",
            "B": item.symbol,
            "C": item.isin,
            "D": item.side,
            "G": item.exchange,
            "H": item.ref,
            "I": item.at,
            "J": item.status,
        }
        cells = [strings.cell(f"{column}{number}", text) for column, text in texts.items()]
        cells[4:4] = [_number(f"E{number}", item.quantity), _number(f"F{number}", item.value)]
        rows.append(_row(number, cells))
    sheet = (
        f'{DECLARATION}<worksheet xmlns="{MAIN}"><sheetData>{"".join(rows)}</sheetData></worksheet>'
    ).encode()
    sheet_tags = "".join(
        f'<sheet name="{escape(name)}" r:id="rId{index}" sheetId="{index}"/>'
        for index, name in enumerate(sheets, 1)
    )
    sheet_links = "".join(
        f'<Relationship Id="rId{index}" Target="worksheets/sheet{index}.xml" '
        f'Type="{OFFICE}/worksheet"/>'
        for index, _ in enumerate(sheets, 1)
    )
    parts = {
        "_rels/.rels": (
            f'{DECLARATION}<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" '
            f'Target="xl/workbook.xml" Type="{OFFICE}/officeDocument"/></Relationships>'
        ).encode(),
        "xl/workbook.xml": (
            f'{DECLARATION}<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}"><sheets>{sheet_tags}'
            "</sheets></workbook>"
        ).encode(),
        "xl/_rels/workbook.xml.rels": (
            f'{DECLARATION}<Relationships xmlns="{PACKAGE}">{sheet_links}<Relationship '
            f'Id="rIdS" Target="sharedStrings.xml" Type="{OFFICE}/sharedStrings"/>'
            "</Relationships>"
        ).encode(),
        "xl/sharedStrings.xml": strings.part(),
    } | {f"xl/worksheets/sheet{index}.xml": sheet for index, _ in enumerate(sheets, 1)}
    content = BytesIO()
    with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in parts.items():
            # A fixed time, so the same rows always make the same bytes.
            info = zipfile.ZipInfo(name, date_time=(2026, 11, 22, 18, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            package.writestr(info, data)
    return content.getvalue()
