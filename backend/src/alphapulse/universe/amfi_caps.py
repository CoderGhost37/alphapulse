"""AMFI's list of listed companies ranked by six-month average market capitalisation, from the
XLSX AMFI publishes every six months, with SEBI's large, mid and small cap category for each.

Pure: the file's bytes in, a `CapFile` out, or `CapFileError` naming the cell. The layout was
checked against the files for the six months ended 31 December 2025 and 30 June 2026.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from alphapulse.db import CRORE_PRECISION, CRORE_SCALE
from alphapulse.models.enums import CapCategory
from alphapulse.ooxml import (
    Cell,
    Formula,
    Limits,
    Number,
    Row,
    Text,
    Workbook,
    WorkbookError,
    shown,
)

# The 30 Jun 2026 file is 582,050 bytes. Its largest part unzips to 2.75 MB, at most 6.9 times
# its compressed size.
MAX_FILE_BYTES = 4 * 2**20
LIMITS = Limits(unzipped_bytes=32 * 2**20, part_bytes=16 * 2**20, ratio=100)

TITLE = re.compile(
    r"Average Market Capitalization of listed companies during the six months ended "
    r"(30 June|31 December) ([0-9]{4})"
)
HEADERS = {
    "A": "Sr. No.",
    "B": "Company name",
    "C": "ISIN",
    "D": "BSE Symbol",
    "E": "BSE 6 month Avg Total Market Cap in (Rs. Crs.)",
    "F": "NSE Symbol",
    "G": "NSE 6 month Avg Total Market Cap (Rs. Crs.)",
    "H": "MSEI Symbol",
    "I": "MSEI 6 month Avg Total Market Cap in (Rs Crs.)",
    "J": "Average of All Exchanges (Rs. Cr.)",
    "K": "Categorization as per SEBI Circular dated Oct 6, 2017",
}
TITLE_ROW, HEADER_ROW, FIRST_ROW = 1, 2, 3
CATEGORIES = {
    "Large Cap": CapCategory.LARGE,
    "Mid Cap": CapCategory.MID,
    "Small Cap": CapCategory.SMALL,
}
# A list that ranks fewer companies has no small caps, so it cannot be AMFI's full list. More
# rows than this do not prove the list is complete.
MIN_ENTRIES = 251
# The average is stored exactly as `Crore`, never rounded, so it must fit.
MAX_INTEGER_DIGITS, MAX_FRACTION_DIGITS = CRORE_PRECISION - CRORE_SCALE, CRORE_SCALE

_ISIN = re.compile(r"IN[A-Z0-9]{9}[0-9]")
_SYMBOLS = ("D", "F", "H")
_EXCHANGE_CAPS = ("E", "G", "I")
_NONE = "-"


class CapFileError(ValueError):
    """The file is not an AMFI market-cap list this reader can trust."""


@dataclass(frozen=True)
class CapEntry:
    rank: int
    isin: str
    # As AMFI wrote it, spaces included.
    company_name: str
    category: CapCategory
    # Column J, INR crore, the exact decimal the cell stores. Never recomputed from the
    # exchange columns, which can disagree with it (a BSE 0 beside a positive average).
    average_crore: Decimal


@dataclass(frozen=True)
class CapFile:
    # The last day of the six months the averages cover, from the title in A1.
    period_end: date
    # By rank, from 1.
    entries: tuple[CapEntry, ...]


def category_for(rank: int) -> CapCategory:
    """SEBI's category for a rank (Master Circular for Mutual Funds, clause 3.9.1)."""
    if rank <= 100:
        return CapCategory.LARGE
    if rank <= 250:
        return CapCategory.MID
    return CapCategory.SMALL


def read_cap_file(content: bytes) -> CapFile:
    """The list in one AMFI workbook, all of it or none.

    The workbook has one sheet: the title in A1, the eleven headers in row 2 and one company a
    row from row 3, ranked 1, 2, 3 and on with no gap. Only the rank and the average may be
    formulas, and their saved results are used without being recalculated. The exchange
    columns are checked and dropped. Raises CapFileError for anything else.
    """
    try:
        workbook = Workbook(content, LIMITS)
        sheets = workbook.sheet_names
        if len(sheets) != 1:
            raise CapFileError(f"the workbook has {len(sheets)} sheets, not one")
        return _read(sheets[0], workbook.rows(sheets[0]))
    except WorkbookError as error:
        raise CapFileError(str(error)) from None


def _read(sheet: str, rows: Iterator[tuple[int, Row]]) -> CapFile:
    head: dict[int, Row] = {}
    period_end: date | None = None
    entries: list[CapEntry] = []
    isins: dict[str, int] = {}
    ended = False
    for number, cells in rows:
        outside = [cell for column, cell in cells.items() if column not in HEADERS]
        if outside:
            raise CapFileError(f"{outside[0].where} is outside columns A to K")
        if number < FIRST_ROW:
            head[number] = cells
            continue
        if period_end is None:
            period_end = _head(sheet, head)
        if not cells:
            ended = True
            continue
        rank = len(entries) + 1
        if ended or number != FIRST_ROW + len(entries):
            raise CapFileError(
                f"{sheet} row {number} lists a company, but the list runs from row {FIRST_ROW} "
                f"with no gap and ended before row {number}"
            )
        entry = _entry(sheet, number, rank, cells)
        if entry.isin in isins:
            raise CapFileError(
                f"{sheet} C{number} repeats {entry.isin}, listed in row {isins[entry.isin]}"
            )
        isins[entry.isin] = number
        entries.append(entry)
    if period_end is None:
        period_end = _head(sheet, head)
    if len(entries) < MIN_ENTRIES:
        raise CapFileError(
            f"{sheet} ranks {len(entries)} companies; AMFI's full list ranks at least "
            f"{MIN_ENTRIES}, so that some are small caps"
        )
    return CapFile(period_end, tuple(entries))


def _head(sheet: str, head: Mapping[int, Row]) -> date:
    """The period from the title, after checking rows 1 and 2."""
    title_row = head.get(TITLE_ROW, {})
    title = _text(title_row.get("A"), f"{sheet} A1", "the title")
    others = [cell for column, cell in title_row.items() if column != "A"]
    if others:
        raise CapFileError(f"{others[0].where} holds {shown(others[0])}; row 1 holds the title")
    match = TITLE.fullmatch(title)
    if match is None:
        raise CapFileError(
            f"{sheet} A1 says {title!r}, not 'Average Market Capitalization of listed companies "
            "during the six months ended 30 June <year>' or '31 December <year>'"
        )
    year = int(match[2])
    period_end = date(year, 6, 30) if match[1] == "30 June" else date(year, 12, 31)
    headers = head.get(HEADER_ROW, {})
    for column, header in HEADERS.items():
        cell = headers.get(column)
        if not isinstance(cell, Text) or cell.text != header:
            found = shown(cell) if cell else "nothing"
            raise CapFileError(
                f"{sheet} {column}{HEADER_ROW} holds {found}, not the header {header!r}"
            )
    return period_end


def _entry(sheet: str, number: int, rank: int, cells: Row) -> CapEntry:
    def where(column: str) -> str:
        return f"{sheet} {column}{number}"

    for column, cell in cells.items():
        if isinstance(cell, Formula) and column not in ("A", "J"):
            raise CapFileError(
                f"{cell.where} holds a formula; only Sr. No. and the average may be formulas"
            )
    sr_no = _number(cells.get("A"), where("A"), "a rank")
    if sr_no != rank:
        raise CapFileError(
            f"{where('A')} holds Sr. No. {sr_no}, not {rank}; ranks run from 1 in row "
            f"{FIRST_ROW} with no gap or repeat"
        )
    name = _text(cells.get("B"), where("B"), "a company name")
    if not name.strip():
        raise CapFileError(f"{where('B')} holds a blank company name")
    isin = _text(cells.get("C"), where("C"), "an ISIN")
    if not (_ISIN.fullmatch(isin) and _check_digit_holds(isin)):
        raise CapFileError(f"{where('C')} holds {isin!r}, not an ISIN with a valid check digit")
    for column in _SYMBOLS:
        symbol = cells.get(column)
        if symbol is not None and not isinstance(symbol, Text):
            raise CapFileError(f"{symbol.where} holds {shown(symbol)}, not a symbol or '-'")
    for column in _EXCHANGE_CAPS:
        _exchange_cap(cells.get(column))
    average = _number(cells.get("J"), where("J"), "an average market cap")
    _check_average(average, where("J"))
    label = _text(cells.get("K"), where("K"), "a category")
    category = CATEGORIES.get(label)
    if category is None:
        raise CapFileError(
            f"{where('K')} holds {label!r}, not {' or '.join(map(repr, CATEGORIES))}"
        )
    if category is not category_for(rank):
        expected = next(text for text, value in CATEGORIES.items() if value is category_for(rank))
        raise CapFileError(
            f"{where('K')} says {label!r}, but SEBI puts rank {rank} in {expected!r}"
        )
    return CapEntry(rank, isin, name, category, average)


def _text(cell: Cell | None, where: str, what: str) -> str:
    if cell is None:
        raise CapFileError(f"{where} is empty, not {what}")
    if not isinstance(cell, Text):
        raise CapFileError(f"{where} holds {shown(cell)}, not {what}")
    return cell.text


def _number(cell: Cell | None, where: str, what: str) -> Decimal:
    """A number, or the number a formula saved. The formula is never recalculated."""
    if cell is None:
        raise CapFileError(f"{where} is empty, not {what}")
    stored = cell.cached if isinstance(cell, Formula) else cell
    if isinstance(stored, Number) and (value := stored.value) is not None:
        return value
    held = f"a formula with {shown(stored)}" if isinstance(cell, Formula) else shown(cell)
    raise CapFileError(f"{where} holds {held}, not {what}")


def _exchange_cap(cell: Cell | None) -> None:
    if cell is None or (isinstance(cell, Text) and cell.text == _NONE):
        return
    if isinstance(cell, Number) and (value := cell.value) is not None and value >= 0:
        return
    raise CapFileError(f"{cell.where} holds {shown(cell)}, not a market cap, '-' or a blank")


def _check_average(value: Decimal, where: str) -> None:
    if value <= 0:
        raise CapFileError(f"{where} holds the average {value}, which is not above zero")
    exponent = value.as_tuple().exponent
    fraction_digits = -exponent if isinstance(exponent, int) else 0
    if fraction_digits > MAX_FRACTION_DIGITS or value.adjusted() >= MAX_INTEGER_DIGITS:
        raise CapFileError(
            f"{where} holds the average {value}, which has more than {MAX_INTEGER_DIGITS} "
            f"digits before the point or {MAX_FRACTION_DIGITS} after it; averages are kept "
            "exactly, never rounded"
        )


def _check_digit_holds(isin: str) -> bool:
    """The ISIN's last digit is the Luhn check digit of the rest, with letters as 10 to 35."""
    digits = "".join(str(int(character, 36)) for character in isin[:-1])
    total = 0
    for position, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if position % 2 == 0 else 1)
        total += value - 9 if value > 9 else value
    return (10 - total % 10) % 10 == int(isin[-1])
