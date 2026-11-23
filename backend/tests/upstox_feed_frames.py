"""Builds Upstox v3 market data frames for tests, in the wire format of the two frames captured
from Upstox on 21 Nov 2026 (`fixtures/upstox/feed/`).
"""

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "upstox" / "feed"
MARKET_INFO = (FIXTURES / "market_info.bin").read_bytes()
SNAPSHOT = (FIXTURES / "snapshot.bin").read_bytes()

SNAPSHOT_KIND, LIVE_KIND, MARKET_INFO_KIND = 0, 1, 2


@dataclass(frozen=True)
class Tick:
    price: float
    traded_ms: int = 1_795_170_600_000
    quantity: int = 0
    previous_close: float = 0.0


def varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def varint_field(number: int, value: int) -> bytes:
    return varint(number << 3) + varint(value)


def double_field(number: int, value: float) -> bytes:
    return varint(number << 3 | 1) + struct.pack("<d", value)


def bytes_field(number: int, value: bytes) -> bytes:
    return varint(number << 3 | 2) + varint(len(value)) + value


def ltpc(tick: Tick) -> bytes:
    out = double_field(1, tick.price) + varint_field(2, tick.traded_ms)
    if tick.quantity:
        out += varint_field(3, tick.quantity)
    if tick.previous_close:
        out += double_field(4, tick.previous_close)
    return out


def frame(
    kind: int,
    ticks: Mapping[str, Tick],
    *,
    feed: bytes | None = None,
    sent_ms: int = 1_795_283_332_253,
) -> bytes:
    """A FeedResponse. `feed` replaces each key's Feed message, for full-mode shapes."""
    out = varint_field(1, kind) if kind else b""
    for key, tick in ticks.items():
        body = feed if feed is not None else bytes_field(1, ltpc(tick))
        out += bytes_field(2, bytes_field(1, key.encode()) + bytes_field(2, body))
    return out + varint_field(3, sent_ms)


def market_info(segments: Mapping[str, int]) -> bytes:
    entries = b"".join(
        bytes_field(1, bytes_field(1, name.encode()) + varint_field(2, status))
        for name, status in segments.items()
    )
    return varint_field(1, MARKET_INFO_KIND) + bytes_field(4, entries)


def full_feed(tick: Tick, candles: list[bytes]) -> bytes:
    ohlc = b"".join(bytes_field(1, candle) for candle in candles)
    market = bytes_field(1, ltpc(tick)) + bytes_field(4, ohlc)
    return bytes_field(2, bytes_field(1, market))


def minute_candle(at_ms: int, price: float, volume: int, *, interval: str = "I1") -> bytes:
    return (
        bytes_field(1, interval.encode())
        + double_field(2, price)
        + double_field(3, price + 2)
        + double_field(4, price - 1)
        + double_field(5, price + 1)
        + varint_field(6, volume)
        + varint_field(7, at_ms)
    )
