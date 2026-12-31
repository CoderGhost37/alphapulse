"""The live plane's shape in Redis. The only module that names a Redis key or channel.

    alphapulse:live:quotes  hash     field = Symbol, value = Quote JSON; no expiry
    alphapulse:live:quotes  channel  one message per frame: {"snapshot": bool, "quotes": {...}}
    alphapulse:live:feed    string   FeedStatus JSON, expiring STATUS_TTL after its last write
    alphapulse:live:circuits  string  CircuitRead JSON, expiring CIRCUITS_TTL after its last write

The feed process is the only writer (`LiveWriter`). The api only reads: `LiveReader` for a
request, `listen` for the SSE relay. A missing status means no feed process is alive.
"""

import json
from collections.abc import AsyncIterator, Mapping, Set
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self

import anyio
from pydantic import AwareDatetime, BaseModel, Field
from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.asyncio.client import PubSub
from redis.exceptions import TimeoutError as RedisTimeoutError

from alphapulse.upstox.feed_wire import SegmentStatus

QUOTES = "alphapulse:live:quotes"
STATUS = "alphapulse:live:feed"
CIRCUITS = "alphapulse:live:circuits"
STATUS_TTL = timedelta(seconds=20)
CIRCUITS_TTL = timedelta(days=1)
SUBSCRIBE_TIMEOUT = timedelta(seconds=5)


@dataclass(frozen=True, order=True)
class Symbol:
    """A followed name in AlphaPulse's terms: a share or ETF by ISIN, an index by its
    `MarketIndex.code`. Never an Upstox instrument key.
    """

    kind: Literal["isin", "index"]
    code: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.code}"

    @classmethod
    def parse(cls, text: str) -> Self:
        match text.partition(":"):
            case ("isin" | "index") as kind, ":", code if code:
                return cls(kind, code)
        raise ValueError(f"not a symbol: {text!r}")


CircuitSide = Literal["upper", "lower"]


class Quote(BaseModel, frozen=True):
    price: Decimal
    previous_close: Decimal | None
    traded_at: AwareDatetime | None
    quantity: int | None = Field(description="Last traded quantity. None for an index.")
    circuit: CircuitSide | None = Field(
        None, description="The circuit limit the price is at. None when not at one or not known."
    )


class Band(BaseModel, frozen=True):
    lower: Decimal
    upper: Decimal


class CircuitRead(BaseModel, frozen=True):
    """What the feed knows of a day's circuit limits, and when it may next ask Upstox. Kept in
    Redis so that a restarted feed neither forgets the limits nor asks again too soon.
    """

    day: date
    next_at: AwareDatetime
    tries: int = Field(ge=0, description="Requests made this day, an upper bound after a loss.")
    # Every ISIN the last answered request named, so one Upstox has no limits for is not asked
    # for again and again.
    asked: frozenset[str] = frozenset()
    bands: dict[str, Band] = {}


class Idle(BaseModel, frozen=True):
    """Outside the feed window, by the market calendar."""

    phase: Literal["idle"] = "idle"
    next_at: AwareDatetime


class Connecting(BaseModel, frozen=True):
    phase: Literal["connecting"] = "connecting"


class Live(BaseModel, frozen=True):
    phase: Literal["live"] = "live"


class Backoff(BaseModel, frozen=True):
    phase: Literal["backoff"] = "backoff"
    retry_at: AwareDatetime
    detail: str


class Halted(BaseModel, frozen=True):
    """Retrying cannot help until Kushagra acts: the login is missing, unreadable, expired or
    refused. The feed reads the login file again at `retry_at`.
    """

    phase: Literal["halted"] = "halted"
    retry_at: AwareDatetime
    detail: str


Phase = Annotated[Idle | Connecting | Live | Backoff | Halted, Field(discriminator="phase")]


class FeedStatus(BaseModel, frozen=True):
    phase: Phase
    since: AwareDatetime
    written_at: AwareDatetime
    indices: int
    held: int
    watched: int
    today: int = Field(description="Stocks on Today that are not in held or watched.")
    left_out: int = Field(description="Names over the caps, not subscribed.")
    nse: SegmentStatus | None = Field(description="NSE_EQ in Upstox's latest market_info.")
    last_frame_at: AwareDatetime | None
    quotes_last_minute: int
    reconnects: int


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


class LiveWriter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    def write_quotes(self, quotes: Mapping[Symbol, Quote], snapshot: bool) -> None:
        """HSET and PUBLISH in one MULTI, so a subscriber never hears a quote it cannot read."""
        if not quotes:
            return
        message = {
            "snapshot": snapshot,
            "quotes": {str(s): q.model_dump(mode="json") for s, q in quotes.items()},
        }
        with self._redis.pipeline() as pipe:
            pipe.hset(QUOTES, mapping={str(s): q.model_dump_json() for s, q in quotes.items()})
            pipe.publish(QUOTES, json.dumps(message))
            pipe.execute()

    def keep_only(self, symbols: Set[Symbol]) -> None:
        keep = {str(s) for s in symbols}
        stale = [field for field in self._redis.hkeys(QUOTES) if _text(field) not in keep]
        if stale:
            self._redis.hdel(QUOTES, *stale)

    def write_status(self, status: FeedStatus) -> None:
        self._redis.set(STATUS, status.model_dump_json(), ex=STATUS_TTL)

    def write_circuits(self, read: CircuitRead) -> None:
        self._redis.set(CIRCUITS, read.model_dump_json(), ex=CIRCUITS_TTL)

    def clear_status(self) -> None:
        self._redis.delete(STATUS)


class LiveReader:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    def status(self) -> FeedStatus | None:
        raw = self._redis.get(STATUS)
        return None if raw is None else FeedStatus.model_validate_json(raw)

    def circuits(self) -> CircuitRead | None:
        raw = self._redis.get(CIRCUITS)
        return None if raw is None else CircuitRead.model_validate_json(raw)

    def quotes(self) -> dict[Symbol, Quote]:
        return {
            Symbol.parse(_text(field)): Quote.model_validate_json(value)
            for field, value in self._redis.hgetall(QUOTES).items()
        }


class _Frame(BaseModel, frozen=True):
    snapshot: bool
    quotes: dict[str, Quote]


class LiveListener:
    """The SSE relay's view of the live plane. Open one with `listen`."""

    def __init__(self, redis: AsyncRedis, pubsub: PubSub) -> None:
        self._redis = redis
        self._pubsub = pubsub

    async def status(self) -> FeedStatus | None:
        raw = await self._redis.get(STATUS)
        return None if raw is None else FeedStatus.model_validate_json(raw)

    async def quotes(self) -> dict[Symbol, Quote]:
        fields = await self._redis.hgetall(QUOTES)
        return {
            Symbol.parse(_text(field)): Quote.model_validate_json(value)
            for field, value in fields.items()
        }

    async def published(self, timeout: float) -> dict[Symbol, Quote]:
        """The quotes of the next frame published within `timeout` seconds, or none."""
        message = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=timeout)
        if message is None or message["type"] != "message":
            return {}
        frame = _Frame.model_validate_json(message["data"])
        return {Symbol.parse(text): quote for text, quote in frame.quotes.items()}


@asynccontextmanager
async def listen(redis: AsyncRedis) -> AsyncIterator[LiveListener]:
    """Subscribes before anything is read, so a quote published between reading the hash and
    hearing the channel is heard rather than lost.
    """
    pubsub = redis.pubsub()
    try:
        await pubsub.subscribe(QUOTES)
        # Only the confirmation proves the server sends what is published from now on.
        if await pubsub.get_message(timeout=SUBSCRIBE_TIMEOUT.total_seconds()) is None:
            raise RedisTimeoutError("no confirmation of SUBSCRIBE")
        yield LiveListener(redis, pubsub)
    finally:
        # Shielded: a stream usually ends by cancellation, which would otherwise interrupt the
        # close and leave the connection open.
        with anyio.CancelScope(shield=True):
            await pubsub.aclose()  # type: ignore[no-untyped-call]
