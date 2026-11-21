"""NSE's corporate actions CSV for equities, as Kushagra downloads it from nseindia.com (Market
Data, Corporate Filings, Corporate Actions, Equity, a date range, Download CSV).

As NSE wrote it on 21 Nov 2026 the header is `SYMBOL, COMPANY NAME, SERIES, PURPOSE, FACE
VALUE, EX-DATE, RECORD DATE, BOOK CLOSURE START DATE, BOOK CLOSURE END DATE`, the file is UTF-8
with a byte-order mark, every field is quoted, an empty one is `-` and dates read `26-Aug-2025`.
Columns are found by name, ignoring case, spaces and punctuation, so their order does not matter
and only SYMBOL, PURPOSE and EX-DATE are needed. FACE VALUE is today's face value, not the one
when the action happened, so a split's face values come from its purpose.

The purpose is free text whose wording changed over the years: `Bonus 1:1` (a new shares for
every b held), `Face Value Split (Sub-Division) - From Rs 2 Per Share To Rs 1 Per Share`,
`Face Value Split From Rs.10/- To Rs.2/-`, and older lines start with a space. One line can
state a bonus and a split together. A line that names a bonus or split whose ratio or face
values cannot be read is kept with the reason and nothing of it is used, so half a line never
counts. Dividends and every other purpose are only counted.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from math import gcd

from alphapulse.models.enums import ListedAction

REQUIRED = ("SYMBOL", "PURPOSE", "EXDATE")
_DATE_FORMATS = ("%d-%b-%Y", "%d %b %Y", "%Y-%m-%d")
_EMPTY = {"", "-"}
_BONUS_WORD = re.compile(r"\bbonus\b", re.IGNORECASE)
_BONUS = re.compile(r"\bbonus\b(?:\s+issue)?(?:\s+of)?\s*(\d+)\s*:\s*(\d+)", re.IGNORECASE)
# A bonus of debentures or preference shares adds no equity shares.
_NOT_EQUITY = re.compile(r"debenture|\bncds?\b|preference|\bbonds?\b", re.IGNORECASE)
_SPLIT_WORD = re.compile(r"\bsplit\b|sub[\s-]*division", re.IGNORECASE)
_FACE_VALUES = re.compile(
    r"\bfrom\s+r[se]\.?\s*(\d+(?:\.\d+)?)\b.*?\bto\s+r[se]\.?\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_CONSOLIDATION = re.compile(r"consolidat", re.IGNORECASE)
_DIVIDEND = re.compile(r"dividend", re.IGNORECASE)


class NseFileError(ValueError):
    """The file as a whole cannot be read, so nothing of it is stored."""


class Purpose(StrEnum):
    SHARE_ACTION = "share_action"
    DIVIDEND = "dividend"
    OTHER = "other"


@dataclass(frozen=True)
class FileAction:
    """For every `ratio_from` shares held, a bonus adds `ratio_to` new shares and a split leaves
    `ratio_to` in their place.
    """

    kind: ListedAction
    ratio_from: int
    ratio_to: int


@dataclass(frozen=True)
class ReadPurpose:
    purpose: Purpose
    actions: tuple[FileAction, ...] = ()
    # Why a bonus or split the purpose names cannot be read; nothing of it is used then.
    problem: str | None = None


@dataclass(frozen=True)
class FileLine:
    """A line that names a bonus or split, read or with the reason it cannot be."""

    line: int
    symbol: str
    purpose: str
    ex_date_text: str
    ex_date: date | None
    record_date: date | None
    actions: tuple[FileAction, ...]
    problem: str | None


@dataclass(frozen=True)
class NseFile:
    lines: int
    share_lines: tuple[FileLine, ...]
    dividends: int
    other: int


def _split(purpose: str) -> FileAction | str:
    found = _FACE_VALUES.search(purpose)
    if found is None:
        return "a split is named without both face values, such as From Rs 10 To Rs 2"
    old, new = Decimal(found[1]), Decimal(found[2])
    if new <= 0 or new >= old:
        return f"a split from Rs {found[1]} to Rs {found[2]} does not lower the face value"
    # Whole face values are kept as stated, as Upstox keeps `2:10`; paise become whole numbers
    # in the same proportion.
    places = max(len(found[1].partition(".")[2]), len(found[2].partition(".")[2]))
    old_whole, new_whole = int(old.scaleb(places)), int(new.scaleb(places))
    common = gcd(old_whole, new_whole) if places else 1
    return FileAction(ListedAction.SPLIT, new_whole // common, old_whole // common)


def read_purpose(purpose: str) -> ReadPurpose:
    """What a purpose states: a bonus, a split or both, a dividend, or something else."""
    actions: list[FileAction] = []
    if _BONUS_WORD.search(purpose) and not _NOT_EQUITY.search(purpose):
        ratios = _BONUS.findall(purpose)
        if len(ratios) != 1:
            reason = (
                "a bonus is named without its ratio, such as Bonus 1:1"
                if not ratios
                else "more than one bonus ratio is named"
            )
            return ReadPurpose(Purpose.SHARE_ACTION, problem=reason)
        ((new, held),) = ratios
        if int(new) == 0 or int(held) == 0:
            return ReadPurpose(
                Purpose.SHARE_ACTION, problem=f"the bonus ratio {new}:{held} has a 0"
            )
        actions.append(FileAction(ListedAction.BONUS, int(held), int(new)))
    if _SPLIT_WORD.search(purpose):
        split = _split(purpose)
        if isinstance(split, str):
            return ReadPurpose(Purpose.SHARE_ACTION, problem=split)
        actions.append(split)
    elif _CONSOLIDATION.search(purpose):
        return ReadPurpose(
            Purpose.SHARE_ACTION,
            problem="a consolidation of shares is not read; enter it by hand if you hold the share",
        )
    if actions:
        return ReadPurpose(Purpose.SHARE_ACTION, tuple(actions))
    return ReadPurpose(Purpose.DIVIDEND if _DIVIDEND.search(purpose) else Purpose.OTHER)


def _day(text: str) -> date | None:
    for form in _DATE_FORMATS:
        try:
            return datetime.strptime(text, form).date()  # noqa: DTZ007
        except ValueError:
            continue
    return None


def _column(cell: str) -> str:
    return re.sub(r"[^A-Z]", "", cell.upper())


def parse_nse_file(content: bytes) -> NseFile:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise NseFileError("the file is not UTF-8 text; upload NSE's CSV as downloaded") from None
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader, None)
        columns = {_column(cell): n for n, cell in enumerate(header or [])}
        missing = [name for name in REQUIRED if name not in columns]
        if header is None or missing:
            raise NseFileError(
                "the first line is not NSE's corporate actions header: it needs SYMBOL, PURPOSE "
                "and EX-DATE columns"
            )
        lines = dividends = other = 0
        share_lines: list[FileLine] = []
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            lines += 1

            def cell(name: str, row: list[str] = row) -> str:
                index = columns.get(name)
                value = row[index].strip() if index is not None and index < len(row) else ""
                return "" if value in _EMPTY else value

            purpose = " ".join(cell("PURPOSE").split())
            read = read_purpose(purpose)
            if read.purpose is Purpose.DIVIDEND:
                dividends += 1
                continue
            if read.purpose is Purpose.OTHER:
                other += 1
                continue
            symbol, ex_text = cell("SYMBOL").upper(), cell("EXDATE")
            ex_date = _day(ex_text)
            problem = read.problem
            if problem is None and not symbol:
                problem = "the line has no symbol"
            if problem is None and ex_date is None:
                problem = (
                    "the line has no ex-date"
                    if not ex_text
                    else f"the ex-date {ex_text!r} is not a date such as 26-Aug-2025"
                )
            share_lines.append(
                FileLine(
                    line=reader.line_num,
                    symbol=symbol,
                    purpose=purpose,
                    ex_date_text=ex_text,
                    ex_date=ex_date,
                    record_date=_day(cell("RECORDDATE")),
                    actions=read.actions if problem is None else (),
                    problem=problem,
                )
            )
    except csv.Error as error:
        raise NseFileError(f"line {reader.line_num} is not valid CSV: {error}") from None
    if lines == 0:
        raise NseFileError("the file has a header and no lines")
    return NseFile(lines, tuple(share_lines), dividends, other)
