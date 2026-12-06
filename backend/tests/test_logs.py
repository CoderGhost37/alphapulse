import logging
import re
from collections.abc import Callable

import pytest

from alphapulse.auth import COOKIE_NAME
from alphapulse.logs import setup_logging

SECRET = "s3cr3t-Val_9"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyIn0.c2lnbmF0dXJlLWJ5dGVz"  # gitleaks:allow
OPENAI_KEY = "sk-proj-fake-openai-key-for-tests"  # gitleaks:allow
TELEGRAM_TOKEN = "123456789:AAfake-telegram_bot-token-for-tests0000"  # gitleaks:allow

log = logging.getLogger("alphapulse.test")


def _raise_and_log() -> None:
    try:
        raise ValueError(f"login failed password={SECRET}")
    except ValueError:
        log.exception("groww login failed")


# (case, secret that must vanish, text around it that must survive, call that logs it)
CASES: list[tuple[str, str, str, Callable[[], None]]] = [
    (
        "authorization header in message",
        SECRET,
        "upstox request",
        lambda: log.info("upstox request Authorization: Bearer %s", SECRET),
    ),
    (
        "headers dict passed as an arg",
        SECRET,
        "headers",
        lambda: log.info("headers %s", {"Authorization": f"Basic {SECRET}", "Accept": "json"}),
    ),
    ("bare bearer token", SECRET, "sending", lambda: log.info("sending Bearer %s", SECRET)),
    ("jwt anywhere", JWT, "minted", lambda: log.info("minted %s for upstox", JWT)),
    (
        "groww access token in its login answer",
        JWT,
        '"expiry": "2026-11-22T06:00:00"',
        lambda: log.info(
            'groww login {"token": "%s", "expiry": "2026-11-22T06:00:00", "active": true}', JWT
        ),
    ),
    (
        "openai key anywhere",
        OPENAI_KEY,
        "extraction",
        lambda: log.info("extraction key %s was refused", OPENAI_KEY),
    ),
    (
        "token in a query string",
        SECRET,
        "&symbol=NSE_EQ",
        lambda: log.info("GET /v3/quote?access_token=%s&symbol=NSE_EQ", SECRET),
    ),
    (
        "quoted value in a json body",
        SECRET,
        '"status": "success"',
        lambda: log.info('response {"refresh_token": "%s two words", "status": "success"}', SECRET),
    ),
    (
        "fred api key in a url",
        SECRET,
        "fred/series/observations",
        lambda: log.info(
            "GET https://api.stlouisfed.org/fred/series/observations?series_id=DGS10&api_key=%s",
            SECRET,
        ),
    ),
    ("totp code", "492039", "groww login", lambda: log.info("groww login totp code %s", "492039")),
    (
        "telegram bot token in a logged url",
        TELEGRAM_TOKEN,
        "/sendMessage",
        lambda: log.info(
            'HTTP Request: POST https://api.telegram.org/bot%s/sendMessage "HTTP/1.1 200 OK"',
            TELEGRAM_TOKEN,
        ),
    ),
    (
        "totp secret uri",
        SECRET,
        "enrolling",
        lambda: log.info("enrolling otpauth://totp/Groww:me?secret=%s&issuer=Groww", SECRET),
    ),
    (
        "api key extra",
        SECRET,
        "upstox call",
        lambda: log.info("upstox call", extra={"api_key": SECRET}),
    ),
    (
        "nested header extra",
        SECRET,
        '"Accept": "json"',
        lambda: log.info(
            "outbound",
            extra={"request": {"headers": {"Authorization": f"Bearer {SECRET}", "Accept": "json"}}},
        ),
    ),
    (
        "password extra",
        SECRET,
        "connecting",
        lambda: log.info("connecting", extra={"db_password": SECRET}),
    ),
    ("exception traceback", SECRET, "groww login failed", _raise_and_log),
    (
        "session cookie in a cookie dict",
        SECRET,
        "cookies",
        lambda: log.info("cookies %s", {COOKIE_NAME: SECRET, "theme": "dark"}),
    ),
    (
        "session cookie in a header line",
        SECRET,
        "Path=/",
        lambda: log.info("sent %s=%s; Path=/; HttpOnly", COOKIE_NAME, SECRET),
    ),
    (
        "pan in a message and an extra",
        "ABCPE1234F",
        "folio 12345678 INF209K01VA2",
        lambda: log.info(
            "folio %s INF209K01VA2 holder ABCPE1234F", "12345678", extra={"pan": "ABCPE1234F"}
        ),
    ),
    (
        "session cookie extra",
        SECRET,
        "login",
        lambda: log.info("login", extra={COOKIE_NAME: SECRET}),
    ),
]


def emitted(capsys: pytest.CaptureFixture[str], emit: Callable[[], None]) -> str:
    setup_logging("DEBUG")
    emit()
    return capsys.readouterr().err


@pytest.mark.parametrize(
    ("secret", "context", "emit"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_secrets_are_redacted(
    capsys: pytest.CaptureFixture[str], secret: str, context: str, emit: Callable[[], None]
) -> None:
    output = emitted(capsys, emit)
    assert secret not in output
    assert "[REDACTED]" in output
    assert context in output


def test_ordinary_values_are_kept(capsys: pytest.CaptureFixture[str]) -> None:
    output = emitted(
        capsys,
        lambda: log.info(
            "INFY last %s qty %d", "1523.45", 120, extra={"symbol": "INFY", "value": 182814}
        ),
    )
    assert "INFY last 1523.45 qty 120" in output
    assert 'symbol="INFY" value=182814' in output
    assert "[REDACTED]" not in output


def test_timestamps_are_ist(capsys: pytest.CaptureFixture[str]) -> None:
    output = emitted(capsys, lambda: log.info("hello"))
    assert re.match(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+05:30 INFO alphapulse.test: hello", output
    )
