import email.utils
import json
import logging
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Literal

import httpx2

from alphapulse.clock import IST, Clock, utc_now
from alphapulse.models.enums import FlowParticipant, PeriodKind, Statement, StatementBasis
from alphapulse.settings import Settings
from alphapulse.upstox.corporate_actions import ListedActions, parse_actions
from alphapulse.upstox.errors import (
    ForbiddenRequestError,
    StaticIpRequiredError,
    UpstoxLoginExpiredError,
    UpstoxLoginMissingError,
    UpstoxLoginRejectedError,
    UpstoxRateLimitedError,
    UpstoxRefusedError,
    UpstoxResponseError,
    UpstoxUnansweredError,
    UpstoxUnavailableError,
)
from alphapulse.upstox.keys import EquityKey, IndexKey, UpstoxKey
from alphapulse.upstox.limiter import PROCESS_LIMITER, RateLimiter
from alphapulse.upstox.login import AnalyticsLogin, read_login
from alphapulse.upstox.market_flows import FlowRow, parse_flows
from alphapulse.upstox.news import NewsPage, parse_news
from alphapulse.upstox.statements import (
    PATHS,
    Shareholding,
    StatementResponse,
    parse_shareholding,
    parse_statement,
)

log = logging.getLogger(__name__)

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
    BALANCE_SHEET = "balance_sheet"
    CASH_FLOW = "cash_flow"
    SHARE_HOLDINGS = "share_holdings"
    CORPORATE_ACTIONS = "corporate_actions"
    NEWS = "news"
    FII_FLOWS = "fii_flows"
    DII_FLOWS = "dii_flows"
    FULL_QUOTES = "full_quotes"


@dataclass(frozen=True)
class RouteSpec:
    host: str
    path: re.Pattern[str]
    # Each query string allowed exactly as sent, parameters in order. "" is no query.
    queries: frozenset[str] = frozenset({""})
    # A route whose query names instruments matches this pattern instead.
    query_pattern: re.Pattern[str] | None = None
    # Routes that may count as one Upstox API share a limiter bucket; by default, the route's.
    bucket: str | None = None

    @property
    def signed(self) -> bool:
        return self.host == API_HOST


FUNDAMENTALS_BUCKET = "fundamentals"
# Upstox refuses a 31st key with UDAPI1193.
NEWS_KEYS_PER_CALL = 30
NEWS_PAGE_SIZE = 100
NEWS_MAX_PAGE = 100
# Upstox refuses a 501st key with UDAPI100042. A request counts once, however many it names.
QUOTE_KEYS_PER_CALL = 500
_EQUITY_KEY = r"NSE_EQ\|IN[A-Z0-9]{10}"
FLOWS_BUCKET = "market_flows"
CASH_SEGMENT = "NSE_EQ|CASH"
# The cash market's daily figures, up to the latest session or up to and including `from`.
_FLOWS_QUERY = re.compile(r"data_type=NSE_EQ%7CCASH&interval=1D(&from=\d{4}-\d{2}-\d{2})?")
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
            r"/v3/historical-candle/(NSE_EQ\|IN[A-Z0-9]{10}|NSE_INDEX\|[A-Za-z0-9]+(%20[A-Za-z0-9]+)*"
            r"|BSE_INDEX\|SENSEX)"
            r"/days/1/\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}"
        ),
    ),
    # Upstox counts its limits per API, and its fundamentals routes may count as one, so they
    # share a bucket. A yearly statement asks for its full statement of line items. A quarterly
    # one does not: there Upstox repeats the yearly items.
    Route.INCOME_STATEMENT: RouteSpec(
        API_HOST,
        re.compile(r"/v2/fundamentals/IN[A-Z0-9]{10}/income-statement"),
        frozenset(f"type={b}&time_period=quarterly" for b in StatementBasis)
        | frozenset(f"type={b}&time_period=yearly&fs=true" for b in StatementBasis),
        bucket=FUNDAMENTALS_BUCKET,
    ),
    Route.BALANCE_SHEET: RouteSpec(
        API_HOST,
        re.compile(r"/v2/fundamentals/IN[A-Z0-9]{10}/balance-sheet"),
        frozenset(f"type={b}&time_period=yearly&fs=true" for b in StatementBasis),
        bucket=FUNDAMENTALS_BUCKET,
    ),
    Route.CASH_FLOW: RouteSpec(
        API_HOST,
        re.compile(r"/v2/fundamentals/IN[A-Z0-9]{10}/cash-flow"),
        frozenset(f"type={b}&time_period=yearly&fs=true" for b in StatementBasis),
        bucket=FUNDAMENTALS_BUCKET,
    ),
    Route.SHARE_HOLDINGS: RouteSpec(
        API_HOST,
        re.compile(r"/v2/fundamentals/IN[A-Z0-9]{10}/share-holdings"),
        bucket=FUNDAMENTALS_BUCKET,
    ),
    Route.CORPORATE_ACTIONS: RouteSpec(
        API_HOST,
        re.compile(r"/v2/fundamentals/IN[A-Z0-9]{10}/corporate-actions"),
        bucket=FUNDAMENTALS_BUCKET,
    ),
    # Matched as sent: the key list is written into the path, so `|` and `,` go unescaped.
    Route.NEWS: RouteSpec(
        API_HOST,
        re.compile(r"/v2/news"),
        frozenset(),
        query_pattern=re.compile(
            rf"category=instrument_keys&instrument_keys={_EQUITY_KEY}(,{_EQUITY_KEY})"
            rf"{{0,{NEWS_KEYS_PER_CALL - 1}}}&page_number=([1-9]|[1-9][0-9]|100)"
            rf"&page_size={NEWS_PAGE_SIZE}"
        ),
    ),
    # Matched as sent, like NEWS.
    Route.FULL_QUOTES: RouteSpec(
        API_HOST,
        re.compile(r"/v2/market-quote/quotes"),
        frozenset(),
        query_pattern=re.compile(
            rf"instrument_key={_EQUITY_KEY}(,{_EQUITY_KEY}){{0,{QUOTE_KEYS_PER_CALL - 1}}}"
        ),
    ),
    # FII and DII may count as one Upstox API, so they share a bucket.
    Route.FII_FLOWS: RouteSpec(
        API_HOST,
        re.compile(r"/v2/market/fii"),
        frozenset(),
        query_pattern=_FLOWS_QUERY,
        bucket=FLOWS_BUCKET,
    ),
    Route.DII_FLOWS: RouteSpec(
        API_HOST,
        re.compile(r"/v2/market/dii"),
        frozenset(),
        query_pattern=_FLOWS_QUERY,
        bucket=FLOWS_BUCKET,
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
            and (
                query in spec.queries
                or (spec.query_pattern is not None and spec.query_pattern.fullmatch(query))
            )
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
            self._limiter.acquire(ROUTES[route].bucket or route)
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


@dataclass(frozen=True)
class CircuitLimits:
    """The lowest and highest price the exchange lets a share trade at now."""

    lower: Decimal
    upper: Decimal


def _circuit_limits(entry: object) -> tuple[str, CircuitLimits] | None:
    """A quote's instrument key and its limits, or None when it states no usable pair."""
    if not isinstance(entry, dict) or not isinstance(key := entry.get("instrument_token"), str):
        raise ValueError(f"{entry!r} has no instrument_token")
    lower, upper = entry.get("lower_circuit_limit"), entry.get("upper_circuit_limit")
    if lower is None or upper is None:
        return None
    limits = CircuitLimits(_price(lower), _price(upper))
    return (key, limits) if 0 < limits.lower < limits.upper else None


def _volume(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, Decimal) and value == value.to_integral_value():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"volume {value!r} is not a whole number")
    return value


def _midnight(stamped: datetime) -> bool:
    return stamped.time() == time(0)


def _candle(row: object, response: CandleResponse) -> tuple[Candle, datetime]:
    """The candle in a row as sent, and its IST stamp. Its values are not judged here: Upstox's
    history holds zero prices and closes outside the day's range.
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
    return candle, local


@dataclass(frozen=True, eq=False)
class FlowResponse:
    path: str
    body: bytes
    rows: tuple[FlowRow, ...]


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
        # The HTTP status of the latest signed request, None until one is answered.
        self.last_status: int | None = None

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
        days: dict[date, tuple[Candle, datetime]] = {}
        for start, to in _windows(first, last):
            path = f"/v3/historical-candle/{key.wire()}/days/1/{to:%Y-%m-%d}/{start:%Y-%m-%d}"
            content, data = self._fetch(path)
            response = CandleResponse(path, content)
            rows = data.get("candles")
            if not isinstance(rows, list):
                raise UpstoxResponseError(f"GET {path} has no candles")
            for row in rows:
                try:
                    candle, stamped = _candle(row, response)
                except ValueError as error:
                    raise UpstoxResponseError(f"GET {path} sent a bad candle: {error}") from error
                if not start <= candle.day <= to:
                    raise UpstoxResponseError(f"GET {path} sent a candle for {candle.day}")
                held = days.get(candle.day)
                if held is None or held[0] == candle:
                    if held is None or _midnight(stamped):
                        days[candle.day] = candle, stamped
                    continue
                # Some days come twice, such as 31 Dec 2015 stamped both 09:21 and midnight with
                # a tick between them. The midnight row is the day's bar.
                if _midnight(stamped) != _midnight(held[1]):
                    if _midnight(stamped):
                        days[candle.day] = candle, stamped
                    continue
                # An index's rows before about 2018 are stamped at any time of day, and a few
                # days come twice: Nifty Bank's 11 Nov 2015 as a 16:09 tick at the last close and
                # the 17:35 Muhurat session. The later stamp is the day's bar.
                if isinstance(key, IndexKey) and not _midnight(stamped):
                    later = max((candle, stamped), held, key=lambda found: found[1])
                    log.warning(
                        "an index sent two candles for one day; the later is kept",
                        extra={"key": key.wire(), "day": candle.day, "kept": later[1].time()},
                    )
                    days[candle.day] = later
                    continue
                raise UpstoxResponseError(f"GET {path} sent two candles for {candle.day}")
            if not rows:
                break
        return [days[day][0] for day in sorted(days)]

    def statement(
        self, isin: str, statement: Statement, basis: StatementBasis, period_kind: PeriodKind
    ) -> StatementResponse:
        query = f"type={basis}&time_period={period_kind}"
        if period_kind is PeriodKind.YEARLY:
            query += "&fs=true"
        path = f"/v2/fundamentals/{isin}/{PATHS[statement]}?{query}"
        content, data = self._fetch(path)
        try:
            return parse_statement(data, statement, basis, period_kind, path, content)
        except ValueError as error:
            raise UpstoxResponseError(f"GET {path} sent a bad statement: {error}") from error

    def share_holdings(self, isin: str) -> Shareholding:
        """The latest 4 quarters' shareholding pattern, whose `data` is a list of holders."""
        path = f"/v2/fundamentals/{isin}/share-holdings"
        content, data = self._send(path)
        try:
            return parse_shareholding(data, path, content)
        except ValueError as error:
            raise UpstoxResponseError(f"GET {path} sent a bad shareholding: {error}") from error

    def corporate_actions(self, isin: str) -> ListedActions:
        """Every corporate action with an ex-date in the last 12 months, newest first."""
        path = f"/v2/fundamentals/{isin}/corporate-actions"
        content, data = self._send(path)
        try:
            return parse_actions(data, path, content)
        except ValueError as error:
            raise UpstoxResponseError(f"GET {path} sent bad corporate actions: {error}") from error

    def news(self, isins: Sequence[str], page: int = 1) -> NewsPage:
        """One page of the last 7 days' news for up to 30 NSE equities, by ISIN. Upstox sends
        at most 3 items per instrument, so one page of 100 holds a whole call.
        """
        if not 1 <= len(isins) <= NEWS_KEYS_PER_CALL:
            raise ValueError(f"news takes 1 to {NEWS_KEYS_PER_CALL} instruments, not {len(isins)}")
        keys = ",".join(EquityKey(isin).wire() for isin in isins)
        path = (
            f"/v2/news?category=instrument_keys&instrument_keys={keys}"
            f"&page_number={page}&page_size={NEWS_PAGE_SIZE}"
        )
        content, data = self._send(path)
        try:
            metadata = json.loads(content).get("metadata")
            return parse_news(data, metadata, isins, path, content)
        except ValueError as error:
            raise UpstoxResponseError(f"GET /v2/news sent bad news: {error}") from error

    def circuit_limits(self, isins: Sequence[str]) -> dict[str, CircuitLimits]:
        """Today's circuit limits of up to 500 NSE shares and ETFs, by ISIN, in one request. A
        name Upstox sends no quote or no limits for is left out.
        """
        if not 1 <= len(isins) <= QUOTE_KEYS_PER_CALL:
            raise ValueError(f"quotes take 1 to {QUOTE_KEYS_PER_CALL} names, not {len(isins)}")
        asked = {EquityKey(isin).wire(): isin for isin in isins}
        data = self._data(f"/v2/market-quote/quotes?instrument_key={','.join(asked)}")
        try:
            # The map's own keys are `NSE_EQ:SYMBOL`; the instrument key is in the quote.
            found = [_circuit_limits(entry) for entry in data.values()]
        except ValueError as error:
            raise UpstoxResponseError(
                f"GET /v2/market-quote/quotes sent a bad quote: {error}"
            ) from error
        return {asked[key]: limits for key, limits in filter(None, found) if key in asked}

    def market_flows(
        self, participant: FlowParticipant, through: date | None = None
    ) -> FlowResponse:
        """FIIs' or DIIs' daily buying and selling in the cash market, in crore: the 30
        sessions up to and including `through`, or the latest 30. Oldest first.
        """
        path = f"/v2/market/{participant}?data_type=NSE_EQ%7CCASH&interval=1D"
        if through is not None:
            path += f"&from={through:%Y-%m-%d}"
        content, data = self._send(path)
        try:
            rows = parse_flows(data)
        except ValueError as error:
            raise UpstoxResponseError(f"GET {path} sent bad flows: {error}") from error
        return FlowResponse(path, content, rows)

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
            raise UpstoxUnansweredError(f"{shown} got no answer from Upstox: {error}") from error
        status = self.last_status = response.status_code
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
    timeout: float = 60.0,
) -> Iterator[UpstoxClient]:
    login = _login(settings.upstox_analytics_token_file)
    guard = _GuardedTransport(
        transport or httpx2.HTTPTransport(), login, limiter or PROCESS_LIMITER, clock
    )
    with httpx2.Client(
        transport=guard, headers={"User-Agent": USER_AGENT}, timeout=timeout, follow_redirects=False
    ) as http:
        expires = login.expires_at if isinstance(login, AnalyticsLogin) else None
        yield UpstoxClient(http, expires)
