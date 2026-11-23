"""Decodes the frames of Upstox's v3 market data feed by hand, reading quotes and closed-minute
candle payloads. The schema is Upstox's `MarketDataFeedV3.proto`:

    FeedResponse {1 type, 2 map<string, Feed> feeds, 3 currentTs, 4 MarketInfo marketInfo}
    Feed {1 LTPC ltpc | 2 FullFeed fullFeed}
    FullFeed {1 MarketFullFeed marketFF | 2 IndexFullFeed indexFF}, each with {1 LTPC ltpc}
    LTPC {1 double ltp, 2 int64 ltt (epoch ms), 3 int64 ltq, 4 double cp}
    MarketFullFeed {1 LTPC ltpc, 4 MarketOHLC marketOHLC}
    MarketOHLC {1 repeated OHLC ohlc}
    OHLC {1 string interval, 2 double open, 3 double high, 4 double low, 5 double close,
          6 int64 vol, 7 int64 ts}
    MarketInfo {1 map<string, MarketStatus> segmentStatus}

Every other field is skipped by its wire type, so a field Upstox adds changes nothing. Prices
arrive as doubles and leave as the shortest Decimal that names them, which gives back the digits
Upstox sent. A price that is not a finite positive number never leaves this module.
"""

import math
import struct
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum, StrEnum


class FeedFrameError(ValueError):
    pass


class FrameKind(Enum):
    SNAPSHOT = 0  # initial_feed: the latest state of each key just subscribed
    LIVE = 1
    MARKET_INFO = 2


class SegmentStatus(StrEnum):
    """Upstox's MarketStatus, in the proto's order, since the wire sends the position."""

    PRE_OPEN_START = "PRE_OPEN_START"
    PRE_OPEN_END = "PRE_OPEN_END"
    NORMAL_OPEN = "NORMAL_OPEN"
    NORMAL_CLOSE = "NORMAL_CLOSE"
    CLOSING_START = "CLOSING_START"
    CLOSING_END = "CLOSING_END"


_SEGMENT_STATUSES = list(SegmentStatus)
# The representation used by price_bar, NUMERIC(20, 8).
MIN_BAR_PRICE = Decimal("0.00000001")
MAX_BAR_PRICE = Decimal("999999999999.99999999")


@dataclass(frozen=True)
class Ltpc:
    price: Decimal
    previous_close: Decimal | None
    traded_at: datetime | None
    quantity: int | None


@dataclass(frozen=True)
class MinuteBar:
    starts_at: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


@dataclass(frozen=True)
class FeedFrame:
    kind: FrameKind
    quotes: dict[str, Ltpc]  # by Upstox instrument key
    segments: dict[str, SegmentStatus]  # set on a market_info frame only
    sent_at: datetime | None
    minute_bars: dict[str, tuple[MinuteBar, ...]] = field(default_factory=dict)


_Fields = list[tuple[int, int | bytes]]


def _varint(buf: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if at >= len(buf):
            raise FeedFrameError("frame ends inside a varint")
        byte = buf[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, at
        shift += 7
        if shift > 63:
            raise FeedFrameError("varint longer than 64 bits")


def _fields(buf: bytes) -> _Fields:
    """Each field as (number, value): an int for a varint, bytes for anything else."""
    out: _Fields = []
    at = 0
    while at < len(buf):
        tag, at = _varint(buf, at)
        number, wire_type = tag >> 3, tag & 7
        if wire_type == 0:
            value, at = _varint(buf, at)
            out.append((number, value))
            continue
        if wire_type == 1:
            size = 8
        elif wire_type == 2:
            size, at = _varint(buf, at)
        elif wire_type == 5:
            size = 4
        else:
            raise FeedFrameError(f"unsupported wire type {wire_type}")
        if at + size > len(buf):
            raise FeedFrameError("frame ends inside a field")
        out.append((number, buf[at : at + size]))
        at += size
    return out


def _first(fields: _Fields, number: int) -> int | bytes | None:
    return next((value for n, value in fields if n == number), None)


def _message(fields: _Fields, number: int) -> _Fields:
    value = _first(fields, number)
    return _fields(value) if isinstance(value, bytes) else []


def _int(fields: _Fields, number: int) -> int:
    value = _first(fields, number)
    return value if isinstance(value, int) else 0


def _text(fields: _Fields, number: int) -> str:
    value = _first(fields, number)
    try:
        return value.decode() if isinstance(value, bytes) else ""
    except UnicodeDecodeError as error:
        raise FeedFrameError("a key is not UTF-8") from error


def _price(fields: _Fields, number: int) -> Decimal | None:
    value = _first(fields, number)
    if not isinstance(value, bytes) or len(value) != 8:
        return None
    (double,) = struct.unpack("<d", value)
    if not math.isfinite(double) or double <= 0:
        return None
    return Decimal(repr(double))


def _epoch_ms(ms: int) -> datetime | None:
    try:
        return datetime.fromtimestamp(ms / 1000, UTC) if ms > 0 else None
    except (OverflowError, OSError, ValueError):
        return None


def _ltpc(feed: _Fields) -> Ltpc | None:
    ltpc = _message(feed, 1)
    if not ltpc:
        full = _message(feed, 2)
        ltpc = _message(_message(full, 1) or _message(full, 2), 1)
    price = _price(ltpc, 1)
    if price is None:
        return None
    return Ltpc(
        price=price,
        previous_close=_price(ltpc, 4),
        traded_at=_epoch_ms(_int(ltpc, 2)),
        quantity=_int(ltpc, 3) or None,
    )


def _minute(fields: _Fields) -> MinuteBar | None:
    if _text(fields, 1) != "I1":
        return None
    at = _epoch_ms(_int(fields, 7))
    opened, high, low, close = (_price(fields, n) for n in (2, 3, 4, 5))
    volume = _int(fields, 6)
    if at is None or at.second or at.microsecond:
        return None
    if opened is None or high is None or low is None or close is None:
        return None
    if not (
        MIN_BAR_PRICE <= low <= min(opened, close) <= max(opened, close) <= high <= MAX_BAR_PRICE
    ):
        return None
    if volume >= 2**63:
        return None
    return MinuteBar(at, opened, high, low, close, volume)


def decode(frame: bytes) -> FeedFrame:
    response = _fields(frame)
    kind_number = _int(response, 1)
    try:
        kind = FrameKind(kind_number)
    except ValueError as error:
        raise FeedFrameError(f"unknown frame type {kind_number}") from error
    quotes: dict[str, Ltpc] = {}
    minutes: dict[str, tuple[MinuteBar, ...]] = {}
    for number, value in response:
        if number == 2 and isinstance(value, bytes):
            entry = _fields(value)
            key = _text(entry, 1)
            data = _message(entry, 2)
            ltpc = _ltpc(data)
            if ltpc is not None:
                quotes[key] = ltpc
            market = _message(_message(data, 2), 1)
            bars = tuple(
                bar
                for field_number, payload in _message(market, 4)
                if field_number == 1
                and isinstance(payload, bytes)
                and (bar := _minute(_fields(payload))) is not None
            )
            if bars:
                minutes[key] = bars
    segments: dict[str, SegmentStatus] = {}
    for number, value in _message(response, 4):
        if number == 1 and isinstance(value, bytes):
            entry = _fields(value)
            status = _int(entry, 2)
            if status < len(_SEGMENT_STATUSES):
                segments[_text(entry, 1)] = _SEGMENT_STATUSES[status]
    return FeedFrame(kind, quotes, segments, _epoch_ms(_int(response, 3)), minutes)
