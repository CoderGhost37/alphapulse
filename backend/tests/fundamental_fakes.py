import json
from collections.abc import Mapping
from urllib.parse import parse_qsl

import httpx2

from alphapulse.models.enums import (
    FundamentalLine,
    Holder,
    PeriodKind,
    PerShareLine,
    Statement,
    StatementBasis,
)
from alphapulse.upstox.statements import LINE_ITEMS, PATHS, PER_SHARE_ITEMS, SUMMARIES

JSON = {"Content-Type": "application/json"}
PREFIX = "/v2/fundamentals/"
HOLDINGS = "share-holdings"
ACTIONS = "corporate-actions"
NO_ACTIONS = b'{"status":"success","data":[]}'

# A statement as Upstox sends it: each line's history of periods, newest first.
Lines = Mapping[FundamentalLine | PerShareLine, Mapping[str, str]]
Holdings = Mapping[Holder, Mapping[str, str]]
StatementKey = tuple[str, Statement, StatementBasis, PeriodKind]
Asked = StatementKey | tuple[str, str]


def _history(values: Mapping[str, str]) -> list[dict[str, object]]:
    return [{"value": float(value), "period": period} for period, value in values.items()]


def statement_body(
    lines: Lines, statement: Statement, basis: StatementBasis, kind: PeriodKind
) -> bytes:
    """A statement in the shape Upstox sent on 20 Nov 2026 (tests/fixtures/upstox/)."""
    key, summary_names = SUMMARIES[statement]
    summary: list[dict[str, object]]
    if statement is Statement.BALANCE_SHEET:
        rows: dict[str, dict[str, object]] = {}
        for name, line in summary_names.items():
            for period, value in lines.get(line, {}).items():
                rows.setdefault(period, {"period": period})[name] = float(value)
        summary = list(rows.values())
    else:
        summary = [
            {"category": name, "history": _history(lines.get(line, {}))}
            for name, line in summary_names.items()
        ]
    items: dict[str, FundamentalLine | PerShareLine] = {**LINE_ITEMS[statement]}
    if statement is Statement.INCOME:
        items |= PER_SHARE_ITEMS
    full = [
        {"particular": name, "history": _history(lines[line])}
        for name, line in items.items()
        if line in lines
    ]
    data = {
        "type": basis.value,
        "time_period": kind.value,
        "units_in": "crore",
        key: summary,
        "full_statement": full if kind is PeriodKind.YEARLY else None,
    }
    return json.dumps({"status": "success", "data": data}).encode()


def holdings_body(holdings: Holdings) -> bytes:
    data = [{"category": h.value, "history": _history(holdings.get(h, {}))} for h in Holder]
    return json.dumps({"status": "success", "data": data}).encode()


def statement(periods: Mapping[str, tuple[str, str, str]]) -> Lines:
    """Revenue, operating profit and net profit by period label, such as `Sep 2026`."""
    lines = (FundamentalLine.REVENUE, FundamentalLine.OPERATING_PROFIT, FundamentalLine.NET_PROFIT)
    return {
        line: {period: values[n] for period, values in periods.items()}
        for n, line in enumerate(lines)
    }


class FakeFundamentals:
    """Serves each ISIN's statements, shareholding and corporate actions, and records requests.
    A statement or shareholding it does not hold comes back with no periods, as for a company
    without one, and corporate actions it does not hold come back as an empty list.
    """

    def __init__(
        self,
        statements: Mapping[StatementKey, Lines | bytes],
        holdings: Mapping[str, Holdings | bytes] | None = None,
        actions: Mapping[str, bytes] | None = None,
    ) -> None:
        self.statements: dict[StatementKey, Lines | bytes] = dict(statements)
        self.holdings: dict[str, Holdings | bytes] = dict(holdings or {})
        self.actions: dict[str, bytes] = dict(actions or {})
        self.requests: list[httpx2.Request] = []
        self.fail_on: str | None = None

    def asked(self) -> list[Asked]:
        return [self.key(request) for request in self.requests]

    @staticmethod
    def key(request: httpx2.Request) -> Asked:
        isin, path = request.url.path.removeprefix(PREFIX).split("/")
        if path in (HOLDINGS, ACTIONS):
            return isin, path
        (statement,) = (s for s, p in PATHS.items() if p == path)
        query = dict(parse_qsl(request.url.query.decode()))
        return isin, statement, StatementBasis(query["type"]), PeriodKind(query["time_period"])

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        key = self.key(request)
        if key[0] == self.fail_on:
            return httpx2.Response(503, content=b"<html>down</html>")
        if key[1] == ACTIONS:
            body = self.actions.get(key[0], NO_ACTIONS)
        elif len(key) == 2:
            held_holdings = self.holdings.get(key[0], {})
            body = (
                held_holdings if isinstance(held_holdings, bytes) else holdings_body(held_holdings)
            )
        else:
            held = self.statements.get(key, {})
            body = held if isinstance(held, bytes) else statement_body(held, *key[1:])
        return httpx2.Response(200, content=body, headers=JSON)
