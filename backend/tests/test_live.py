import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from redis import Redis

from alphapulse.live import (
    Backoff,
    FeedStatus,
    Idle,
    LiveReader,
    LiveWriter,
    Quote,
    Symbol,
)
from alphapulse.upstox.feed_wire import SegmentStatus

RELIANCE = Symbol("isin", "INE002A01018")
HDFCBANK = Symbol("isin", "INE040A01034")
NIFTY = Symbol("index", "NIFTY 50")
AT = datetime(2026, 11, 20, 10, 29, 39, 98000, UTC)


def quote(price: str, quantity: int | None = 25) -> Quote:
    return Quote(
        price=Decimal(price), previous_close=Decimal("1375.6"), traded_at=AT, quantity=quantity
    )


def status(**changes: object) -> FeedStatus:
    fields: dict[str, object] = {
        "phase": Idle(next_at=datetime(2026, 11, 23, 3, 30, tzinfo=UTC)),
        "since": AT,
        "written_at": AT,
        "indices": 6,
        "held": 1,
        "watched": 2,
        "today": 0,
        "left_out": 0,
        "nse": SegmentStatus.CLOSING_END,
        "last_frame_at": None,
        "quotes_last_minute": 0,
        "reconnects": 0,
    }
    return FeedStatus.model_validate(fields | changes)


def test_quotes_are_stored_by_symbol_with_money_as_strings(redis: Redis) -> None:
    LiveWriter(redis).write_quotes({RELIANCE: quote("1377.5"), NIFTY: quote("25800.6", None)}, True)

    stored = {k: json.loads(v) for k, v in redis.hgetall("alphapulse:live:quotes").items()}
    assert stored == {
        b"isin:INE002A01018": {
            "price": "1377.5",
            "previous_close": "1375.6",
            "traded_at": "2026-11-20T10:29:39.098000Z",
            "quantity": 25,
            "circuit": None,
        },
        b"index:NIFTY 50": {
            "price": "25800.6",
            "previous_close": "1375.6",
            "traded_at": "2026-11-20T10:29:39.098000Z",
            "quantity": None,
            "circuit": None,
        },
    }
    assert LiveReader(redis).quotes() == {
        RELIANCE: quote("1377.5"),
        NIFTY: quote("25800.6", None),
    }


def test_a_later_quote_replaces_the_earlier_one(redis: Redis) -> None:
    writer = LiveWriter(redis)
    writer.write_quotes({RELIANCE: quote("1377.5"), HDFCBANK: quote("990")}, True)
    writer.write_quotes({RELIANCE: quote("1380.05")}, False)

    assert LiveReader(redis).quotes() == {RELIANCE: quote("1380.05"), HDFCBANK: quote("990")}


def test_each_write_is_published_once_with_its_snapshot_flag(redis: Redis) -> None:
    with redis.pubsub(ignore_subscribe_messages=True) as listener:  # type: ignore[no-untyped-call]
        listener.subscribe("alphapulse:live:quotes")
        listener.get_message(timeout=1)
        writer = LiveWriter(redis)
        writer.write_quotes({RELIANCE: quote("1377.5")}, True)
        writer.write_quotes({}, False)
        writer.write_quotes({NIFTY: quote("25801", None)}, False)

        messages = [listener.get_message(timeout=1) for _ in range(3)]

    assert [json.loads(m["data"]) if m else None for m in messages] == [
        {
            "snapshot": True,
            "quotes": {
                "isin:INE002A01018": {
                    "price": "1377.5",
                    "previous_close": "1375.6",
                    "traded_at": "2026-11-20T10:29:39.098000Z",
                    "quantity": 25,
                    "circuit": None,
                }
            },
        },
        {
            "snapshot": False,
            "quotes": {
                "index:NIFTY 50": {
                    "price": "25801",
                    "previous_close": "1375.6",
                    "traded_at": "2026-11-20T10:29:39.098000Z",
                    "quantity": None,
                    "circuit": None,
                }
            },
        },
        None,
    ]


def test_keep_only_removes_the_quotes_of_names_no_longer_followed(redis: Redis) -> None:
    writer = LiveWriter(redis)
    writer.write_quotes({RELIANCE: quote("1"), HDFCBANK: quote("2"), NIFTY: quote("3")}, True)

    writer.keep_only({RELIANCE, NIFTY})
    writer.keep_only({RELIANCE, NIFTY})

    assert set(LiveReader(redis).quotes()) == {RELIANCE, NIFTY}


def test_the_status_reads_back_and_expires_unless_rewritten(redis: Redis) -> None:
    written = status(phase=Backoff(retry_at=AT, detail="the socket closed"), reconnects=2)
    LiveWriter(redis).write_status(written)

    assert LiveReader(redis).status() == written
    assert 0 < redis.ttl("alphapulse:live:feed") <= 20


def test_no_status_means_no_feed_is_running(redis: Redis) -> None:
    writer = LiveWriter(redis)
    assert LiveReader(redis).status() is None

    writer.write_status(status())
    writer.clear_status()

    assert LiveReader(redis).status() is None


@pytest.mark.parametrize("text", ["INE002A01018", "isin:", "fund:INF1", ":x"])
def test_a_hash_field_that_is_not_a_symbol_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="not a symbol"):
        Symbol.parse(text)


def test_a_symbol_reads_back_from_its_text() -> None:
    assert Symbol.parse(str(NIFTY)) == NIFTY
