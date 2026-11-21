"""Read any AMC portfolio file as plain tables, one (sheet name, rows of cell values) at a time."""

import csv
import html.parser
import io
import pathlib
from collections.abc import Iterator

Table = tuple[str, list[list[object]]]
# A portfolio statement uses the first dozen columns. Some files carry thousands of styled empty ones.
MAX_COLUMNS = 40

SPREADSHEET_SUFFIXES = {".xlsx", ".xlsm", ".xls", ".xlsb", ".csv"}


def read_tables(path: pathlib.Path) -> Iterator[Table]:
    head = path.read_bytes()[:8]
    if head.startswith(b"PK"):
        if path.suffix.lower() == ".xlsb":
            yield from _read_xlsb(path)
        else:
            yield from _read_xlsx(path)
    elif head.startswith(b"\xd0\xcf\x11\xe0"):
        yield from _read_xls(path)
    else:
        text = path.read_bytes().decode("utf-8", errors="replace")
        if "<table" in text.lower():
            yield from _read_html(text)
        else:
            yield path.stem, [list(row) for row in csv.reader(io.StringIO(text))]


def _read_xlsx(path: pathlib.Path) -> Iterator[Table]:
    import openpyxl

    # A file object skips openpyxl's extension check. Some AMCs name an xlsx file .xls.
    book = openpyxl.load_workbook(io.BytesIO(path.read_bytes()), read_only=True, data_only=True)
    for sheet in book.worksheets:
        # Some AMC files declare a one-cell dimension, which makes a read-only sheet stop at A1.
        sheet.reset_dimensions()
        yield sheet.title, [list(row) for row in sheet.iter_rows(max_col=MAX_COLUMNS, values_only=True)]
    book.close()


def _read_xls(path: pathlib.Path) -> Iterator[Table]:
    import xlrd

    book = xlrd.open_workbook(str(path), on_demand=True)
    for index in range(book.nsheets):
        sheet = book.sheet_by_index(index)
        rows = []
        for r in range(sheet.nrows):
            rows.append([None if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK) else cell.value for cell in sheet.row_slice(r, 0, MAX_COLUMNS)])
        yield sheet.name, rows
        book.unload_sheet(index)


def _read_xlsb(path: pathlib.Path) -> Iterator[Table]:
    import pyxlsb

    with pyxlsb.open_workbook(str(path)) as book:
        for name in book.sheets:
            with book.get_sheet(name) as sheet:
                yield name, [[cell.v for cell in row[:MAX_COLUMNS]] for row in sheet.rows()]


class _TableParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[object]]] = []
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables and self.tables[-1]:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None:
            self.tables[-1][-1].append("".join(self._cell).strip() or None)
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _read_html(text: str) -> list[Table]:
    parser = _TableParser()
    parser.feed(text)
    return [(f"table{i + 1}", rows) for i, rows in enumerate(parser.tables)]
