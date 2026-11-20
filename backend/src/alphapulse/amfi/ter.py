"""Reads AMFI's scheme-wise TER workbook and its scheme master file.

The TER file is the "Download Excel" of amfiindia.com/ter-of-mf-schemes: one sheet with a row
per scheme per TER date of the month, and both plans side by side. It names a scheme by its
NSDL scheme code and name, never by AMFI code. The scheme master file
(`DownloadSchemeData_Po.aspx`) gives each AMFI code its scheme's name, so a TER row reaches a
stored scheme only through that name.
"""

import csv
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from typing import NamedTuple

import httpx2

from alphapulse.amfi.http import AmfiResponseError, Download
from alphapulse.ooxml import Limits, Number, Text, Workbook, WorkbookError
from alphapulse.raw_store import XLSX_MEDIA_TYPE

TER_URL = "https://www.amfiindia.com/api/populate-te-rdata-revised"
MASTER_URL = "https://portal.amfiindia.com/DownloadSchemeData_Po.aspx?mf=0"
# Nov 2026's file unzips to 27 MB, almost all of it the one sheet.
LIMITS = Limits(unzipped_bytes=160 * 2**20, part_bytes=150 * 2**20, ratio=200)
_EXCEL_EPOCH = date(1899, 12, 30)
_SCALE = 6
_NOT_KEY = re.compile(r"[^0-9a-z]+")

_COMMON = ("NSDL Scheme Code", "Scheme Name", "Scheme Type", "Scheme Category", "TER Date")
# Up to March 2026, under Regulation 52(6A).
_BASE_TER = (
    "Base TER (%)",
    "Additional expense as per Regulation 52(6A)(b) (%)",
    "Additional expense as per Regulation 52(6A)(c) (%)",
    "GST (%)",
    "Total TER (%)",
)
# From April 2026, under Regulation 66 of the SEBI (Mutual Funds) Regulations, 2026.
_BER = (
    "Base Expense Ratio (BER) (%)",
    "Brokerage cost (%)",
    "Transaction Cost incurred for the purpose of execution of trade (%)",
    "Statutory Levies (including GST) (%)",
    "Total TER (%)",
)
LAYOUTS = {
    name: (
        *_COMMON,
        *(f"Regular Plan - {part}" for part in parts),
        *(f"Direct Plan - {part}" for part in parts),
    )
    for name, parts in (("base_ter", _BASE_TER), ("ber", _BER))
}
_COLUMNS = "ABCDEFGHIJKLMNO"
_PLANS = (("regular", "FGHIJ"), ("direct", "KLMNO"))
MASTER_HEADER = (
    "AMC",
    "Code",
    "Scheme Name",
    "Scheme Type",
    "Scheme Category",
    "Scheme NAV Name",
    "Scheme Minimum Amount",
    "Launch Date",
    " Closure Date",
    "ISIN Div Payout/ ISIN GrowthISIN Div Reinvestment",
)


class TerFormatError(ValueError):
    """The file is not a TER workbook or scheme master in a layout this reader knows."""


@dataclass(frozen=True)
class Component:
    plan: str
    label: str
    value: Decimal


class TerValues(NamedTuple):
    regular_base: Decimal
    regular_total: Decimal
    direct_base: Decimal
    direct_total: Decimal
    components: tuple[Component, ...]


@dataclass(frozen=True)
class TerRow:
    nsdl_code: str
    name: str
    scheme_type: str
    category: str
    ter_date: date
    regular_base: Decimal
    regular_total: Decimal
    direct_base: Decimal
    direct_total: Decimal
    # Every other column, in file order.
    components: tuple[Component, ...]

    @property
    def line(self) -> tuple[str, str]:
        return self.nsdl_code, name_key(self.name)

    def values(self) -> TerValues:
        return TerValues(
            self.regular_base,
            self.regular_total,
            self.direct_base,
            self.direct_total,
            self.components,
        )


@dataclass
class ParsedTer:
    layout: str
    rows: list[TerRow] = field(default_factory=list)
    data_rows: int = 0
    problems: Counter[str] = field(default_factory=Counter)


@dataclass(frozen=True)
class MasterGroup:
    """Every AMFI code the master lists under one scheme name."""

    amcs: frozenset[str]
    codes: frozenset[int]


def name_key(name: str) -> str:
    """The name casefolded, with every run of characters other than letters and digits one
    space. The master file drops the colon in "60:40" and AMFI's files differ in case, so this
    is how the two spell the same scheme. It never drops a letter or digit.
    """
    return " ".join(_NOT_KEY.sub(" ", name.casefold()).split())


def ter_url(month: date) -> str:
    params = {
        "MF_ID": "All",
        "Month": f"{month.month:02d}-{month.year}",
        "strCat": "-1",
        "strType": "-1",
        "excel": "true",
    }
    return str(httpx2.URL(TER_URL, params=params))


def _file(url: str, response: httpx2.Response, media_type: str) -> Download:
    content_type = response.headers.get("Content-Type", "")
    if response.status_code != 200:
        raise AmfiResponseError(f"{url} answered HTTP {response.status_code}")
    if media_type not in content_type.lower():
        raise AmfiResponseError(f"{url} sent {content_type or 'no media type'}, not {media_type}")
    return Download(
        url=url,
        content=response.content,
        content_type=content_type,
        etag=response.headers.get("ETag"),
        last_modified=None,
    )


def fetch_ter(client: httpx2.Client, month: date) -> Download:
    url = ter_url(month)
    return _file(url, client.get(url, follow_redirects=False), XLSX_MEDIA_TYPE)


def fetch_master(client: httpx2.Client) -> Download:
    return _file(MASTER_URL, client.get(MASTER_URL, follow_redirects=True), "text/csv")


def _text(row: Mapping[str, object], column: str) -> str | None:
    cell = row.get(column)
    if isinstance(cell, Text) and cell.text.strip():
        return " ".join(cell.text.split())
    return None


def _decimal(row: Mapping[str, object], column: str, *, signed: bool = False) -> Decimal | None:
    cell = row.get(column)
    if not isinstance(cell, Number) or (value := cell.value) is None:
        return None
    exponent = value.as_tuple().exponent
    if (value < 0 and not signed) or not isinstance(exponent, int) or exponent < -_SCALE:
        return None
    return value


def _ter_date(row: Mapping[str, object]) -> date | None:
    value = _decimal(row, "E")
    if value is None or value != value.to_integral_value():
        return None
    return _EXCEL_EPOCH + timedelta(days=int(value))


def _header(row: Mapping[str, object]) -> str:
    cells = tuple(_text(row, column) or "" for column in _COLUMNS)
    for layout, header in LAYOUTS.items():
        if cells == header and set(row) <= set(_COLUMNS):
            return layout
    raise TerFormatError(f"the TER file's first row is {list(cells)}, not a known layout")


def parse_ter(content: bytes, month: date) -> ParsedTer:
    """Every TER row dated in `month`. A row that cannot be read is counted by kind, never
    guessed. The notes AMFI appends below the data fill only column A and are skipped.
    """
    try:
        workbook = Workbook(content, LIMITS)
        if len(workbook.sheet_names) != 1:
            raise TerFormatError(f"the TER file has the sheets {list(workbook.sheet_names)}")
        rows = workbook.rows(workbook.sheet_names[0])
        number, first = next(rows, (0, {}))
        if number != 1:
            raise TerFormatError("the TER file does not start with its header row")
        parsed = ParsedTer(layout=_header(first))
        for _, row in rows:
            if not any(row.get(column) for column in _COLUMNS[1:]):
                continue
            parsed.data_rows += 1
            if (problem := _read_row(row, month, parsed)) is not None:
                parsed.problems[problem] += 1
    except WorkbookError as error:
        raise TerFormatError(f"the TER file cannot be read: {error}") from None
    return parsed


def _read_row(row: Mapping[str, object], month: date, parsed: ParsedTer) -> str | None:
    code = _text(row, "A")
    name = _text(row, "B")
    if code is None:
        return "no_scheme_code"
    if name is None:
        return "no_scheme_name"
    ter_date = _ter_date(row)
    if ter_date is None:
        return "unreadable_date"
    if (ter_date.year, ter_date.month) != (month.year, month.month):
        return "date_outside_month"
    header = LAYOUTS[parsed.layout]
    parts: dict[str, Decimal] = {}
    components: list[Component] = []
    for plan, columns in _PLANS:
        for position, column in enumerate(columns):
            # AMFI publishes a few negative parts, such as GST of -0.01 for a fund of funds in
            # March 2026, so only a base or total must be at least zero.
            middle = 0 < position < len(columns) - 1
            value = _decimal(row, column, signed=middle)
            if value is None:
                return "unreadable_value"
            if position == 0:
                parts[f"{plan}_base"] = value
            elif position == len(columns) - 1:
                parts[f"{plan}_total"] = value
            else:
                label = header[_COLUMNS.index(column)].split(" - ", 1)[1]
                components.append(Component(plan, label, value))
    parsed.rows.append(
        TerRow(
            nsdl_code=code,
            name=name,
            scheme_type=_text(row, "C") or "",
            category=_text(row, "D") or "",
            ter_date=ter_date,
            components=tuple(components),
            **parts,
        )
    )
    return None


@dataclass(frozen=True)
class MonthRows:
    """A month's row per line: the one with the latest TER date."""

    rows: dict[tuple[str, str], TerRow]
    # Lines whose latest date carries two rows that disagree. They are left out.
    conflicting: tuple[tuple[str, str], ...]


def month_rows(rows: Sequence[TerRow]) -> MonthRows:
    latest: dict[tuple[str, str], list[TerRow]] = {}
    for row in rows:
        kept = latest.get(row.line)
        if kept is None or row.ter_date > kept[0].ter_date:
            latest[row.line] = [row]
        elif row.ter_date == kept[0].ter_date:
            kept.append(row)
    conflicting = tuple(
        line for line, kept in latest.items() if len({row.values() for row in kept}) > 1
    )
    return MonthRows(
        rows={line: kept[0] for line, kept in latest.items() if line not in conflicting},
        conflicting=conflicting,
    )


def parse_master(content: bytes) -> dict[str, MasterGroup]:
    """The scheme master's AMFI codes and AMCs by name key."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise TerFormatError(f"the scheme master is not UTF-8: {error}") from None
    reader = csv.reader(StringIO(text, newline=""))
    header = tuple(next(reader, ()))
    if header != MASTER_HEADER:
        raise TerFormatError(f"the scheme master's header is {list(header)}")
    amcs: dict[str, set[str]] = {}
    codes: dict[str, set[int]] = {}
    for line, record in enumerate(reader, start=2):
        if not record:
            continue
        if len(record) != len(MASTER_HEADER) or not record[1].strip().isdigit():
            raise TerFormatError(f"the scheme master's line {line} is {record}")
        key = name_key(record[2])
        amcs.setdefault(key, set()).add(record[0].strip())
        codes.setdefault(key, set()).add(int(record[1]))
    return {key: MasterGroup(frozenset(amcs[key]), frozenset(codes[key])) for key in sorted(codes)}
