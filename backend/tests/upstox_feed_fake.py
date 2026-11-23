"""A stand-in for Upstox's market data feed on two loopback ports. The first answers the
handshake with a redirect to the second, another origin as Upstox's feeder host is. The second
sends market_info and answers each `sub` with a snapshot of the keys just subscribed.
"""

import json
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from http import HTTPStatus
from typing import Any

from upstox_feed_frames import LIVE_KIND, MARKET_INFO, SNAPSHOT_KIND, Tick, frame
from websockets.datastructures import Headers
from websockets.http11 import Request, Response
from websockets.sync.server import Server, ServerConnection, serve

FIRST_PATH = "/v3/feed/market-data-feed"
FEEDER_PATH = "/market-data-feeder/v3/session?requestId=r1&code=one-time"


class FakeUpstox:
    def __init__(self) -> None:
        self.prices: dict[str, Tick] = {}
        self.market_info = MARKET_INFO
        self.handshakes: list[tuple[str, Headers]] = []
        self.requests: list[dict[str, Any]] = []
        self.subscribed: set[str] = set()
        self.refuse_with: int | None = None
        self.snapshots = True
        self.closed = 0
        self._connection: ServerConnection | None = None
        self._server: Server | None = None
        self._feeder: Server | None = None

    @property
    def url(self) -> str:
        assert self._server is not None
        host, port = self._server.socket.getsockname()
        return f"ws://{host}:{port}{FIRST_PATH}"

    @property
    def connections(self) -> int:
        return sum(1 for path, _ in self.handshakes if path != FIRST_PATH)

    def push(self, ticks: Mapping[str, Tick]) -> None:
        self.push_frame(frame(LIVE_KIND, ticks))

    def push_frame(self, payload: bytes) -> None:
        assert self._connection is not None
        self._connection.send(payload)

    def drop(self) -> None:
        assert self._connection is not None
        self._connection.close()

    def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        self.handshakes.append((request.path, request.headers))
        if request.path != FIRST_PATH:
            return None
        if self.refuse_with is not None:
            return connection.respond(HTTPStatus(self.refuse_with), "refused\n")
        response = connection.respond(HTTPStatus.FOUND, "")
        assert self._feeder is not None
        host, port = self._feeder.socket.getsockname()
        response.headers["Location"] = f"ws://{host}:{port}{FEEDER_PATH}"
        return response

    def _handle(self, connection: ServerConnection) -> None:
        self._connection = connection
        self.subscribed = set()
        try:
            connection.send(self.market_info)
            for message in connection:
                request = json.loads(message)
                self.requests.append(request)
                keys = request["data"]["instrumentKeys"]
                if request["method"] == "unsub":
                    self.subscribed -= set(keys)
                    continue
                if request["method"] == "change_mode":
                    continue
                self.subscribed |= set(keys)
                if self.snapshots:
                    known = {key: self.prices[key] for key in keys if key in self.prices}
                    connection.send(frame(SNAPSHOT_KIND, known))
        finally:
            self.closed += 1

    @contextmanager
    def running(self) -> Iterator["FakeUpstox"]:
        with (
            serve(self._handle, "127.0.0.1", 0, process_request=self._process_request) as server,
            serve(self._handle, "127.0.0.1", 0, process_request=self._process_request) as feeder,
        ):
            self._server, self._feeder = server, feeder
            threads = [
                threading.Thread(target=s.serve_forever, daemon=True) for s in (server, feeder)
            ]
            for thread in threads:
                thread.start()
            try:
                yield self
            finally:
                for s, thread in zip((server, feeder), threads, strict=True):
                    s.shutdown()
                    thread.join(5)
