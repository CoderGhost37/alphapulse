"""Upstox's company statements and shareholding pattern, parsed into the lines AlphaPulse keeps.

Every statement answer has `type`, `time_period` and `units_in` (`crore`), a short summary and,
for a year, `full_statement`: a list of `{particular, history}` line items. The summary's shape
differs by statement: the income statement and cash flow send `{category, history}` blocks, and
the balance sheet sends `history` rows of `{total_asset, total_liability, period}`. Each history
entry is `{value, period}`, newest first, with `value` missing where the company does not report
the line, as for a bank's "Revenue". The tables below are every name Upstox sent for 61 members
across all 23 sectors on 20 Nov 2026; a name not in them is skipped and reported.
"""

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from alphapulse.db import CRORE_SCALE
from alphapulse.models.enums import (
    FundamentalLine,
    Holder,
    PeriodKind,
    PerShareLine,
    Statement,
    StatementBasis,
)

Line = FundamentalLine
PATHS: Mapping[Statement, str] = {
    Statement.INCOME: "income-statement",
    Statement.BALANCE_SHEET: "balance-sheet",
    Statement.CASH_FLOW: "cash-flow",
}
# Where each statement's summary is in `data`, and what its names mean.
SUMMARIES: Mapping[Statement, tuple[str, Mapping[str, FundamentalLine]]] = {
    Statement.INCOME: (
        "income_statement",
        {
            "revenue": Line.REVENUE,
            "operating_profit": Line.OPERATING_PROFIT,
            "net_profit": Line.NET_PROFIT,
        },
    ),
    Statement.BALANCE_SHEET: (
        "history",
        {"total_asset": Line.TOTAL_ASSET, "total_liability": Line.TOTAL_LIABILITY},
    ),
    Statement.CASH_FLOW: (
        "cash_flow",
        {"operating": Line.OPERATING, "investing": Line.INVESTING, "financing": Line.FINANCING},
    ),
}
LINE_ITEMS: Mapping[Statement, Mapping[str, FundamentalLine]] = {
    Statement.INCOME: {
        "Revenue": Line.REVENUE_FROM_OPERATIONS,
        "Other Income": Line.OTHER_INCOME,
        "Total Revenue": Line.TOTAL_REVENUE,
        "Total Expenses": Line.TOTAL_EXPENSES,
        "Profit Before Tax": Line.PROFIT_BEFORE_TAX,
        "Tax": Line.TAX,
        "Profit After Tax": Line.PROFIT_AFTER_TAX,
    },
    Statement.BALANCE_SHEET: {
        "Non-Current Assets": Line.NON_CURRENT_ASSETS,
        "Current Assets": Line.CURRENT_ASSETS,
        "Total Assets": Line.TOTAL_ASSETS,
        "Current Liabilities": Line.CURRENT_LIABILITIES,
        "Net Current Asset": Line.NET_CURRENT_ASSET,
        "Non-Current Liabilities": Line.NON_CURRENT_LIABILITIES,
        "Equity Capital": Line.EQUITY_CAPITAL,
        "Total Equity & Liabilities": Line.TOTAL_EQUITY_AND_LIABILITIES,
    },
    Statement.CASH_FLOW: {
        "Profit before tax": Line.PROFIT_BEFORE_TAX,
        "Income before WC changes": Line.INCOME_BEFORE_WC_CHANGES,
        "Change in Assets": Line.CHANGE_IN_ASSETS,
        "Change in Liabilities": Line.CHANGE_IN_LIABILITIES,
        "Change in WC": Line.CHANGE_IN_WC,
        "Cash flow from Operations": Line.CASH_FLOW_FROM_OPERATIONS,
        "Cash flow from Investing": Line.CASH_FLOW_FROM_INVESTING,
        "Cash flow from Financing": Line.CASH_FLOW_FROM_FINANCING,
        "Total Cash Flow": Line.TOTAL_CASH_FLOW,
        "Cash (Start of the year)": Line.CASH_START_OF_YEAR,
        "Cash (End of the year)": Line.CASH_END_OF_YEAR,
    },
}
# Income statement line items in rupees per share, not crore.
PER_SHARE_ITEMS: Mapping[str, PerShareLine] = {
    "EPS - Basic": PerShareLine.EPS_BASIC,
    "EPS - Diluted": PerShareLine.EPS_DILUTED,
}
HOLDERS = {holder.value: holder for holder in Holder}
# Places kept: crore as `db.Crore`, rupees per share as `db.Price`, percent as `Percent`.
PER_SHARE_PLACES, PERCENT_PLACES = 8, 4


@dataclass(frozen=True, eq=False)
class StatementResponse:
    """One statement for one basis and period kind: values in crore and per-share values in
    rupees, by the first day of the month each period ends in and line. Empty when Upstox has
    no statement on this basis: it then sends each summary with an empty history.
    """

    statement: Statement
    basis: StatementBasis
    period_kind: PeriodKind
    path: str
    body: bytes
    values: Mapping[tuple[date, FundamentalLine], Decimal]
    per_share: Mapping[tuple[date, PerShareLine], Decimal]
    skipped: frozenset[str]

    @property
    def newest(self) -> date | None:
        months = [month for month, _ in self.values] + [month for month, _ in self.per_share]
        return max(months, default=None)


@dataclass(frozen=True, eq=False)
class Shareholding:
    """Each holder category's percentage of the shares by the month of each pattern, as sent."""

    path: str
    body: bytes
    percents: Mapping[tuple[date, Holder], Decimal]
    skipped: frozenset[str]


_MONTHS = {
    name: number
    for number, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1
    )
}
_PERIOD = re.compile(r"([A-Z][a-z]{2}) (\d{4})")


def _period_month(label: object) -> date:
    match = _PERIOD.fullmatch(label) if isinstance(label, str) else None
    if match is None or match[1] not in _MONTHS:
        raise ValueError(f"period {label!r} is not a month such as 'Sep 2026'")
    return date(int(match[2]), _MONTHS[match[1]], 1)


def _number(value: object, places: int) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal | int):
        raise ValueError(f"value {value!r} is not a number")
    amount = Decimal(value)
    exponent = amount.as_tuple().exponent
    # Postgres would round extra places silently, and the value would look restated every run.
    if not isinstance(exponent, int) or exponent < -places:
        raise ValueError(f"value {value!r} has more places than AlphaPulse keeps")
    return amount


Entry = tuple[str, object, object]


def _blocks(blocks: object, label: str) -> Iterator[Entry]:
    """Each `(name, period, value)` of a list of `{<label>, history}` blocks."""
    if not isinstance(blocks, list):
        raise ValueError(f"{blocks!r} is not a list")
    for block in blocks:
        history = block.get("history") if isinstance(block, dict) else None
        if not isinstance(block, dict) or not isinstance(history, list):
            raise ValueError(f"{block!r} is not a {label} with a history")
        for entry in history:
            if not isinstance(entry, dict):
                raise ValueError(f"{block.get(label)} has {entry!r}, not a period and value")
            yield str(block.get(label)), entry.get("period"), entry.get("value")


def _rows(rows: object) -> Iterator[Entry]:
    """Each `(name, period, value)` of a list of rows such as `{total_asset, period}`."""
    if not isinstance(rows, list):
        raise ValueError(f"{rows!r} is not a list")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{row!r} is not a period's row")
        for name, value in row.items():
            if name != "period":
                yield name, row.get("period"), value


def _collect[L](
    entries: Iterable[Entry], names: Mapping[str, L], places: int
) -> dict[tuple[date, L], Decimal]:
    """The value of each named line by period. Names not in `names` and missing values are
    left out.
    """
    values: dict[tuple[date, L], Decimal] = {}
    for name, period, value in entries:
        line = names.get(name)
        if line is None or value is None:
            continue
        key = _period_month(period), line
        amount = _number(value, places)
        if values.setdefault(key, amount) != amount:
            raise ValueError(f"{name} for {period} is sent twice")
    return values


def parse_statement(
    data: Mapping[str, object],
    statement: Statement,
    basis: StatementBasis,
    period_kind: PeriodKind,
    path: str,
    body: bytes,
) -> StatementResponse:
    sent = (data.get("type"), data.get("time_period"), data.get("units_in"))
    if sent != (basis.value, period_kind.value, "crore"):
        raise ValueError(f"type, time_period and units_in are {sent}")
    key, summary_names = SUMMARIES[statement]
    summary = data.get(key)
    summary_entries = list(
        _rows(summary) if statement is Statement.BALANCE_SHEET else _blocks(summary, "category")
    )
    items = list(_blocks(data.get("full_statement") or [], "particular"))
    per_share_names = PER_SHARE_ITEMS if statement is Statement.INCOME else {}
    known = summary_names.keys() | LINE_ITEMS[statement].keys() | per_share_names.keys()
    return StatementResponse(
        statement,
        basis,
        period_kind,
        path,
        body,
        _collect(summary_entries, summary_names, CRORE_SCALE)
        | _collect(items, LINE_ITEMS[statement], CRORE_SCALE),
        _collect(items, per_share_names, PER_SHARE_PLACES),
        frozenset(name for name, _, _ in summary_entries + items) - known,
    )


def parse_shareholding(data: object, path: str, body: bytes) -> Shareholding:
    entries = list(_blocks(data, "category"))
    percents = _collect(entries, HOLDERS, PERCENT_PLACES)
    for (month, holder), percent in percents.items():
        if not 0 <= percent <= 100:
            raise ValueError(f"{holder} for {month:%b %Y} is {percent}%")
    skipped = frozenset(name for name, _, _ in entries) - HOLDERS.keys()
    return Shareholding(path, body, percents, skipped)
