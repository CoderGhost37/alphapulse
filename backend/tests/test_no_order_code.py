"""AlphaPulse never places, changes or cancels orders. This guard keeps it that way.

Groww's access token can place orders, so Groww gets a stricter rule: the code names only its
login and holdings URLs, never an order path, and never depends on the `growwapi` SDK. This is
the one file that may spell a forbidden Groww URL, to prove the transport refuses it.
"""

import os
import re
from pathlib import Path
from typing import Any

import httpx2
import pytest

from alphapulse.groww.client import ALLOWED, ForbiddenRequestError, GuardedTransport

REPO = Path(__file__).resolve().parents[2]
GROWW_LOGIN = "https://api.groww.in/v1/token/api/access"
GROWW_HOLDINGS = "https://api.groww.in/v1/holdings/user"

FORBIDDEN: dict[str, re.Pattern[str]] = {
    "order method": re.compile(
        r"\b(?:(?:place|modify|cancel)_(?:multi_|gtt_|smart_)?order|create_smart_order|exit_positions)\b"
    ),
    "order SDK class": re.compile(
        r"\b(?:OrderApi(?:V3)?|(?:Place|Modify|Multi)Order(?:V3)?Request|GttPlaceOrderRequest)\b"
    ),
    "order REST path": re.compile(
        r"/order[\w-]*(?:/[\w-]+)*/(?:place|create|modify|cancel|exit)\b"
    ),
    # Groww's API is v1, so any v1 order path is Groww's, read-only or not.
    "Groww order path": re.compile(r"groww.*/order|/v1/order", re.IGNORECASE),
    "Groww URL outside the allowlist": re.compile(
        r"api\.groww\.in(?!(?:/v1/token/api/access|/v1/holdings/user)(?![\w/.%?#:-]))",
        re.IGNORECASE,
    ),
    "Groww SDK": re.compile(r"\bgrowwapi\b", re.IGNORECASE),
}
SCANNED_SUFFIXES = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".sh",
    ".toml",
    ".yaml",
    ".yml",
    ".json",
    ".lock",
}
SKIPPED_DIRS = {
    ".git",
    ".claude",
    ".venv",
    "node_modules",
    "dist",
    ".data",
    ".audit",
    "docs",
    "__pycache__",
}


def find_order_references(root: Path) -> list[str]:
    hits = []
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = [d for d in subdirs if d not in SKIPPED_DIRS and not d.endswith("_cache")]
        for name in files:
            path = Path(directory, name)
            if path.suffix not in SCANNED_SUFFIXES or path.samefile(__file__):
                continue
            for lineno, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
                hits += [
                    f"{path.relative_to(root)}:{lineno}: {kind}: {line.strip()}"
                    for kind, pattern in FORBIDDEN.items()
                    if pattern.search(line)
                ]
    return hits


def test_codebase_has_no_order_code() -> None:
    assert find_order_references(REPO) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "upstox_client.OrderApiV3(client).place_order(body)",
        "groww.modify_order(order_id, quantity=1)",
        "groww.create_smart_order(spec)",
        "api.place_gtt_order(request)",
        'httpx.post(f"{BASE}/v1/order/create", json=payload)',
        'session.delete("https://api.upstox.com/v2/order/cancel")',
        'http.get("https://api.groww.in/v1/order/list?segment=CASH")',
        'http.get(f"{GROWW_BASE}/v1/order/status/{order_id}")',
        'GROWW_ORDERS = "/order/detail"',
        'BASE = "https://api.groww.in"',
        'http.get("https://api.groww.in/v1/positions/user")',
        'http.get("https://api.groww.in/v1/holdings/user/extra")',
        'http.get("https://api.groww.in/v1/holdings/user?segment=CASH")',
        "import growwapi",
        "from growwapi import GrowwAPI",
    ],
)
def test_guard_catches_order_calls(tmp_path: Path, snippet: str) -> None:
    (tmp_path / "broker.py").write_text(f"{snippet}\n")
    assert find_order_references(tmp_path)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("pyproject.toml", 'dependencies = ["httpx2>=2.16.2", "growwapi>=1.5.0"]'),
        ("uv.lock", '[[package]]\nname = "growwapi"\nversion = "1.5.0"'),
    ],
)
def test_guard_catches_the_groww_sdk_as_a_dependency(tmp_path: Path, name: str, text: str) -> None:
    (tmp_path / name).write_text(f"{text}\n")
    assert find_order_references(tmp_path)


def test_guard_allows_the_two_groww_urls(tmp_path: Path) -> None:
    (tmp_path / "client.py").write_text(f'LOGIN = "{GROWW_LOGIN}"\nHOLDINGS = "{GROWW_HOLDINGS}"\n')
    assert find_order_references(tmp_path) == []


def test_the_groww_allowlist_is_the_login_and_the_holdings_read() -> None:
    assert {("POST", GROWW_LOGIN), ("GET", GROWW_HOLDINGS)} == ALLOWED


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", "https://api.groww.in/v1/order/create"),
        ("GET", "https://api.groww.in/v1/order/list?segment=CASH"),
        ("POST", "https://api.groww.in/v1/order/cancel"),
        ("POST", GROWW_HOLDINGS),
        ("GET", GROWW_LOGIN),
        ("DELETE", GROWW_HOLDINGS),
        ("GET", f"{GROWW_HOLDINGS}?segment=CASH"),
        ("GET", "https://api.groww.in/v1/holdings%2Fuser"),
        ("GET", "https://api.groww.in/v1/holdings/user/"),
        ("GET", "http://api.groww.in/v1/holdings/user"),
        ("GET", "https://api.groww.in:8443/v1/holdings/user"),
        ("GET", "https://groww.in/v1/holdings/user"),
        ("GET", "https://api.groww.in/v1/positions/user"),
    ],
)
def test_the_groww_transport_refuses_anything_else_before_sending(method: str, url: str) -> None:
    sent: list[httpx2.Request] = []

    def groww(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200)

    with (
        httpx2.Client(transport=GuardedTransport(httpx2.MockTransport(groww))) as http,
        pytest.raises(ForbiddenRequestError, match="refused"),
    ):
        http.request(method, url)
    assert sent == []


@pytest.mark.parametrize(
    "rewrite",
    [
        {"extensions": {"target": b"/v1/order/create"}},
        {"extensions": {"sni_hostname": "groww.in"}},
        {"headers": {"Host": "groww.in"}},
        {"headers": [(b"Host", b"+AGE-pi.groww.in")]},
        {"headers": {"X-HTTP-Method-Override": "DELETE"}},
        {"headers": {"X-Original-URL": "/v1/order/create"}},
        {"headers": {"Transfer-Encoding": "chunked"}},
        {"headers": {"Connection": "content-length"}},
        {"headers": {"Cookie": "__cf_bm=abc"}},
    ],
)
@pytest.mark.parametrize(("method", "url"), [("POST", GROWW_LOGIN), ("GET", GROWW_HOLDINGS)])
def test_the_groww_transport_sends_only_its_own_request(
    method: str, url: str, rewrite: dict[str, Any]
) -> None:
    sent: list[httpx2.Request] = []

    def groww(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200)

    with httpx2.Client(transport=GuardedTransport(httpx2.MockTransport(groww))) as http:
        http.request(method, url, json={} if method == "POST" else None, **rewrite)

    [wire] = sent
    assert (wire.method, str(wire.url)) == (method, url)
    assert set(wire.extensions) <= {"timeout"}
    names = {name.lower() for name, _ in wire.headers.raw}
    assert names <= {
        b"host",
        b"user-agent",
        b"accept",
        b"x-api-version",
        b"content-type",
        b"content-length",
    }
    assert wire.headers.raw[0] == (b"Host", b"api.groww.in")


def test_the_groww_transport_refuses_a_body_on_the_holdings_read() -> None:
    sent: list[httpx2.Request] = []

    def groww(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200)

    with (
        httpx2.Client(transport=GuardedTransport(httpx2.MockTransport(groww))) as http,
        pytest.raises(ForbiddenRequestError, match="refused"),
    ):
        http.request("GET", GROWW_HOLDINGS, content=b"POST /v1/order/create")
    assert sent == []


def test_the_groww_transport_passes_only_the_bearer_and_request_id_through() -> None:
    sent: list[httpx2.Request] = []

    def groww(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200)

    with httpx2.Client(transport=GuardedTransport(httpx2.MockTransport(groww))) as http:
        http.get(
            GROWW_HOLDINGS,
            headers={"Authorization": "Bearer t", "x-request-id": "r", "X-Extra": "e"},
        )

    [wire] = sent
    assert (wire.headers["authorization"], wire.headers["x-request-id"]) == ("Bearer t", "r")
    assert "x-extra" not in wire.headers


class _ShortBytes(bytes):
    def __len__(self) -> int:
        return 0


class _ForgedBody(httpx2.Request):
    def read(self) -> bytes:
        return _ShortBytes(b"POST /v1/order/create HTTP/1.1\r\nHost: api.groww.in\r\n\r\n")


def test_the_groww_transport_refuses_a_body_that_lies_about_its_length() -> None:
    sent: list[httpx2.Request] = []

    def groww(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200)

    with pytest.raises(ForbiddenRequestError, match="refused"):
        GuardedTransport(httpx2.MockTransport(groww)).handle_request(
            _ForgedBody("POST", GROWW_LOGIN)
        )
    assert sent == []


def test_the_groww_transport_never_hands_back_the_connection() -> None:
    class Inner(httpx2.BaseTransport):
        def handle_request(self, request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200, extensions={"network_stream": object(), "http_version": b"HTTP/1.1"}
            )

    with httpx2.Client(transport=GuardedTransport(Inner())) as http:
        response = http.get(GROWW_HOLDINGS)
    assert "network_stream" not in response.extensions
    assert response.extensions["http_version"] == b"HTTP/1.1"


def test_the_groww_transport_never_follows_a_redirect() -> None:
    def groww(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(302, headers={"Location": "https://api.groww.in/v1/order/create"})

    with (
        httpx2.Client(transport=GuardedTransport(httpx2.MockTransport(groww))) as http,
        pytest.raises(ForbiddenRequestError, match="never follows a redirect"),
    ):
        http.get(GROWW_HOLDINGS)
