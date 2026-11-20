import json
from collections.abc import Mapping
from urllib.parse import parse_qsl

import httpx2

from alphapulse.models.enums import FundamentalLine, PeriodKind, StatementBasis

JSON = {"Content-Type": "application/json"}
PREFIX = "/v2/fundamentals/"

# A statement as Upstox sends it: each line's history of periods, newest first.
Lines = Mapping[FundamentalLine, Mapping[str, str]]
INCOME_LINES = (
    FundamentalLine.REVENUE,
    FundamentalLine.OPERATING_PROFIT,
    FundamentalLine.NET_PROFIT,
)


def income_body(lines: Lines, basis: StatementBasis, kind: PeriodKind) -> bytes:
    """A statement in the shape Upstox sent on 20 Nov 2026 (tests/fixtures/upstox/)."""
    blocks = [
        {
            "category": line.value,
            "history": [
                {"value": float(value), "period": period, "change": "+1.0%"}
                for period, value in lines.get(line, {}).items()
            ],
        }
        for line in INCOME_LINES
    ]
    data = {
        "type": basis.value,
        "time_period": kind.value,
        "units_in": "crore",
        "income_statement": blocks,
        "full_statement": None,
    }
    return json.dumps({"status": "success", "data": data}).encode()


def statement(periods: Mapping[str, tuple[str, str, str]]) -> Lines:
    """Revenue, operating profit and net profit by period label, such as `Sep 2026`."""
    return {
        line: {period: values[n] for period, values in periods.items()}
        for n, line in enumerate(INCOME_LINES)
    }


StatementKey = tuple[str, StatementBasis, PeriodKind]


class FakeFundamentals:
    """Serves each ISIN's statements by basis and period kind, and records requests. A statement
    it does not hold comes back with no periods, as a company without such accounts does.
    """

    def __init__(self, statements: Mapping[StatementKey, Lines | bytes]) -> None:
        self.statements: dict[StatementKey, Lines | bytes] = dict(statements)
        self.requests: list[httpx2.Request] = []
        self.fail_on: str | None = None

    def asked(self) -> list[StatementKey]:
        return [self.key(request) for request in self.requests]

    @staticmethod
    def key(request: httpx2.Request) -> StatementKey:
        isin, _ = request.url.path.removeprefix(PREFIX).split("/")
        query = dict(parse_qsl(request.url.query.decode()))
        return isin, StatementBasis(query["type"]), PeriodKind(query["time_period"])

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        key = self.key(request)
        if key[0] == self.fail_on:
            return httpx2.Response(503, content=b"<html>down</html>")
        held = self.statements.get(key, {})
        body = held if isinstance(held, bytes) else income_body(held, key[1], key[2])
        return httpx2.Response(200, content=body, headers=JSON)
