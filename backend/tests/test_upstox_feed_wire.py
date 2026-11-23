import contextlib
from datetime import datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from upstox_feed_frames import (
    LIVE_KIND,
    MARKET_INFO,
    SNAPSHOT,
    Tick,
    bytes_field,
    double_field,
    frame,
    full_feed,
    ltpc,
    minute_candle,
    varint_field,
)

from alphapulse.clock import IST
from alphapulse.upstox.feed_wire import (
    FeedFrameError,
    FrameKind,
    Ltpc,
    SegmentStatus,
    decode,
)

RELIANCE = "NSE_EQ|INE002A01018"


def test_the_captured_market_info_frame_gives_each_segment_status() -> None:
    decoded = decode(MARKET_INFO)

    assert decoded.kind is FrameKind.MARKET_INFO
    assert decoded.quotes == {}
    assert decoded.segments["NSE_EQ"] is SegmentStatus.CLOSING_END
    assert decoded.segments["NSE_INDEX"] is SegmentStatus.CLOSING_END
    assert decoded.segments["US_EQ"] is SegmentStatus.NORMAL_OPEN
    assert len(decoded.segments) == 12
    assert decoded.sent_at == datetime(2026, 11, 21, 23, 18, 52, 246000, IST)


def test_the_captured_snapshot_gives_each_price_as_upstox_wrote_it() -> None:
    decoded = decode(SNAPSHOT)

    assert decoded.kind is FrameKind.SNAPSHOT
    assert decoded.segments == {}
    assert decoded.quotes == {
        "BSE_INDEX|SENSEX": Ltpc(
            Decimal("83919.71"),
            Decimal("83021.75"),
            datetime(2026, 11, 20, 15, 59, 59, 280000, IST),
            None,
        ),
        "NSE_INDEX|Nifty 50": Ltpc(
            Decimal("25800.6"), Decimal("25514.3"), datetime(2026, 11, 20, 16, 0, tzinfo=IST), None
        ),
        RELIANCE: Ltpc(
            Decimal("1377.5"),
            Decimal("1375.6"),
            datetime(2026, 11, 20, 15, 59, 39, 98000, IST),
            25,
        ),
        "NSE_INDEX|India VIX": Ltpc(
            Decimal("17.32"), Decimal("16.11"), datetime(2026, 11, 20, 16, 0, tzinfo=IST), None
        ),
    }


def test_a_live_frame_is_told_apart_from_a_snapshot() -> None:
    decoded = decode(frame(LIVE_KIND, {RELIANCE: Tick(1380.1, quantity=3)}))

    assert decoded.kind is FrameKind.LIVE
    assert decoded.quotes[RELIANCE].price == Decimal("1380.1")
    assert decoded.quotes[RELIANCE].quantity == 3


@pytest.mark.parametrize("full_feed_field", [1, 2], ids=["market", "index"])
def test_full_mode_feeds_give_their_ltpc(full_feed_field: int) -> None:
    full = bytes_field(full_feed_field, bytes_field(1, ltpc(Tick(250.05))))
    decoded = decode(frame(LIVE_KIND, {RELIANCE: Tick(0)}, feed=bytes_field(2, full)))

    assert decoded.quotes[RELIANCE].price == Decimal("250.05")


@pytest.mark.parametrize("price", [0.0, -1.5, float("nan"), float("inf")])
def test_a_price_that_is_not_finite_and_positive_never_leaves_the_decoder(price: float) -> None:
    decoded = decode(frame(LIVE_KIND, {RELIANCE: Tick(price), "NSE_EQ|INE040A01034": Tick(9.5)}))

    assert list(decoded.quotes) == ["NSE_EQ|INE040A01034"]


def test_a_missing_previous_close_is_none_not_zero() -> None:
    decoded = decode(frame(LIVE_KIND, {RELIANCE: Tick(10.0, previous_close=0.0)}))

    assert decoded.quotes[RELIANCE].previous_close is None


def test_fields_upstox_adds_are_skipped() -> None:
    extra_ltpc = ltpc(Tick(42.5)) + double_field(5, 1.0) + varint_field(9, 7)
    feed = bytes_field(1, extra_ltpc) + varint_field(4, 1) + b"\x2d\x01\x02\x03\x04"
    decoded = decode(frame(LIVE_KIND, {RELIANCE: Tick(0)}, feed=feed) + varint_field(15, 1))

    assert decoded.quotes[RELIANCE].price == Decimal("42.5")


def test_every_truncation_of_a_real_frame_decodes_or_raises_a_frame_error() -> None:
    for end in range(len(SNAPSHOT)):
        with contextlib.suppress(FeedFrameError):
            decode(SNAPSHOT[:end])


@given(st.binary(max_size=200))
def test_arbitrary_bytes_decode_or_raise_a_frame_error(data: bytes) -> None:
    with contextlib.suppress(FeedFrameError):
        decode(data)


def test_an_unstorable_candle_leaves_the_quote_intact() -> None:
    at = 1_795_283_280_000
    payload = full_feed(
        Tick(100),
        [
            minute_candle(at, 1e12, 10),
            minute_candle(at, 1.000000001, 10),
            minute_candle(at, 99, 3),
            minute_candle(at, 100, 2**63),
        ],
    )
    found = decode(frame(LIVE_KIND, {RELIANCE: Tick(0)}, feed=payload))
    assert found.quotes[RELIANCE].price == 100
    (bar,) = found.minute_bars[RELIANCE]
    assert bar.open == 99
    assert bar.volume == 3
