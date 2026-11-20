import email.utils
import json
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Literal

import httpx2

from alphapulse.clock import IST, Clock, utc_now
from alphapulse.db import CRORE_SCALE
from alphapulse.models.enums import FundamentalLine, PeriodKind, StatementBasis
from alphapulse.settings import Settings
from alphapulse.upstox.errors import (
    ForbiddenRequestError,
    StaticIpRequiredError,
    UpstoxLoginExpiredError,
    UpstoxLoginMissingError,
    UpstoxLoginRejectedError,
    UpstoxRateLimitedError,
    UpstoxRefusedError,
    UpstoxResponseError,
    UpstoxUnavailableError,
)
from alphapulse.upstox.keys import UpstoxKey
from alphapulse.upstox.limiter import PROCESS_LIMITER, RateLimiter
from alphapulse.upstox.login import AnalyticsLogin, read_login

API_HOST = "api.upstox.com"
ASSETS_HOST = "assets.upstox.com"
INSTRUMENTS_URL = f"https://{ASSETS_HOST}/market-quote/instruments/exchange/NSE.json.gz"
USER_AGENT = "AlphaPulse/0.1 python-httpx"
# The NSE file was 2.2 MB gzipped on 19 Nov 2026.
MAX_FILE_BYTES = 32 * 1024 * 1024
STATIC_IP_CODE = "UDAPI1221"


class Route(StrEnum):
    INSTRUMENTS_FILE = "instruments_file"
    MARKET_STATUS = "market_status"
    MARKET_HOLIDAYS = "market_holidays"
    DAILY_CANDLES = "daily_candles"
    INCOME_STATEMENT = "income_statement"


@dataclass(frozen=True)
class RouteSpec:
    host: str
    path: re.Pattern[str]
    # Each query string allowed exactly as sent, parameters in order. "" is no query.
    queries: frozenset[str] = frozenset({""})

    @property
    def signed(self) -> bool:
        return self.host == API_HOST


ROUTES: Mapping[Route, RouteSpec] = {
    Route.INSTRUMENTS_FILE: RouteSpec(
        ASSETS_HOST, re.compile(r"/market-quote/instruments/exchange/NSE\.json\.gz")
    ),
    Route.MARKET_STATUS: RouteSpec(API_HOST, re.compile(r"/v2/market/status/(NSE|BSE)")),
    Route.MARKET_HOLIDAYS: RouteSpec(API_HOST, re.compile(r"/v2/market/holidays")),
    # Matched as sent: httpx keeps `|` and writes a space as `%20`.
    Route.DAILY_CANDLES: RouteSpec(
        API_HOST,
        re.compile(
            r"/v3/historical-candle/(NSE_EQ\|IN[A-Z0-9]{10}|NSE_INDEX\|[A-Za-z0-9]+(%20[A-Za-z0-9]+)*)"
            r"/days/1/\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}"
        ),
    ),
    # One route for both bases and periods, so they share one rate bucket as one Upstox API.
    Route.INCOME_STATEMENT: RouteSpec(
        API_HOST,
        re.compile(r"/v2/fundamentals/IN[A-Z0-9]{10}/income-statement"),
        frozenset(f"type={b}&time_period={p}" for b in StatementBasis for p in PeriodKind),
    ),
}


def _route(request: httpx2.Request) -> Route:
    url = request.url
    if request.method != "GET":
        raise ForbiddenRequestError(f"{request.method} {url.path} is refused: Upstox is read-only")
    # The path as it goes on the wire, so an escape such as %2F cannot hide from the pattern.
    sent, _, query = url.raw_path.decode("ascii").partition("?")
    for route, spec in ROUTES.items():
        if (
            url.scheme == "https"
            and url.host == spec.host
            and spec.path.fullmatch(sent)
            and query in spec.queries
        ):
            return route
    shown = f"{sent}?{query}" if query else sent
    raise ForbiddenRequestError(f"GET {url.host}{shown} is not an allowlisted Upstox route")


class _GuardedTransport(httpx2.BaseTransport):
    def __init__(
        self,
        inner: httpx2.BaseTransport,
        login: AnalyticsLogin | UpstoxLoginMissingError,
        limiter: RateLimiter,
        clock: Clock,
    ) -> None:
        self._inner = inner
        self._login = login
        self._limiter = limiter
        self._clock = clock

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        route = _route(request)
        if ROUTES[route].signed:
            if isinstance(self._login, UpstoxLoginMissingError):
                raise UpstoxLoginMissingError(str(self._login))
            if self._login.expired(self._clock()):
                raise UpstoxLoginExpiredError(
                    f"the Upstox login expired at {self._login.expires_at:%Y-%m-%d %H:%M} UTC"
                )
            request.headers["Authorization"] = self._login.bearer()
            self._limiter.acquire(route)
        elif "Authorization" in request.headers:
            raise ForbiddenRequestError(f"{route} is public and must not carry a login")
        response = self._inner.handle_request(request)
        if 300 <= response.status_code < 400:
            response.close()
            raise ForbiddenRequestError(
                f"{route} answered {response.status_code}; AlphaPulse never follows a redirect"
            )
        return response

    def close(self) -> None:
        self._inner.close()


@dataclass(frozen=True)
class InstrumentsFile:
    content: bytes
    last_modified: datetime | None


@dataclass(frozen=True, eq=False)
class CandleResponse:
    path: str
    body: bytes


@dataclass(frozen=True)
class Candle:
    day: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    response: CandleResponse = field(compare=False, repr=False)


# Upstox refuses a daily range longer than 10 years with UDAPI1148.
CANDLE_WINDOW_YEARS = 10


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def _windows(first: date, last: date) -> Iterator[tuple[date, date]]:
    to = last
    while to >= first:
        start = max(first, _years_before(to, CANDLE_WINDOW_YEARS) + timedelta(days=1))
        yield start, to
        to = start - timedelta(days=1)


def _price(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal | int):
        raise ValueError(f"price {value!r} is not a number")
    return Decimal(value)


def _volume(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, Decimal) and value == value.to_integral_value():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"volume {value!r} is not a whole number")
    return value


def _candle(row: object, response: CandleResponse) -> tuple[Candle, bool]:
    """The candle in a row as sent, and whether it is stamped at IST midnight. Its values are
    not judged here: Upstox's history holds zero prices and closes outside the day's range.
    """
    if not isinstance(row, list) or len(row) < 6 or not isinstance(row[0], str):
        raise ValueError(f"{row!r} is not [timestamp, open, high, low, close, volume, oi]")
    stamped = datetime.fromisoformat(row[0])
    if stamped.tzinfo is None:
        raise ValueError(f"timestamp {row[0]!r} has no offset")
    open_, high, low, close = (_price(value) for value in row[1:5])
    # India VIX stamps 09:15 before 30 Nov 2018 and midnight after; the IST day is the session.
    local = stamped.astimezone(IST)
    candle = Candle(local.date(), open_, high, low, close, _volume(row[5]), response)
    return candle, local.time() == time(0)


@dataclass(frozen=True, eq=False)
class IncomeStatement:
    """Revenue, operating profit and net profit in crore as sent, by the first day of the month
    each period ends in and line. Empty when Upstox has no statement on this basis: it then
    sends each category with an empty history.
    """

    basis: StatementBasis
    period_kind: PeriodKind
    path: str
    body: bytes
    values: Mapping[tuple[date, FundamentalLine], Decimal]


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


def _crore(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal | int):
        raise ValueError(f"value {value!r} is not a number")
    amount = Decimal(value)
    exponent = amount.as_tuple().exponent
    # Postgres would round extra places silently, and the value would look restated every run.
    if not isinstance(exponent, int) or exponent < -CRORE_SCALE:
        raise ValueError(f"value {value!r} has more places than AlphaPulse keeps")
    return amount


def _income_values(
    data: Mapping[str, object], basis: StatementBasis, period_kind: PeriodKind
) -> dict[tuple[date, FundamentalLine], Decimal]:
    """The kept lines of `data.income_statement`, a list of `{category, history}` where each
    history entry is `{value, period, change}`, newest first. Other categories are not kept.
    """
    sent = (data.get("type"), data.get("time_period"), data.get("units_in"))
    if sent != (basis.value, period_kind.value, "crore"):
        raise ValueError(f"type, time_period and units_in are {sent}")
    lines = data.get("income_statement")
    if not isinstance(lines, list):
        raise ValueError("there is no income_statement list")
    kept = {line.value: line for line in FundamentalLine}
    values: dict[tuple[date, FundamentalLine], Decimal] = {}
    for block in lines:
        history = block.get("history") if isinstance(block, dict) else None
        if not isinstance(block, dict) or not isinstance(history, list):
            raise ValueError(f"{block!r} is not a category with a history")
        line = kept.get(str(block.get("category")))
        if line is None:
            continue
        for entry in history:
            if not isinstance(entry, dict):
                raise ValueError(f"{line} has {entry!r}, not a period and value")
            if entry.get("value") is None:
                continue
            key = _period_month(entry.get("period")), line
            value = _crore(entry["value"])
            if values.setdefault(key, value) != value:
                raise ValueError(f"{line} for {entry.get('period')} is sent twice")
    return values


@dataclass(frozen=True)
class MarketHoliday:
    """One day of Upstox's holiday list as sent: the exchanges closed all day, and the hours
    of each exchange that opens.
    """

    day: date
    description: str
    holiday_type: str
    closed: frozenset[str]
    hours: Mapping[str, tuple[datetime, datetime]]


@dataclass(frozen=True, eq=False)
class HolidayList:
    path: str
    body: bytes
    holidays: tuple[MarketHoliday, ...]


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _text(entry: Mapping[str, object], name: str) -> str:
    value = entry.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} {value!r} is not text")
    return value.strip()


def _instant(value: object) -> datetime:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"time {value!r} is not epoch milliseconds")
    return _EPOCH + timedelta(milliseconds=value)


def _holiday(entry: object) -> MarketHoliday:
    if not isinstance(entry, dict):
        raise ValueError(f"{entry!r} is not a holiday")
    day = date.fromisoformat(_text(entry, "date"))
    closed, opened = entry.get("closed_exchanges"), entry.get("open_exchanges")
    if not isinstance(closed, list) or not all(isinstance(name, str) for name in closed):
        raise ValueError(f"{day} has closed_exchanges {closed!r}")
    if not isinstance(opened, list):
        raise ValueError(f"{day} has open_exchanges {opened!r}")
    hours: dict[str, tuple[datetime, datetime]] = {}
    for session in opened:
        if not isinstance(session, dict):
            raise ValueError(f"{day} has an open exchange {session!r}")
        exchange = _text(session, "exchange")
        if exchange in hours:
            raise ValueError(f"{day} opens {exchange} twice")
        hours[exchange] = _instant(session.get("start_time")), _instant(session.get("end_time"))
    return MarketHoliday(
        day, _text(entry, "description"), _text(entry, "holiday_type"), frozenset(closed), hours
    )


def _error(body: object) -> tuple[str, str]:
    if isinstance(body, dict) and isinstance(errors := body.get("errors"), list) and errors:
        first = errors[0]
        if isinstance(first, dict):
            code = first.get("errorCode") or first.get("error_code") or ""
            return str(code), str(first.get("message") or "")
    return "", ""


class UpstoxClient:
    def __init__(self, http: httpx2.Client, login_expires_at: datetime | None) -> None:
        self._http = http
        self.login_expires_at = login_expires_at
        self.requests_sent = 0

    def instruments_file(self) -> InstrumentsFile:
        try:
            with self._http.stream("GET", INSTRUMENTS_URL) as response:
                shown = f"the instruments file answered HTTP {response.status_code}"
                if response.status_code >= 500:
                    raise UpstoxUnavailableError(shown)
                if response.status_code != 200:
                    raise UpstoxResponseError(shown)
                content = bytearray()
                for chunk in response.iter_bytes():
                    content += chunk
                    if len(content) > MAX_FILE_BYTES:
                        raise UpstoxResponseError(
                            f"the instruments file is over {MAX_FILE_BYTES} bytes"
                        )
                modified = response.headers.get("Last-Modified")
        except httpx2.TransportError as error:
            raise UpstoxUnavailableError(
                f"the instruments file could not be fetched: {error}"
            ) from error
        try:
            last_modified = email.utils.parsedate_to_datetime(modified) if modified else None
        except ValueError:
            last_modified = None
        return InstrumentsFile(bytes(content), last_modified)

    def market_status(self, exchange: Literal["NSE", "BSE"] = "NSE") -> str:
        data = self._data(f"/v2/market/status/{exchange}")
        status = data.get("status")
        if not isinstance(status, str):
            raise UpstoxResponseError(f"market status for {exchange} has no status")
        return status

    def daily_candles(self, key: UpstoxKey, first: date, last: date) -> list[Candle]:
        """Daily candles from `first` to `last`, oldest first, one per day.

        Walks back from `last` in windows under 10 years and stops at the first empty window,
        which is the listing day or the start of Upstox's history.
        """
        days: dict[date, tuple[Candle, bool]] = {}
        for start, to in _windows(first, last):
            path = f"/v3/historical-candle/{key.wire()}/days/1/{to:%Y-%m-%d}/{start:%Y-%m-%d}"
            content, data = self._fetch(path)
            response = CandleResponse(path, content)
            rows = data.get("candles")
            if not isinstance(rows, list):
                raise UpstoxResponseError(f"GET {path} has no candles")
            for row in rows:
                try:
                    candle, midnight = _candle(row, response)
                except ValueError as error:
                    raise UpstoxResponseError(f"GET {path} sent a bad candle: {error}") from error
                if not start <= candle.day <= to:
                    raise UpstoxResponseError(f"GET {path} sent a candle for {candle.day}")
                # Some days come twice, such as 31 Dec 2015 stamped both 09:21 and midnight with
                # a tick between them. The midnight row is the day's bar.
                held = days.get(candle.day)
                if held and held[0] != candle and held[1] == midnight:
                    raise UpstoxResponseError(f"GET {path} sent two candles for {candle.day}")
                if held is None or (midnight and not held[1]):
                    days[candle.day] = candle, midnight
            if not rows:
                break
        return [days[day][0] for day in sorted(days)]

    def income_statement(
        self, isin: str, basis: StatementBasis, period_kind: PeriodKind
    ) -> IncomeStatement:
        path = f"/v2/fundamentals/{isin}/income-statement?type={basis}&time_period={period_kind}"
        content, data = self._fetch(path)
        try:
            values = _income_values(data, basis, period_kind)
        except ValueError as error:
            raise UpstoxResponseError(f"GET {path} sent a bad statement: {error}") from error
        return IncomeStatement(basis, period_kind, path, content, values)

    def market_holidays(self) -> HolidayList:
        """Every exchange's holidays and special sessions Upstox has loaded, today the current
        year's. Next year's appears only once Upstox loads it.
        """
        path = "/v2/market/holidays"
        content, data = self._send(path)
        try:
            if not isinstance(data, list):
                raise ValueError("data is not a list")
            holidays = tuple(_holiday(entry) for entry in data)
        except ValueError as error:
            raise UpstoxResponseError(f"GET {path} sent a bad holiday list: {error}") from error
        return HolidayList(path, content, holidays)

    def _data(self, path: str) -> Mapping[str, object]:
        return self._fetch(path)[1]

    def _fetch(self, path: str) -> tuple[bytes, Mapping[str, object]]:
        content, data = self._send(path)
        if not isinstance(data, dict):
            raise UpstoxResponseError(f"GET {path} answered HTTP 200 without Upstox's data")
        return content, data

    def _send(self, path: str) -> tuple[bytes, object]:
        shown = f"GET {path}"
        self.requests_sent += 1
        try:
            response = self._http.get(
                f"https://{API_HOST}{path}", headers={"Accept": "application/json"}
            )
        except httpx2.TransportError as error:
            raise UpstoxUnavailableError(f"{shown} could not reach Upstox: {error}") from error
        status = response.status_code
        try:
            body: object = json.loads(response.content, parse_float=Decimal)
        except ValueError:
            body = None
        if (
            status == 200
            and isinstance(body, dict)
            and body.get("status") == "success"
            and "data" in body
        ):
            return response.content, body["data"]
        code, message = _error(body)
        if status == 401 and code == STATIC_IP_CODE:
            raise StaticIpRequiredError(f"{shown} works only from the account's static IP")
        if status == 401:
            raise UpstoxLoginRejectedError(f"{shown} was refused: {code} {message}".strip())
        if status == 429:
            raise UpstoxRateLimitedError(f"{shown} was rate limited")
        if status == 400 and code:
            raise UpstoxRefusedError(code, message)
        if status >= 500:
            raise UpstoxUnavailableError(f"{shown} answered HTTP {status}")
        raise UpstoxResponseError(f"{shown} answered HTTP {status} without Upstox's data")


def _login(path: Path | None) -> AnalyticsLogin | UpstoxLoginMissingError:
    if path is None:
        return UpstoxLoginMissingError("UPSTOX_ANALYTICS_TOKEN_FILE is not set")
    try:
        return read_login(path)
    except UpstoxLoginMissingError as missing:
        return missing


@contextmanager
def open_client(
    settings: Settings,
    *,
    transport: httpx2.BaseTransport | None = None,
    limiter: RateLimiter | None = None,
    clock: Clock = utc_now,
) -> Iterator[UpstoxClient]:
    login = _login(settings.upstox_analytics_token_file)
    guard = _GuardedTransport(
        transport or httpx2.HTTPTransport(), login, limiter or PROCESS_LIMITER, clock
    )
    with httpx2.Client(
        transport=guard, headers={"User-Agent": USER_AGENT}, timeout=60.0, follow_redirects=False
    ) as http:
        expires = login.expires_at if isinstance(login, AnalyticsLogin) else None
        yield UpstoxClient(http, expires)
