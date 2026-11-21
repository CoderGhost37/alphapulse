"""Reads the CSV niftyindices.com's Historical Data page exports for "P/E, P/B & Div. Yield
values".

The site builds the export in the browser from a table whose columns its script names `DATE`,
`pe`, `pb` and `divYield`, so the header the file carries is not documented anywhere. The
parser finds the header row by its names instead of fixing them: a date column and a P/E column
are required, P/B and dividend yield are read when present, an index name column is checked,
any other column is ignored, and the order does not matter. Each name is compared with case,
spaces and punctuation removed, so `P/E`, `PE`, `pe` and `P/E Ratio` are the same column. Lines
above the header, such as a title, are skipped. A line that cannot be read is refused with its
reason, and the rest of the file still loads.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from alphapulse.models.macro import VALUATION_SCALE

NIFTY_50 = "NIFTY 50"
# Where a title or a blank line may sit above the header.
HEADER_SEARCH_LINES = 10
# Above any P/E, P/B or dividend yield an index has had; it guards the column's precision.
LARGEST = Decimal(10) ** 9

_COLUMNS = {
    "date": "date",
    "day": "date",
    "pe": "pe",
    "peratio": "pe",
    "pricetoearnings": "pe",
    "pb": "pb",
    "pbratio": "pb",
    "pricetobook": "pb",
    "divyield": "div_yield",
    "divyld": "div_yield",
    "dividendyield": "div_yield",
    "dy": "div_yield",
    "indexname": "index",
    "index": "index",
}
# 20-Nov-2026 is what the page shows; the rest cover a file saved again from a spreadsheet.
_DATE_FORMATS = ("%d-%b-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y")
_BLANK = {"", "-", "--", "na", "n/a", "nil"}


class ValuationFileError(ValueError):
    """The file as a whole cannot be read: not text, or no header with a date and a P/E."""


@dataclass(frozen=True)
class ValuationRow:
    line: int
    day: date
    pe: Decimal
    pb: Decimal | None
    div_yield: Decimal | None


@dataclass(frozen=True)
class RejectedLine:
    line: int
    text: str
    reason: str


@dataclass(frozen=True)
class ParsedValuations:
    # Header names as the file has them, in its order.
    header: list[str]
    rows: list[ValuationRow]
    rejected: list[RejectedLine]


def _key(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    # A file saved again from Excel on Windows; the values themselves are ASCII.
    try:
        return content.decode("cp1252")
    except UnicodeDecodeError as error:
        raise ValuationFileError(
            f"the file is not text: byte {error.start} cannot be read"
        ) from None


def _columns(cells: list[str]) -> dict[str, int] | None:
    found: dict[str, int] = {}
    for position, cell in enumerate(cells):
        column = _COLUMNS.get(_key(cell))
        if column is not None and column not in found:
            found[column] = position
    return found if "date" in found and "pe" in found else None


def parse_day(text: str) -> date | None:
    for pattern in _DATE_FORMATS:
        try:
            return datetime.strptime(text, pattern).date()  # noqa: DTZ007 - a date, no time
        except ValueError:
            continue
    return None


def _number(text: str, name: str, *, zero_allowed: bool) -> Decimal | None:
    cleaned = text.replace(",", "").removesuffix("%").strip()
    if cleaned.lower() in _BLANK:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(f"{name} {text!r} is not a number") from None
    if not value.is_finite():
        raise ValueError(f"{name} {text!r} is not a number")
    if value < 0:
        raise ValueError(f"{name} {text} is below 0")
    if value == 0 and not zero_allowed:
        raise ValueError(f"{name} {text} is not above 0")
    if value >= LARGEST:
        raise ValueError(f"{name} {text} is too large to be a {name}")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and -exponent > VALUATION_SCALE:
        raise ValueError(f"{name} {text} has more than {VALUATION_SCALE} decimal places")
    return value


def parse_valuations(
    content: bytes, *, today: date, index_code: str = NIFTY_50
) -> ParsedValuations:
    """Read every line of a P/E file for `index_code`. A line naming another index is refused,
    so one upload never mixes indices, and so is a day after `today`, the IST date.
    """
    reader = csv.reader(io.StringIO(_decode(content)))
    try:
        lines = list(reader)
    except csv.Error as error:
        raise ValuationFileError(f"line {reader.line_num} is not valid CSV: {error}") from None
    header_at = columns = None
    for number, cells in enumerate(lines[:HEADER_SEARCH_LINES]):
        columns = _columns(cells)
        if columns is not None:
            header_at = number
            break
    if header_at is None or columns is None:
        raise ValuationFileError(
            "no header with a Date and a P/E column in the first "
            f"{HEADER_SEARCH_LINES} lines; is this the P/E, P/B and Div Yield export?"
        )
    wanted = index_code.strip().upper()
    rows: list[ValuationRow] = []
    rejected: list[RejectedLine] = []
    seen: dict[date, ValuationRow] = {}
    for number, cells in enumerate(lines[header_at + 1 :], start=header_at + 2):
        if not any(cell.strip() for cell in cells):
            continue
        try:
            row = _row(number, cells, columns, wanted, today)
        except ValueError as error:
            rejected.append(RejectedLine(number, ",".join(cells), str(error)))
            continue
        earlier = seen.get(row.day)
        if earlier is not None:
            same = (earlier.pe, earlier.pb, earlier.div_yield) == (row.pe, row.pb, row.div_yield)
            reason = f"repeats {row.day:%d %b %Y} from line {earlier.line}"
            if not same:
                reason += " with other values; the first is kept"
            rejected.append(RejectedLine(number, ",".join(cells), reason))
            continue
        seen[row.day] = row
        rows.append(row)
    return ParsedValuations([cell.strip() for cell in lines[header_at]], rows, rejected)


def _row(
    number: int, cells: list[str], columns: dict[str, int], wanted: str, today: date
) -> ValuationRow:
    width = max(columns.values()) + 1
    if len(cells) < width:
        raise ValueError(f"has {len(cells)} fields, the header needs {width}")
    if "index" in columns:
        named = cells[columns["index"]].strip().upper()
        if named and named != wanted:
            raise ValueError(f"is for {named}, not {wanted}")
    raw_day = cells[columns["date"]].strip()
    day = parse_day(raw_day)
    if day is None:
        raise ValueError(f"date {raw_day!r} is not a date like 20-Nov-2026")
    if day > today:
        raise ValueError(f"{day:%d %b %Y} is in the future")
    pe = _number(cells[columns["pe"]], "P/E", zero_allowed=False)
    if pe is None:
        raise ValueError("has no P/E")
    pb = _number(cells[columns["pb"]], "P/B", zero_allowed=False) if "pb" in columns else None
    div_yield = (
        _number(cells[columns["div_yield"]], "dividend yield", zero_allowed=True)
        if "div_yield" in columns
        else None
    )
    return ValuationRow(number, day, pe, pb, div_yield)
