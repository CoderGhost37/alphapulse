"""Grok Bot, send only: a signed JSON POST to Kushagra's Grok Bot routine's webhook.

Each POST carries `X-AlphaPulse-Timestamp` (Unix seconds), `X-AlphaPulse-Delivery` (the same id
on every retry of one delivery) and `X-Signature: sha256=<hex>`, the HMAC-SHA256 of
`<timestamp>.<body>` under the shared secret. `docs/DEPLOYMENT.md` has the payload and how the
routine checks it. Nothing here logs or stores the URL, the secret or the body: an error says
only the kind of failure and the HTTP status.
"""

import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx2

from alphapulse.settings import Settings

TIMEOUT_SECONDS = 10.0
# The pauses between the tries of one delivery. A delivery that fails them all goes again on
# the job's next run.
BACKOFF_SECONDS = (1.0, 4.0)
SIGNATURE = "X-Signature"
TIMESTAMP = "X-AlphaPulse-Timestamp"
DELIVERY = "X-AlphaPulse-Delivery"
# The shortest secret worth signing with: 32 bytes of hex or base64 are longer.
SECRET_LENGTH = 32


class _HideWebhook(logging.Filter):
    """Drops every httpx2 line that names the webhook's host, since the URL may carry the
    routine's key. By host, because httpx2 logs the URL as it normalises it.
    """

    def __init__(self) -> None:
        super().__init__()
        self.hosts: set[str] = set()

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage().lower()
        return not any(host in message for host in self.hosts)


_HIDE = _HideWebhook()
logging.getLogger("httpx2").addFilter(_HIDE)
# At DEBUG httpcore2 writes every answer's headers, and a redirect's Location can quote the URL.
logging.getLogger("httpcore2").setLevel(logging.INFO)


class GrokError(Exception):
    """Why a delivery failed, in words safe to store: never the URL, the secret or the body.
    `refused` when the routine refused this body, so another may still be taken.
    """

    def __init__(self, reason: str, *, refused: bool = False) -> None:
        super().__init__(reason)
        self.refused = refused


@dataclass(frozen=True)
class Post:
    payload: Mapping[str, Any] = field(repr=False)
    # The same on every retry of the same alerts, so the routine can drop a repeat.
    delivery: str


@dataclass(frozen=True)
class Webhook:
    url: str = field(repr=False)
    secret: bytes = field(repr=False)


def read_webhook(settings: Settings) -> Webhook | None:
    """The webhook, or None when the channel is off: either setting is unset. Raises GrokError
    when the URL is not a usable HTTPS address or the secret file cannot be used.
    """
    url, path = settings.grok_webhook_url, settings.grok_webhook_secret_file
    if url is None or path is None:
        return None
    try:
        parsed = httpx2.URL(url.strip())
    except httpx2.InvalidURL:
        parsed = httpx2.URL("")
    if parsed.scheme != "https" or not parsed.host:
        raise GrokError("GROK_WEBHOOK_URL must be an https:// address.")
    try:
        secret = path.read_text().strip()
    except FileNotFoundError:
        raise GrokError(f"There is no file at {path}.") from None
    except (OSError, UnicodeDecodeError) as error:
        reason = error.strerror if isinstance(error, OSError) else "it is not UTF-8 text"
        raise GrokError(f"{path} cannot be read: {reason}.") from None
    if len(secret) < SECRET_LENGTH:
        raise GrokError(f"{path} must hold a secret of at least {SECRET_LENGTH} characters.")
    _HIDE.hosts.update({parsed.host.lower(), parsed.raw_host.decode().lower()})
    return Webhook(url.strip(), secret.encode())


def signature(secret: bytes, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def body(payload: Mapping[str, Any]) -> bytes:
    """The exact bytes signed and sent: compact JSON, keys in order, UTF-8."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


# The answers that are about the body sent, not the channel.
BODY_REFUSED = frozenset({400, 413, 422})


def _retryable(status: int) -> bool:
    return status == 429 or status >= 500


class Grok:
    def __init__(
        self,
        http: httpx2.Client,
        webhook: Webhook,
        clock: Callable[[], datetime],
        sleep: Callable[[float], None],
    ) -> None:
        self._http = http
        self._webhook = webhook
        self._clock = clock
        self._sleep = sleep

    def send(self, read: Callable[[], Post | None]) -> None:
        """POSTs what `read` gives, signed, trying again after each pause of `BACKOFF_SECONDS`
        while the routine cannot be reached, answers 429 or a server error. `read` is called
        before every try, so what is no longer wanted there by then is not sent; None stops.
        Raises GrokError unless the routine answers 2xx.
        """
        reason, refused = "Nothing left to send", False
        for pause in (0.0, *BACKOFF_SECONDS):
            if pause:
                self._sleep(pause)
            post = read()
            if post is None:
                break
            data = body(post.payload)
            # Signed again each try, so a retry is not refused as a replay of an old timestamp.
            stamp = str(int(self._clock().timestamp()))
            headers = {
                "Content-Type": "application/json",
                TIMESTAMP: stamp,
                DELIVERY: post.delivery,
                SIGNATURE: signature(self._webhook.secret, stamp, data),
            }
            try:
                response = self._http.post(self._webhook.url, content=data, headers=headers)
            except httpx2.HTTPError as error:
                # The error's own words can quote the URL, which may hold the routine's key.
                reason = f"Grok Bot could not be reached: {type(error).__name__}"
                continue
            if 200 <= response.status_code < 300:
                return
            reason = f"Grok Bot answered HTTP {response.status_code}"
            refused = response.status_code in BODY_REFUSED
            if not _retryable(response.status_code):
                break
        raise GrokError(reason, refused=refused)


@contextmanager
def open_grok(
    webhook: Webhook,
    clock: Callable[[], datetime],
    transport: httpx2.BaseTransport | None = None,
    sleep: Callable[[float], None] | None = None,
) -> Iterator[Grok]:
    with httpx2.Client(
        transport=transport, timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as http:
        yield Grok(http, webhook, clock, time.sleep if sleep is None else sleep)
