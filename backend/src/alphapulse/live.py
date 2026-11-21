"""The live plane's shape in Redis. The only module that names a Redis key or channel.

    alphapulse:live:quotes  hash     field = Symbol, value = Quote JSON; no expiry
    alphapulse:live:quotes  channel  one message per frame: {"snapshot": bool, "quotes": {...}}
    alphapulse:live:feed    string   FeedStatus JSON, expiring STATUS_TTL after its last write

The feed process is the only writer (`LiveWriter`). The api, and later the SSE relay and tick
rules, only read (`LiveReader`). A missing status means no feed process is alive.
"""

import json
from collections.abc import Mapping, Set
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, Field
from redis import Redis

from alphapulse.upstox.feed_wire import SegmentStatus

QUOTES = "alphapulse:live:quotes"
STATUS = "alphapulse:live:feed"
STATUS_TTL = timedelta(seconds=20)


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


class Quote(BaseModel, frozen=True):
    price: Decimal
    previous_close: Decimal | None
    traded_at: AwareDatetime | None
    quantity: int | None = Field(description="Last traded quantity. None for an index.")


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
    left_out: int = Field(description="Held or watched names over the cap, not subscribed.")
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

    def clear_status(self) -> None:
        self._redis.delete(STATUS)


class LiveReader:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    def status(self) -> FeedStatus | None:
        raw = self._redis.get(STATUS)
        return None if raw is None else FeedStatus.model_validate_json(raw)

    def quotes(self) -> dict[Symbol, Quote]:
        return {
            Symbol.parse(_text(field)): Quote.model_validate_json(value)
            for field, value in self._redis.hgetall(QUOTES).items()
        }
