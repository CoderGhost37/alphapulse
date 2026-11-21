"""One Upstox v3 market data WebSocket. Read only: the only messages sent are sub and unsub.

Upstox answers the handshake on api.upstox.com with a redirect to its feeder host, whose URL
carries a one-time code and needs no header (observed 21 Nov 2026). The redirect is followed here
rather than by `websockets`, so the bearer goes to the first hop only, wherever the redirect
points, and only to a host Upstox owns.
"""

import json
import logging
import uuid
from collections.abc import Collection
from urllib.parse import urljoin, urlsplit

from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus
from websockets.sync.client import ClientConnection, reconnect

from alphapulse.upstox.errors import UpstoxError, UpstoxLoginRejectedError
from alphapulse.upstox.feed_wire import FeedFrame, FeedFrameError, decode
from alphapulse.upstox.login import AnalyticsLogin

log = logging.getLogger(__name__)

FEED_URL = "wss://api.upstox.com/v3/feed/market-data-feed"
UPSTOX_DOMAIN = ".upstox.com"
REDIRECTS = frozenset({301, 302, 303, 307, 308})


class FeedDroppedError(UpstoxError):
    """The socket could not open, closed, or sent a frame that cannot be read."""


class _NoRedirects(reconnect):
    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


def _connect(url: str, headers: dict[str, str] | None, timeout: float) -> ClientConnection:
    connection = _NoRedirects(
        url, additional_headers=headers, proxy=None, open_timeout=timeout
    ).connect()
    # MarketFeed closes it; websockets warns about a connection not opened in a `with`.
    connection.pending_legacy_warning = False
    return connection


def _redirect_target(url: str, location: str) -> str:
    first, target = urlsplit(url), urlsplit(urljoin(url, location))
    host = target.hostname or ""
    if target.scheme != first.scheme or not (
        host == first.hostname or host.endswith(UPSTOX_DOMAIN)
    ):
        raise FeedDroppedError(f"Upstox redirected the feed to {target.scheme}://{host}")
    return target.geturl()


class MarketFeed:
    def __init__(self, connection: ClientConnection) -> None:
        self._connection = connection

    def subscribe(self, keys: Collection[str]) -> None:
        self._send("sub", keys)

    def unsubscribe(self, keys: Collection[str]) -> None:
        self._send("unsub", keys)

    def _send(self, method: str, keys: Collection[str]) -> None:
        request = {
            "guid": uuid.uuid4().hex,
            "method": method,
            "data": {"mode": "ltpc", "instrumentKeys": sorted(keys)},
        }
        try:
            self._connection.send(json.dumps(request).encode())
        except ConnectionClosed as error:
            raise FeedDroppedError("the feed closed") from error

    def read(self, timeout: float) -> FeedFrame | None:
        """The next frame, or None when none came within `timeout` seconds."""
        try:
            message = self._connection.recv(timeout)
        except TimeoutError:
            return None
        except ConnectionClosed as error:
            raise FeedDroppedError("the feed closed") from error
        if isinstance(message, str):
            log.warning("feed sent a text frame", extra={"length": len(message)})
            return None
        try:
            return decode(message)
        except FeedFrameError as error:
            raise FeedDroppedError(f"the feed sent an unreadable frame: {error}") from error

    def close(self) -> None:
        self._connection.close()


def open_feed(login: AnalyticsLogin, url: str = FEED_URL, timeout: float = 10) -> MarketFeed:
    """Raises UpstoxLoginRejectedError when Upstox refuses the login, else FeedDroppedError."""
    try:
        try:
            return MarketFeed(_connect(url, {"Authorization": login.bearer()}, timeout))
        except InvalidStatus as error:
            status = error.response.status_code
            if status in (401, 403):
                raise UpstoxLoginRejectedError(
                    f"Upstox refused the feed login: HTTP {status}"
                ) from error
            location = error.response.headers.get("Location")
            if status not in REDIRECTS or not location:
                raise FeedDroppedError(f"Upstox answered the feed with HTTP {status}") from error
        return MarketFeed(_connect(_redirect_target(url, location), None, timeout))
    except InvalidStatus as error:
        raise FeedDroppedError(
            f"Upstox answered the feed with HTTP {error.response.status_code}"
        ) from error
    except (OSError, InvalidHandshake) as error:
        raise FeedDroppedError(f"the feed could not open: {type(error).__name__}") from error
