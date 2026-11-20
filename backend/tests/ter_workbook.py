"""Builds AMFI TER workbooks with the standard library, in the dialect of AMFI's own export: one
sheet, every text cell a `str` cell with no formula, no shared strings, and the notes AMFI
appends below the data in column A only.

The rows in `fixtures/amfi/ter-rows.tsv` are AMFI's own, copied cell text for cell text from
the files for November 2026 and March 2026 (fetched 21 Nov 2026): 360 ONE Balanced Hybrid,
Parag Parikh Flexi Cap (whose TER fell on 4 Nov), Zerodha CASE Overnight (not in the scheme
master under that name), Motilal Oswal's aggressive asset allocation fund of funds (a GST of
-0.01) and the two Groww schemes AMFI filed under one NSDL code. `scheme-master-sample.csv` is
the header and those schemes' lines of AMFI's scheme master from the same day.
"""

import zipfile
from collections.abc import Iterator, Sequence
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from alphapulse.amfi.ter import LAYOUTS

FIXTURES = Path(__file__).parent / "fixtures" / "amfi"
MASTER = (FIXTURES / "scheme-master-sample.csv").read_bytes()
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
COLUMNS = "ABCDEFGHIJKLMNO"
NOTES = (
    "Disclaimer :",
    "1. Base Expense Ratio (BER) as per Regulation 66(7) of SEBI (Mutual Funds) Regulations, 2026.",
)

type Row = Sequence[str | None]


def fixture_rows(month: str) -> list[tuple[str, ...]]:
    """AMFI's rows for `month` ("11-2026" or "03-2026"), columns A to O as cell text."""
    rows = []
    for line in (FIXTURES / "ter-rows.tsv").read_text().splitlines():
        first, *cells = line.split("\t")
        if first == month:
            rows.append(tuple(cells))
    return rows


def _cell(column: str, number: int, value: str | None) -> str:
    """One cell; a row shorter than A to O leaves the rest blank."""
    if value is None or value == "":
        return ""
    ref = f"{column}{number}"
    if column in "ABCD" or number == 1:
        return f'<c r="{ref}" t="str"><v>{escape(value)}</v></c>'
    return f'<c r="{ref}"><v>{escape(value)}</v></c>'


def _pairs(line: Row) -> Iterator[tuple[str, str | None]]:
    """Columns A onwards with the line's cells; a short line leaves the rest blank."""
    return zip(COLUMNS[: len(line)], line, strict=True)


def workbook(rows: Sequence[Row], *, layout: str = "ber", header: Row | None = None) -> bytes:
    lines = [header or LAYOUTS[layout], *rows, *((note,) for note in NOTES)]
    sheet = "".join(
        f'<row r="{number}">'
        + "".join(_cell(column, number, value) for column, value in _pairs(line))
        + "</row>"
        for number, line in enumerate(lines, start=1)
    )
    parts = {
        "_rels/.rels": (
            f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" '
            f'Type="{OFFICE}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}"><sheets>'
            '<sheet sheetId="1" name="TER_Revised" state="visible" r:id="rId3"/>'
            "</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId3" '
            f'Type="{OFFICE}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
        ),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{MAIN}"><sheetData>{sheet}</sheetData></worksheet>'
        ),
    }
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def month_workbook(month: str) -> bytes:
    """The fixture's rows for `month` in the layout AMFI used that month."""
    return workbook(fixture_rows(month), layout={"11-2026": "ber", "03-2026": "base_ter"}[month])
