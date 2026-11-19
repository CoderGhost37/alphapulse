import json
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
from urllib.parse import unquote

import httpx2

from alphapulse.clock import IST

CANDLES_PREFIX = "/v3/historical-candle/"
JSON = {"Content-Type": "application/json"}

Row = tuple[float, float, float, float, int | None]


def candles_body(rows: list[list[object]]) -> bytes:
    return json.dumps({"status": "success", "data": {"candles": rows}}).encode()


def weekdays(first: date, last: date) -> list[date]:
    days, day = [], first
    while day <= last:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def flat(close: float, volume: int | None = 1_000) -> Row:
    return (close, close + 1, close - 1, close, volume)


def stamp(day: date, at: time = time(0)) -> str:
    return datetime.combine(day, at, IST).isoformat()


class FakeHistory:
    """Serves each key's days in a window newest first, as Upstox does, and records requests."""

    def __init__(self, histories: Mapping[str, Mapping[date, Row]] | None = None) -> None:
        self.histories: dict[str, dict[date, Row]] = {
            key: dict(days) for key, days in (histories or {}).items()
        }
        self.requests: list[httpx2.Request] = []
        self.stamp: Callable[[date], str] = stamp
        self.fail_on: str | None = None

    def windows(self, key: str | None = None) -> list[tuple[str, date, date]]:
        found = []
        for request in self.requests:
            wire, _, _, to, start = request.url.path.removeprefix(CANDLES_PREFIX).split("/")
            if key is None or wire == key:
                found.append((wire, date.fromisoformat(start), date.fromisoformat(to)))
        return found

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        raw = request.url.raw_path.decode()
        wire, unit, interval, to, start = unquote(raw).removeprefix(CANDLES_PREFIX).split("/")
        assert (unit, interval) == ("days", "1")
        if wire == self.fail_on:
            return httpx2.Response(503, content=b"<html>down</html>")
        first, last = date.fromisoformat(start), date.fromisoformat(to)
        days = self.histories.get(wire, {})
        rows: list[list[object]] = [
            [self.stamp(day), *days[day], 0]
            for day in sorted(days, reverse=True)
            if first <= day <= last
        ]
        return httpx2.Response(200, content=candles_body(rows), headers=JSON)
