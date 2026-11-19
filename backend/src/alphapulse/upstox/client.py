import email.utils
import json
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Literal

import httpx2

from alphapulse.clock import Clock, utc_now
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


@dataclass(frozen=True)
class RouteSpec:
    host: str
    path: re.Pattern[str]

    @property
    def signed(self) -> bool:
        return self.host == API_HOST


ROUTES: Mapping[Route, RouteSpec] = {
    Route.INSTRUMENTS_FILE: RouteSpec(
        ASSETS_HOST, re.compile(r"/market-quote/instruments/exchange/NSE\.json\.gz")
    ),
    Route.MARKET_STATUS: RouteSpec(API_HOST, re.compile(r"/v2/market/status/(NSE|BSE)")),
}


def _route(request: httpx2.Request) -> Route:
    url = request.url
    if request.method != "GET":
        raise ForbiddenRequestError(f"{request.method} {url.path} is refused: Upstox is read-only")
    for route, spec in ROUTES.items():
        if url.scheme == "https" and url.host == spec.host and spec.path.fullmatch(url.path):
            return route
    raise ForbiddenRequestError(f"GET {url.host}{url.path} is not an allowlisted Upstox route")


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

    def _data(self, path: str) -> Mapping[str, object]:
        shown = f"GET {path}"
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
        if status == 200 and isinstance(body, dict) and body.get("status") == "success":
            data = body.get("data")
            if isinstance(data, dict):
                return data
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
