"""Groww, read only: one login and one holdings read, and nothing else.

Kushagra places every order himself. The transport here sends exactly two requests, the login
and the holdings read, and refuses any other method, URL or query before it leaves the process.
Groww's Python SDK is not used, because it carries order methods.

The access token Groww mints can place orders. It lives in memory for one sync and is never
written to disk, the database or a log. A TOTP code is made in memory for one login.
"""

import base64
import hashlib
import hmac
import json
import re
import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

import httpx2

from alphapulse.clock import IST
from alphapulse.logs import redact
from alphapulse.models.enums import LoginStatus

LOGIN_URL = "https://api.groww.in/v1/token/api/access"
HOLDINGS_URL = "https://api.groww.in/v1/holdings/user"
ALLOWED: frozenset[tuple[str, str]] = frozenset({("POST", LOGIN_URL), ("GET", HOLDINGS_URL)})
USER_AGENT = "AlphaPulse/0.1 python-httpx"
API_VERSION = "1.0"
TIMEOUT_SECONDS = 30.0
DETAIL_LENGTH = 400
_ISIN = re.compile(r"IN[A-Z0-9]{10}")
VISIBLE = re.compile(r"[!-~]+")
QUANTITY_PLACES = 6
PRICE_PLACES = 8
TOTP_STEP_SECONDS = 30
TOTP_DIGITS = 6


class GrowwError(Exception):
    pass


class ForbiddenRequestError(GrowwError):
    pass


class GrowwCallError(GrowwError):
    """A login or holdings read that did not work, with the connection state it leaves.

    The detail is raw and may quote a secret Groww echoed. Pass it through `scrub` before
    it is stored or logged.
    """

    def __init__(self, status: LoginStatus, detail: str, http_status: int | None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.http_status = http_status


PASSED_HEADERS = (b"authorization", b"x-request-id")


def _refused(request: httpx2.Request) -> ForbiddenRequestError:
    return ForbiddenRequestError(
        f"{request.method} {request.url} is refused: AlphaPulse sends Groww only its login and "
        "its holdings read"
    )


def _outgoing(request: httpx2.Request) -> httpx2.Request:
    """The request that goes on the wire, built here rather than trusted from the caller.

    Its method and URL are the allowlist's own strings, its headers this client's fixed ones plus
    the caller's bearer and request id as raw bytes, its only extension the timeout, and a body
    only on the login. Whatever else the caller set (Host, override headers, framing, cookies, a
    `target` extension) never reaches Groww.
    """
    match = [pair for pair in ALLOWED if pair == (request.method, str(request.url))]
    if not match:
        raise _refused(request)
    method, url = match[0]
    body = request.read()
    # A bytes subclass can report a length other than what it writes, so only plain bytes pass.
    if type(body) is not bytes or (method == "GET" and body):
        raise _refused(request)
    headers = [
        (b"User-Agent", USER_AGENT.encode()),
        (b"Accept", b"application/json"),
        (b"x-api-version", API_VERSION.encode()),
    ]
    for name in PASSED_HEADERS:
        values = [value for key, value in request.headers.raw if key.lower() == name]
        headers += [(name, values[0])] if len(values) == 1 else []
    if method == "POST":
        headers.append((b"Content-Type", b"application/json"))
    timeout = request.extensions.get("timeout")
    return httpx2.Request(
        method,
        url,
        headers=headers,
        content=body if method == "POST" else None,
        extensions={"timeout": timeout} if timeout is not None else {},
    )


class GuardedTransport(httpx2.BaseTransport):
    def __init__(self, inner: httpx2.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        request = _outgoing(request)
        response = self._inner.handle_request(request)
        # `network_stream` would hand the caller the open connection to write anything on it.
        response.extensions = {
            key: value
            for key, value in response.extensions.items()
            if key in ("http_version", "reason_phrase")
        }
        if 300 <= response.status_code < 400:
            response.close()
            raise ForbiddenRequestError(
                f"Groww answered {response.status_code}; AlphaPulse never follows a redirect"
            )
        return response

    def close(self) -> None:
        self._inner.close()


@dataclass(frozen=True)
class ApprovalKey:
    """Logs in only on a day Kushagra approved the key on the Groww Cloud keys page."""

    api_key: str = field(repr=False)
    secret: str = field(repr=False)


@dataclass(frozen=True)
class TotpKey:
    """Logs in with no click: Groww's TOTP token as the API key, and the base32 secret its
    codes come from.
    """

    api_key: str = field(repr=False)
    secret: str = field(repr=False)


Credentials = ApprovalKey | TotpKey


@dataclass(frozen=True)
class Login:
    token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True)
class GrowwHolding:
    isin: str
    symbol: str
    # Every unit in the demat, T1 and locked units included.
    quantity: Decimal
    average_price: Decimal


@dataclass(frozen=True, eq=False)
class HoldingsRead:
    content: bytes
    holdings: tuple[GrowwHolding, ...]


def checksum(secret: str, timestamp: int) -> str:
    return hashlib.sha256(f"{secret}{timestamp}".encode()).hexdigest()


def totp_code(secret: str, at: datetime) -> str:
    """The RFC 6238 code an authenticator app shows at `at` for Groww's secret: HMAC-SHA-1,
    30-second steps, six digits. Raises ValueError for a secret that is not base32.
    """
    try:
        key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    except ValueError:
        # The decoder's message can quote the secret.
        raise ValueError("the TOTP secret is not base32") from None
    if not key:
        raise ValueError("the TOTP secret is empty")
    step = int(at.timestamp()) // TOTP_STEP_SECONDS
    digest = hmac.new(key, step.to_bytes(8, "big"), "sha1").digest()
    offset = digest[-1] & 0x0F
    number = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{number % 10**TOTP_DIGITS:0{TOTP_DIGITS}d}"


def _body(response: httpx2.Response) -> object:
    try:
        return json.loads(response.content, parse_float=Decimal)
    except ValueError:
        return None


def _message(body: object) -> str:
    if isinstance(body, dict) and isinstance(error := body.get("error"), dict):
        message = error.get("displayMessage") or error.get("errorMessage") or error.get("message")
        if isinstance(message, str):
            return message.strip()
    return ""


def _failure(
    shown: str, response: httpx2.Response, *, login: Credentials | None = None
) -> GrowwCallError:
    """`login` is the key a refused login was made with, and None for the holdings read."""
    status = response.status_code
    message = _message(_body(response))
    said = f": {message}" if message else ""
    # Seen 22 Nov 2026: an approval key not approved that day gets 403 "Session approval
    # required before generating token". A TOTP key has no approval, so its 400 is a refusal
    # of the token or the code.
    asks_approval = status == 403 and "approval" in message.lower()
    if login is not None and (asks_approval or (status == 400 and isinstance(login, ApprovalKey))):
        state = LoginStatus.NEEDS_APPROVAL
        detail = f"Groww refused the login{said}"
    elif status in (401, 403) or (status == 400 and login is not None):
        state = LoginStatus.REJECTED
        detail = f"{shown} was refused with HTTP {status}{said}"
    else:
        state = LoginStatus.UNCONFIRMED
        detail = f"{shown} answered HTTP {status}{said}"
    return GrowwCallError(state, detail, status)


def scrub(text: str, secrets: Iterable[str]) -> str:
    """Removes each literal secret, then known secret shapes, so a detail never quotes one.

    Details reach this raw: a shape rule run first could eat a secret's front and leave a
    tail the literal no longer matches, and a cut run first could split it the same way.
    """
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return redact(text)[:DETAIL_LENGTH]


def _expiry(value: object) -> datetime:
    """Groww states the expiry as a naive IST time, such as `2026-11-22T06:00:00`."""
    if not isinstance(value, str):
        raise ValueError("no expiry")
    try:
        stated = datetime.fromisoformat(value)
    except ValueError:
        # The parser's message quotes the value, which may be the token itself.
        raise ValueError("the expiry is not an ISO time") from None
    return stated.replace(tzinfo=IST) if stated.tzinfo is None else stated


def _number(row: Mapping[str, object], name: str, places: int) -> Decimal:
    value = row.get(name)
    if isinstance(value, bool) or not isinstance(value, Decimal | int):
        raise ValueError(f"{name} {value!r} is not a number")
    number = Decimal(value)
    if not number.is_finite() or number < 0:
        raise ValueError(f"{name} {value!r} is not a quantity or price")
    exponent = number.normalize().as_tuple().exponent
    if isinstance(exponent, int) and -exponent > places:
        raise ValueError(f"{name} {value!r} has more than {places} decimal places")
    return number


def _holding(row: object) -> GrowwHolding:
    if not isinstance(row, dict):
        raise ValueError(f"{row!r} is not a holding")
    isin, symbol = row.get("isin"), row.get("trading_symbol")
    if not isinstance(isin, str) or not _ISIN.fullmatch(isin):
        raise ValueError(f"ISIN {isin!r} is not an Indian ISIN")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError(f"{isin} has no trading symbol")
    return GrowwHolding(
        isin=isin,
        symbol=symbol.strip(),
        quantity=_number(row, "quantity", QUANTITY_PLACES),
        average_price=_number(row, "average_price", PRICE_PLACES),
    )


def parse_holdings(content: bytes) -> tuple[GrowwHolding, ...]:
    body = json.loads(content, parse_float=Decimal)
    if not isinstance(body, dict) or body.get("status") != "SUCCESS":
        raise ValueError("the status is not SUCCESS")
    payload = body.get("payload")
    rows = payload.get("holdings") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("there is no holdings list")
    holdings = tuple(_holding(row) for row in rows)
    isins = [holding.isin for holding in holdings]
    if len(set(isins)) != len(isins):
        raise ValueError("an ISIN is listed twice")
    return holdings


class GrowwClient:
    def __init__(self, http: httpx2.Client) -> None:
        self._http = http

    def _send(
        self,
        method: str,
        url: str,
        shown: str,
        headers: Mapping[str, str],
        body: Mapping[str, object] | None = None,
    ) -> httpx2.Response:
        try:
            return self._http.request(method, url, headers=headers, json=body)
        except httpx2.TransportError as error:
            # A local protocol error quotes the header it refused, which may hold the token.
            said = "" if isinstance(error, httpx2.LocalProtocolError) else f" {error}"
            raise GrowwCallError(
                LoginStatus.UNCONFIRMED,
                f"{shown} could not reach Groww: {type(error).__name__}{said}",
                None,
            ) from error

    def login(self, credentials: Credentials, now: datetime) -> Login:
        """Logs in with the key as bearer, and a checksum of the approval key's secret or the
        TOTP key's code for `now`.
        """
        proof: dict[str, object]
        if isinstance(credentials, TotpKey):
            proof = {"key_type": "totp", "totp": totp_code(credentials.secret, now)}
        else:
            timestamp = int(now.timestamp())
            proof = {
                "key_type": "approval",
                "checksum": checksum(credentials.secret, timestamp),
                "timestamp": timestamp,
            }
        shown = "POST /v1/token/api/access"
        response = self._send(
            "POST",
            LOGIN_URL,
            shown,
            {
                "Authorization": f"Bearer {credentials.api_key}",
                "x-request-id": str(uuid.uuid4()),
            },
            proof,
        )
        if response.status_code != 200:
            raise _failure(shown, response, login=credentials)
        body = _body(response)
        token = body.get("token") if isinstance(body, dict) else None
        try:
            if not isinstance(token, str) or not isinstance(body, dict):
                raise ValueError("no token")
            if not VISIBLE.fullmatch(token):
                raise ValueError("the token is not visible ASCII")
            expires_at = _expiry(body.get("expiry"))
        except ValueError as error:
            raise GrowwCallError(
                LoginStatus.UNCONFIRMED,
                f"{shown} answered HTTP 200 without a token and its expiry ({error})",
                200,
            ) from error
        return Login(token, expires_at)

    def holdings(self, login: Login) -> HoldingsRead:
        shown = "GET /v1/holdings/user"
        response = self._send(
            "GET", HOLDINGS_URL, shown, {"Authorization": f"Bearer {login.token}"}
        )
        if response.status_code != 200:
            raise _failure(shown, response)
        try:
            holdings = parse_holdings(response.content)
        except ValueError as error:
            raise GrowwCallError(
                LoginStatus.UNCONFIRMED,
                f"{shown} sent holdings AlphaPulse cannot read: {error}",
                200,
            ) from error
        return HoldingsRead(response.content, holdings)


@contextmanager
def open_client(transport: httpx2.BaseTransport | None = None) -> Iterator[GrowwClient]:
    with httpx2.Client(
        transport=GuardedTransport(transport or httpx2.HTTPTransport()),
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "x-api-version": API_VERSION,
        },
        timeout=TIMEOUT_SECONDS,
        follow_redirects=False,
    ) as http:
        yield GrowwClient(http)
