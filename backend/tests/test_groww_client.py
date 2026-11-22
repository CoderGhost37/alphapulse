"""The Groww login and holdings read. Groww is a MockTransport; every name and number is made
up. The transport's refusals are in `test_no_order_code.py`, the one file allowed to spell a
forbidden Groww URL.
"""

import base64
import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

import httpx2
import pytest

from alphapulse.clock import IST
from alphapulse.groww.client import (
    HOLDINGS_URL,
    LOGIN_URL,
    ApprovalKey,
    Credentials,
    GrowwCallError,
    GrowwHolding,
    Login,
    TotpKey,
    checksum,
    open_client,
    scrub,
    totp_code,
)
from alphapulse.models.enums import LoginStatus

AT = datetime(2026, 11, 20, 8, 50, tzinfo=IST)
EPOCH = 1795580400
API_KEY = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.c2lnbmF0dXJl"  # gitleaks:allow
SECRET = "test-secret-not-real"
TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0b2tlbiJ9.dG9rZW4tc2ln"  # gitleaks:allow
CREDENTIALS = ApprovalKey(API_KEY, SECRET)
TOTP_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0b3RwIn0.dG90cC1zaWduYXR1cmU"  # gitleaks:allow
# RFC 6238's test key, as an authenticator app is given it.
TOTP_SECRET = base64.b32encode(b"12345678901234567890").decode()
TOTP_KEY = TotpKey(TOTP_TOKEN, TOTP_SECRET)
JSON = {"Content-Type": "application/json"}


def login_body(expiry: str = "2026-11-21T06:00:00") -> bytes:
    return json.dumps(
        {
            "token": TOKEN,
            "tokenRefId": "ref-1",
            "sessionName": "Test",
            "expiry": expiry,
            "active": True,
        }
    ).encode()


def holding_row(isin: str, symbol: str, quantity: float, average: float) -> dict[str, object]:
    return {
        "isin": isin,
        "trading_symbol": symbol,
        "quantity": quantity,
        "average_price": average,
        "t1_quantity": 0.0,
        "demat_free_quantity": quantity,
        "demat_locked_quantity": 0.0,
        "groww_locked_quantity": 0.0,
        "pledge_quantity": 0.0,
        "repledge_quantity": 0.0,
        "corporate_action_additional_quantity": 0,
        "active_demat_transfer_quantity": 0,
        "tradable_exchanges": ["NSE", "BSE"],
    }


def holdings_body(*rows: dict[str, object]) -> bytes:
    return json.dumps({"status": "SUCCESS", "payload": {"holdings": list(rows)}}).encode()


def error_body(message: str) -> bytes:
    return json.dumps({"status": "FAILURE", "error": {"displayMessage": message}}).encode()


class FakeGroww:
    """Answers the login and the holdings read; records each request it was sent."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.login: Callable[[httpx2.Request], httpx2.Response] = lambda _: httpx2.Response(
            200, content=login_body(), headers=JSON
        )
        self.holdings: Callable[[httpx2.Request], httpx2.Response] = lambda _: httpx2.Response(
            200,
            content=holdings_body(holding_row("INE000A01011", "ALPHA", 10.0, 101.25)),
            headers=JSON,
        )

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if str(request.url) == LOGIN_URL:
            return self.login(request)
        return self.holdings(request)

    def sent(self) -> list[tuple[str, str]]:
        return [(request.method, str(request.url)) for request in self.requests]


@pytest.fixture
def groww() -> FakeGroww:
    return FakeGroww()


def login(groww: FakeGroww, credentials: Credentials = CREDENTIALS) -> Login:
    with open_client(httpx2.MockTransport(groww)) as client:
        return client.login(credentials, AT)


def test_the_checksum_is_the_sha256_of_the_secret_then_the_epoch_seconds() -> None:
    expected = hashlib.sha256(f"{SECRET}{EPOCH}".encode()).hexdigest()
    assert checksum(SECRET, EPOCH) == expected


def test_the_login_posts_the_approval_key_with_a_checksum_of_the_clock(groww: FakeGroww) -> None:
    found = login(groww)

    (request,) = groww.requests
    assert (request.method, str(request.url)) == ("POST", LOGIN_URL)
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"
    assert request.headers["x-api-version"] == "1.0"
    assert request.headers["x-request-id"]
    timestamp = int(AT.timestamp())
    assert json.loads(request.content) == {
        "key_type": "approval",
        "checksum": checksum(SECRET, timestamp),
        "timestamp": timestamp,
    }
    assert found.expires_at == datetime(2026, 11, 21, 6, 0, tzinfo=IST)


@pytest.mark.parametrize(
    ("epoch", "code"),
    [
        # RFC 6238 appendix B, SHA-1, shortened to the six digits an authenticator shows.
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_the_totp_code_is_the_one_an_authenticator_shows(epoch: int, code: str) -> None:
    assert totp_code(TOTP_SECRET, datetime.fromtimestamp(epoch, IST)) == code


def test_the_totp_code_reads_a_secret_in_lower_case_without_padding() -> None:
    secret = base64.b32encode(b"1234567890").decode().rstrip("=").lower()
    assert totp_code(secret, AT) == totp_code(secret.upper(), AT)


@pytest.mark.parametrize("secret", ["not base32!", "ABC1", ""])
def test_a_totp_secret_that_is_not_base32_is_refused_without_quoting_it(secret: str) -> None:
    with pytest.raises(ValueError, match="TOTP secret") as raised:
        totp_code(secret, AT)
    assert secret == "" or secret not in str(raised.value)


def test_the_login_posts_the_totp_token_with_the_code_for_the_clock(groww: FakeGroww) -> None:
    found = login(groww, TOTP_KEY)

    (request,) = groww.requests
    assert (request.method, str(request.url)) == ("POST", LOGIN_URL)
    assert request.headers["Authorization"] == f"Bearer {TOTP_TOKEN}"
    assert json.loads(request.content) == {"key_type": "totp", "totp": totp_code(TOTP_SECRET, AT)}
    assert found.expires_at == datetime(2026, 11, 21, 6, 0, tzinfo=IST)


@pytest.mark.parametrize(
    ("answer", "status", "said"),
    [
        (
            httpx2.Response(400, content=error_body("Invalid TOTP")),
            LoginStatus.REJECTED,
            "POST /v1/token/api/access was refused with HTTP 400: Invalid TOTP",
        ),
        (
            httpx2.Response(401, content=error_body("Invalid API key")),
            LoginStatus.REJECTED,
            "POST /v1/token/api/access was refused with HTTP 401: Invalid API key",
        ),
        (
            httpx2.Response(403, content=error_body("Session approval required")),
            LoginStatus.NEEDS_APPROVAL,
            "Groww refused the login: Session approval required",
        ),
    ],
)
def test_a_refused_totp_login_is_a_refusal_unless_groww_asks_for_approval(
    groww: FakeGroww, answer: httpx2.Response, status: LoginStatus, said: str
) -> None:
    groww.login = lambda _: answer
    with pytest.raises(GrowwCallError) as raised:
        login(groww, TOTP_KEY)
    assert (raised.value.status, raised.value.detail) == (status, said)


def test_the_token_does_not_print(groww: FakeGroww) -> None:
    found = login(groww)
    assert TOKEN not in repr(found)
    assert SECRET not in repr(CREDENTIALS)
    assert API_KEY not in repr(CREDENTIALS)
    assert TOTP_TOKEN not in repr(TOTP_KEY)
    assert TOTP_SECRET not in repr(TOTP_KEY)


@pytest.mark.parametrize(
    ("answer", "status", "http_status", "said"),
    [
        (
            httpx2.Response(400, content=error_body("Please approve the key on Groww Cloud")),
            LoginStatus.NEEDS_APPROVAL,
            400,
            "Groww refused the login: Please approve the key on Groww Cloud",
        ),
        (
            httpx2.Response(
                403,
                content=json.dumps(
                    {
                        "header": None,
                        "error": {
                            "errorCode": "403",
                            "errorMessage": "Session approval required before generating token",
                        },
                        "response": None,
                    }
                ).encode(),
                headers=JSON,
            ),
            LoginStatus.NEEDS_APPROVAL,
            403,
            "Groww refused the login: Session approval required before generating token",
        ),
        (
            httpx2.Response(401, content=error_body("Invalid API key")),
            LoginStatus.REJECTED,
            401,
            "POST /v1/token/api/access was refused with HTTP 401: Invalid API key",
        ),
        (
            httpx2.Response(403, content=b"forbidden"),
            LoginStatus.REJECTED,
            403,
            "POST /v1/token/api/access was refused with HTTP 403",
        ),
        (
            httpx2.Response(503, content=b"down"),
            LoginStatus.UNCONFIRMED,
            503,
            "POST /v1/token/api/access answered HTTP 503",
        ),
        (
            httpx2.Response(200, content=b'{"active": true}', headers=JSON),
            LoginStatus.UNCONFIRMED,
            200,
            "POST /v1/token/api/access answered HTTP 200 without a token and its expiry (no token)",
        ),
    ],
)
def test_a_refused_login_says_why_in_its_connection_state(
    groww: FakeGroww,
    answer: httpx2.Response,
    status: LoginStatus,
    http_status: int,
    said: str,
) -> None:
    groww.login = lambda _: answer
    with pytest.raises(GrowwCallError) as raised:
        login(groww)
    assert (raised.value.status, raised.value.http_status) == (status, http_status)
    assert raised.value.detail == said


def test_a_timeout_leaves_the_login_unconfirmed(groww: FakeGroww) -> None:
    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("timed out", request=request)

    groww.login = slow
    with pytest.raises(GrowwCallError) as raised:
        login(groww)
    assert (raised.value.status, raised.value.http_status) == (LoginStatus.UNCONFIRMED, None)
    assert raised.value.detail.startswith("POST /v1/token/api/access could not reach Groww")


def test_a_refusal_that_echoes_a_token_is_redacted_once_scrubbed(groww: FakeGroww) -> None:
    groww.login = lambda _: httpx2.Response(400, content=error_body(f"bad key {API_KEY}"))
    with pytest.raises(GrowwCallError) as raised:
        login(groww)
    assert API_KEY not in scrub(raised.value.detail, [])


def test_a_cookie_from_the_login_never_reaches_groww(groww: FakeGroww) -> None:
    groww.login = lambda _: httpx2.Response(
        200,
        content=login_body(),
        headers={**JSON, "Set-Cookie": "__cf_bm=abc; path=/; domain=.groww.in; Secure"},
    )
    with open_client(httpx2.MockTransport(groww)) as client:
        read = client.holdings(client.login(CREDENTIALS, AT))

    assert groww.sent() == [("POST", LOGIN_URL), ("GET", HOLDINGS_URL)]
    assert all("cookie" not in request.headers for request in groww.requests)
    assert len(read.holdings) == 1


def test_holdings_are_read_with_the_access_token_as_sent(groww: FakeGroww) -> None:
    groww.holdings = lambda _: httpx2.Response(
        200,
        content=holdings_body(
            holding_row("INE000A01011", "ALPHA", 10.0, 101.25),
            holding_row("INF000B01022", "BETAGOLD", 3.0, 55.5),
        ),
        headers=JSON,
    )
    with open_client(httpx2.MockTransport(groww)) as client:
        read = client.holdings(client.login(CREDENTIALS, AT))

    assert groww.sent() == [("POST", LOGIN_URL), ("GET", HOLDINGS_URL)]
    assert groww.requests[1].headers["Authorization"] == f"Bearer {TOKEN}"
    assert read.holdings == (
        GrowwHolding("INE000A01011", "ALPHA", Decimal("10.0"), Decimal("101.25")),
        GrowwHolding("INF000B01022", "BETAGOLD", Decimal("3.0"), Decimal("55.5")),
    )


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"not json", "cannot read"),
        (json.dumps({"status": "FAILURE"}).encode(), "status is not SUCCESS"),
        (json.dumps({"status": "SUCCESS", "payload": {}}).encode(), "no holdings list"),
        (holdings_body(holding_row("US0000000001", "X", 1.0, 1.0)), "not an Indian ISIN"),
        (holdings_body(holding_row("INE000A01011", "ALPHA", -1.0, 1.0)), "not a quantity"),
        (
            holdings_body(
                holding_row("INE000A01011", "ALPHA", 1.0, 1.0),
                holding_row("INE000A01011", "ALPHA", 2.0, 1.0),
            ),
            "listed twice",
        ),
    ],
)
def test_holdings_it_cannot_read_leave_the_sync_unconfirmed(
    groww: FakeGroww, body: bytes, reason: str
) -> None:
    groww.holdings = lambda _: httpx2.Response(200, content=body, headers=JSON)
    with open_client(httpx2.MockTransport(groww)) as client:
        found = client.login(CREDENTIALS, AT)
        with pytest.raises(GrowwCallError, match=reason) as raised:
            client.holdings(found)
    assert raised.value.status is LoginStatus.UNCONFIRMED


@pytest.mark.parametrize(
    ("http_status", "status"), [(401, LoginStatus.REJECTED), (500, LoginStatus.UNCONFIRMED)]
)
def test_a_holdings_read_groww_refuses_maps_like_a_login(
    groww: FakeGroww, http_status: int, status: LoginStatus
) -> None:
    groww.holdings = lambda _: httpx2.Response(http_status, content=error_body("no"))
    with open_client(httpx2.MockTransport(groww)) as client:
        found = client.login(CREDENTIALS, AT)
        with pytest.raises(GrowwCallError) as raised:
            client.holdings(found)
    assert (raised.value.status, raised.value.http_status) == (status, http_status)
