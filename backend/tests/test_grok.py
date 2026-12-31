"""The Grok Bot webhook: what it signs and sends, how it retries, and what it never says."""

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import httpx2
import pytest
from pydantic import ValidationError

from alphapulse.grok import BACKOFF_SECONDS, GrokError, Post, Webhook, open_grok, read_webhook
from alphapulse.settings import Settings

URL = "https://grok.example/hooks/routine-key-0123456789"
SECRET = "s" * 40
NOW = datetime(2026, 12, 31, 5, 0, tzinfo=UTC)
WEBHOOK = Webhook(URL, SECRET.encode())


class FakeRoutine:
    def __init__(self, *answers: httpx2.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if self.answers else httpx2.Response(204)
        if isinstance(answer, Exception):
            raise answer
        return answer


def send(routine: FakeRoutine, sleeps: list[float] | None = None) -> None:
    pauses = [] if sleeps is None else sleeps
    with open_grok(WEBHOOK, lambda: NOW, httpx2.MockTransport(routine), pauses.append) as bot:
        bot.send(lambda: Post({"alerts": [{"money_needed": "51234.50"}]}, "alert-7"))


def test_the_routine_can_check_the_signature_over_the_timestamp_and_body() -> None:
    routine = FakeRoutine()
    send(routine)

    (request,) = routine.requests
    stamp = request.headers["X-AlphaPulse-Timestamp"]
    expected = hmac.new(SECRET.encode(), f"{stamp}.".encode() + request.content, hashlib.sha256)
    assert request.headers["X-Signature"] == f"sha256={expected.hexdigest()}"
    assert stamp == str(int(NOW.timestamp()))
    assert request.headers["X-AlphaPulse-Delivery"] == "alert-7"
    assert json.loads(request.content) == {"alerts": [{"money_needed": "51234.50"}]}


def test_a_busy_or_failing_routine_is_tried_again_after_each_pause() -> None:
    routine = FakeRoutine(httpx2.Response(503), httpx2.ConnectError("down"), httpx2.Response(200))
    sleeps: list[float] = []
    send(routine, sleeps)
    assert (len(routine.requests), sleeps) == (3, list(BACKOFF_SECONDS))


def test_a_refusal_is_not_tried_again_and_says_only_the_status() -> None:
    routine = FakeRoutine(httpx2.Response(401, text=f"bad key for {URL}"))
    with pytest.raises(GrokError) as raised:
        send(routine)
    assert (str(raised.value), len(routine.requests)) == ("Grok Bot answered HTTP 401", 1)


def test_an_unreachable_routine_never_quotes_the_url() -> None:
    routine = FakeRoutine(*[httpx2.ConnectError(f"cannot reach {URL}")] * 3)
    with pytest.raises(GrokError) as raised:
        send(routine)
    assert URL not in str(raised.value)
    assert str(raised.value) == "Grok Bot could not be reached: ConnectError"


@pytest.mark.parametrize(
    "url",
    [
        URL,
        "https://GROK.example:443/hooks/routine-key-0123456789",
        "https://grok.example/a b/routine-key-0123456789",
    ],
)
def test_no_log_line_of_a_send_holds_the_key_in_the_url_or_the_secret(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, url: str
) -> None:
    settings = Settings(grok_webhook_url=url, grok_webhook_secret_file=secret_file(tmp_path))
    webhook = read_webhook(settings)
    assert webhook is not None
    caplog.set_level(logging.DEBUG)
    with open_grok(webhook, lambda: NOW, httpx2.MockTransport(FakeRoutine())) as bot:
        bot.send(lambda: Post({"alerts": []}, "digest-1"))
    other = Webhook("https://other.example/hook", SECRET.encode())
    with open_grok(other, lambda: NOW, httpx2.MockTransport(FakeRoutine())) as bot:
        bot.send(lambda: Post({"alerts": []}, "digest-2"))
    lines = [record.getMessage() for record in caplog.records]
    # The request line of a URL never read as the webhook shows the logger was listening.
    assert any("other.example" in line for line in lines)
    assert not any("routine-key" in line or SECRET in line for line in lines)


class Redirecting(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(302)
        self.send_header("Location", f"/login?next={self.path}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


def test_a_redirect_that_quotes_the_url_puts_no_key_in_a_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    with HTTPServer(("127.0.0.1", 0), Redirecting) as server:
        Thread(target=server.handle_request, daemon=True).start()
        # `read_webhook` hides the host from httpx2's own line; here only httpcore2 is tested.
        hook = Webhook(f"http://127.0.0.1:{server.server_port}/routine-key", SECRET.encode())
        with (
            pytest.raises(GrokError, match="HTTP 302"),
            open_grok(hook, lambda: NOW) as bot,
        ):
            bot.send(lambda: Post({"alerts": []}, "digest-1"))
    core = [r.getMessage() for r in caplog.records if r.name.startswith("httpcore2")]
    assert not any("routine-key" in line for line in core)


def test_a_settings_error_or_repr_never_quotes_the_webhook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GROK_WEBHOOK_URL", URL)
    assert URL not in repr(Settings())
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(ValidationError, match="database_url") as raised:
        Settings()
    assert "routine-key" not in str(raised.value)


def secret_file(tmp_path: Path, text: str = SECRET) -> Path:
    path = tmp_path / "grok_webhook_secret"
    path.write_text(f"{text}\n")
    return path


def test_the_channel_is_off_while_either_setting_is_unset(tmp_path: Path) -> None:
    assert read_webhook(Settings()) is None
    assert read_webhook(Settings(grok_webhook_url=URL)) is None
    assert read_webhook(Settings(grok_webhook_secret_file=secret_file(tmp_path))) is None
    # As `worker.env.example` and Compose leave it: a secret's path and a blank URL.
    blank = Settings(grok_webhook_url="", grok_webhook_secret_file=tmp_path / "none")
    assert read_webhook(blank) is None


@pytest.mark.parametrize(
    "url", ["http://grok.example/hook", "grok.example/hook", "https://grok.example:abc/hook"]
)
def test_only_an_https_webhook_is_used(tmp_path: Path, url: str) -> None:
    settings = Settings(grok_webhook_url=url, grok_webhook_secret_file=secret_file(tmp_path))
    with pytest.raises(GrokError, match="https"):
        read_webhook(settings)


def test_a_short_or_missing_secret_is_refused_without_quoting_it(tmp_path: Path) -> None:
    short = Settings(grok_webhook_url=URL, grok_webhook_secret_file=secret_file(tmp_path, "abc"))
    with pytest.raises(GrokError, match="at least 32") as raised:
        read_webhook(short)
    assert "abc" not in str(raised.value).replace(str(tmp_path), "")
    missing = Settings(grok_webhook_url=URL, grok_webhook_secret_file=tmp_path / "none")
    with pytest.raises(GrokError, match="There is no file"):
        read_webhook(missing)


def test_the_webhook_does_not_print_its_url_or_secret(tmp_path: Path) -> None:
    settings = Settings(grok_webhook_url=URL, grok_webhook_secret_file=secret_file(tmp_path))
    webhook = read_webhook(settings)
    assert webhook is not None and webhook.secret == SECRET.encode()
    assert URL not in repr(webhook) and SECRET not in repr(webhook)
