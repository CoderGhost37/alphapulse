"""Groww's stocks trade export, the XLSX Kushagra downloads from Groww's reports page.

Pure: the file's bytes in, a `TradeFile` out, or `TradeFileError` when the file as a whole is
not that export. The layout was checked against the export for 1 Apr 2026 to 22 Nov 2026: one
sheet, the account holder's name and client code, a line stating the period, then one header
row and one row per exchange instruction with its side, quantity, total rupee value, exchange,
the exchange's id for it, the IST minute it executed and its status. Only `Executed` appeared
there. A row with any other status is counted by its status and never read as a trade.

Nothing is read from the name and client code rows. A row that cannot be read is kept with its
reason against its ISIN, so the importer can leave that instrument alone; a row with no ISIN
refuses the file, since no instrument could then be called complete.
"""

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from alphapulse.clock import IST
from alphapulse.models.enums import TransactionType
from alphapulse.ooxml import Cell, Limits, Number, Row, Text, Workbook, WorkbookError, shown

# The export for eight months of trades is 7 kB, so this leaves room for decades of them.
MAX_FILE_BYTES = 2 * 2**20
LIMITS = Limits(unzipped_bytes=32 * 2**20, part_bytes=16 * 2**20, ratio=100)

HEADERS = {
    "A": "Stock name",
    "B": "Symbol",
    "C": "ISIN",
    "D": "Type",
    "E": "Quantity",
    "F": "Value",
    "G": "Exchange",
    "H": "Exchange Order Id",
    "I": "Execution date and time",
    "J": "Order status",
}
# The header is row 6 of the export. A file whose header is not this near the top is not it.
HEADER_WITHIN = 20
PERIOD = re.compile(
    r"Order history for stocks from ([0-9]{2}-[0-9]{2}-[0-9]{4}) to ([0-9]{2}-[0-9]{2}-[0-9]{4})"
)
EXECUTED = "executed"
SIDES = {"BUY": TransactionType.BUY, "SELL": TransactionType.SELL}
EXCHANGES = frozenset({"NSE", "BSE"})
MONEY_PLACES = 4

_ISIN = re.compile(r"IN[A-Z0-9]{9}[0-9]")
_REF = re.compile(r"[0-9A-Za-z]{1,40}")
_DAY, _MINUTE = "%d-%m-%Y", "%d-%m-%Y %I:%M %p"


class TradeFileError(ValueError):
    """The file is not a Groww stocks trade export this reader can trust."""


@dataclass(frozen=True)
class FileTrade:
    """One executed row. `value` is the rupees the whole quantity traded for, not a price."""

    row: int
    isin: str
    symbol: str
    name: str
    side: TransactionType
    quantity: Decimal
    value: Decimal
    exchange: str
    # The exchange's own id for the instruction, unique on that exchange on one day.
    exchange_ref: str
    executed_at: datetime

    @property
    def trade_date(self) -> date:
        return self.executed_at.astimezone(IST).date()

    @property
    def key(self) -> str:
        """What makes two rows the same trade, in this file or another. An exchange numbers
        its instructions within a day, so the IST date is part of it.
        """
        return f"{self.exchange}:{self.exchange_ref}:{self.trade_date.isoformat()}"


@dataclass(frozen=True)
class RowProblem:
    row: int
    isin: str
    symbol: str
    name: str
    reason: str


@dataclass(frozen=True)
class TradeFile:
    period_start: date
    period_end: date
    # Rows under the header, whatever their status.
    rows: int
    trades: tuple[FileTrade, ...]
    problems: tuple[RowProblem, ...]
    # Rows whose status is not Executed, counted by the status as written.
    not_executed: Mapping[str, int]


def _text(row: Row, column: str) -> str | None:
    cell = row.get(column)
    return cell.text.strip() if isinstance(cell, Text | Number) else None


def _found(cell: Cell | None) -> str:
    return "nothing" if cell is None else shown(cell)


def _number(row: Row, column: str) -> Decimal | None:
    """The exact decimal a number cell or a text cell spells, never through a float."""
    cell = row.get(column)
    if isinstance(cell, Text):
        cell = Number(cell.where, cell.text.strip())
    return cell.value if isinstance(cell, Number) else None


def _places(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _is_header(row: Row) -> bool:
    return all(_text(row, column) == header for column, header in HEADERS.items())


def _period(row: Row) -> tuple[date, date] | None:
    match = PERIOD.fullmatch(_text(row, "A") or "")
    if match is None:
        return None
    try:
        start, end = (datetime.strptime(text, _DAY).date() for text in match.groups())  # noqa: DTZ007
    except ValueError:
        return None
    return (start, end) if start <= end else None


def _trade(number: int, row: Row, isin: str, symbol: str, name: str) -> FileTrade | str:
    """The row as a trade, or why it cannot be read."""
    side = SIDES.get(_text(row, "D") or "")
    if side is None:
        return f"its type is {_found(row.get('D'))}, not BUY or SELL"
    quantity = _number(row, "E")
    if quantity is None or not quantity.is_finite() or quantity <= 0:
        return f"its quantity is {_found(row.get('E'))}, not a number above 0"
    if quantity != quantity.to_integral_value():
        return f"its quantity {quantity:f} is not a whole number of shares"
    value = _number(row, "F")
    if value is None or not value.is_finite() or value <= 0:
        return f"its value is {_found(row.get('F'))}, not rupees above 0"
    if _places(value) > MONEY_PLACES:
        return f"its value {value:f} has more than {MONEY_PLACES} decimal places"
    exchange = _text(row, "G") or ""
    if exchange not in EXCHANGES:
        return f"its exchange is {_found(row.get('G'))}, not NSE or BSE"
    exchange_ref = _text(row, "H") or ""
    if not _REF.fullmatch(exchange_ref):
        return f"its exchange id is {_found(row.get('H'))}, not letters and digits"
    try:
        minute = datetime.strptime(_text(row, "I") or "", _MINUTE)  # noqa: DTZ007
    except ValueError:
        return f"its execution time is {_found(row.get('I'))}, not like 06-04-2026 10:15 AM"
    return FileTrade(
        row=number,
        isin=isin,
        symbol=symbol,
        name=name,
        side=side,
        quantity=quantity.to_integral_value(),
        value=value,
        exchange=exchange,
        exchange_ref=exchange_ref,
        executed_at=minute.replace(tzinfo=IST).astimezone(UTC),
    )


def parse_trade_file(content: bytes) -> TradeFile:
    try:
        workbook = Workbook(content, LIMITS)
        if len(workbook.sheet_names) != 1:
            raise TradeFileError(
                f"the workbook has {len(workbook.sheet_names)} sheets; Groww's export has one"
            )
        rows = list(workbook.rows(workbook.sheet_names[0]))
    except WorkbookError as error:
        raise TradeFileError(str(error)) from None

    period = None
    header_at = None
    for index, (number, row) in enumerate(rows):
        if number > HEADER_WITHIN:
            break
        period = period or _period(row)
        if _is_header(row):
            header_at = index
            break
    if header_at is None:
        raise TradeFileError(
            f"no row in the first {HEADER_WITHIN} has the columns "
            f"{', '.join(HEADERS.values())}, so this is not Groww's stocks trade export"
        )
    if period is None:
        raise TradeFileError(
            "no line above the columns states the period the export covers, from one "
            "DD-MM-YYYY date to another"
        )

    trades: list[FileTrade] = []
    problems: list[RowProblem] = []
    not_executed: Counter[str] = Counter()
    count = 0
    for number, row in rows[header_at + 1 :]:
        if not row:
            continue
        count += 1
        isin = _text(row, "C") or ""
        if not _ISIN.fullmatch(isin):
            raise TradeFileError(
                f"row {number} has {_found(row.get('C'))} for its ISIN, so no instrument's "
                "trades can be called complete"
            )
        symbol, name = _text(row, "B") or isin, _text(row, "A") or isin
        status = _text(row, "J")
        if status is None:
            reason = f"its status is {_found(row.get('J'))}"
            problems.append(RowProblem(number, isin, symbol, name, reason))
            continue
        if status.lower() != EXECUTED:
            not_executed[status] += 1
            continue
        read = _trade(number, row, isin, symbol, name)
        if isinstance(read, str):
            problems.append(RowProblem(number, isin, symbol, name, read))
        else:
            trades.append(read)
    return TradeFile(
        period_start=period[0],
        period_end=period[1],
        rows=count,
        trades=tuple(trades),
        problems=tuple(problems),
        not_executed=dict(not_executed),
    )
