"""One Upstox v3 market data WebSocket. Read only: supports subscriptions and mode changes only.

Upstox answers the handshake on api.upstox.com with a redirect to its feeder host, whose URL
carries a one-time code and needs no header (observed 21 Nov 2026). `websockets` drops the
Authorization header when it follows a redirect to another origin, so the bearer goes to the
first hop only.
"""

import json
import logging
import uuid
from collections.abc import Collection
from typing import Literal

from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus
from websockets.sync.client import ClientConnection, connect

from alphapulse.upstox.errors import UpstoxError, UpstoxLoginRejectedError
from alphapulse.upstox.feed_wire import FeedFrame, FeedFrameError, decode
from alphapulse.upstox.login import AnalyticsLogin

log = logging.getLogger(__name__)

FEED_URL = "wss://api.upstox.com/v3/feed/market-data-feed"


class FeedDroppedError(UpstoxError):
    """The socket could not open, closed, or sent a frame that cannot be read."""


class MarketFeed:
    def __init__(self, connection: ClientConnection) -> None:
        self._connection = connection

    def subscribe(self, keys: Collection[str]) -> None:
        self._send("sub", keys)

    def unsubscribe(self, keys: Collection[str]) -> None:
        self._send("unsub", keys)

    def set_full(self, keys: Collection[str], *, enabled: bool) -> None:
        self._send("change_mode", keys, mode="full" if enabled else "ltpc")

    def _send(
        self, method: str, keys: Collection[str], *, mode: Literal["ltpc", "full"] = "ltpc"
    ) -> None:
        request = {
            "guid": uuid.uuid4().hex,
            "method": method,
            "data": {"mode": mode, "instrumentKeys": sorted(keys)},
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
        connection = connect(
            url,
            additional_headers={"Authorization": login.bearer()},
            proxy=None,
            open_timeout=timeout,
            legacy=True,
        )
    except InvalidStatus as error:
        status = error.response.status_code
        if status in (401, 403):
            raise UpstoxLoginRejectedError(
                f"Upstox refused the feed login: HTTP {status}"
            ) from error
        raise FeedDroppedError(f"Upstox answered the feed with HTTP {status}") from error
    except (OSError, InvalidHandshake) as error:
        raise FeedDroppedError(f"the feed could not open: {type(error).__name__}") from error
    return MarketFeed(connection)
