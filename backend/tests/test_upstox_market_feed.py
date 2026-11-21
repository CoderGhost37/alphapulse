from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from upstox_feed_fake import FakeUpstox
from upstox_feed_frames import Tick

from alphapulse.upstox.errors import UpstoxLoginRejectedError
from alphapulse.upstox.feed_wire import FrameKind, SegmentStatus
from alphapulse.upstox.login import AnalyticsLogin
from alphapulse.upstox.market_feed import FeedDroppedError, MarketFeed, open_feed

LOGIN = AnalyticsLogin(datetime(2027, 1, 1, tzinfo=UTC), "test.login.jwt")
RELIANCE = "NSE_EQ|INE002A01018"
NIFTY = "NSE_INDEX|Nifty 50"


@pytest.fixture
def upstox() -> Iterator[FakeUpstox]:
    with FakeUpstox().running() as fake:
        fake.prices = {RELIANCE: Tick(1377.5, quantity=25), NIFTY: Tick(25800.6)}
        yield fake


def opened(upstox: FakeUpstox) -> MarketFeed:
    feed = open_feed(LOGIN, upstox.url, timeout=5)
    first = feed.read(5)
    assert first is not None
    assert first.segments["NSE_EQ"] is SegmentStatus.CLOSING_END
    return feed


def test_the_bearer_goes_to_the_first_hop_only(upstox: FakeUpstox) -> None:
    opened(upstox).close()

    assert [(path, h.get("Authorization")) for path, h in upstox.handshakes] == [
        ("/v3/feed/market-data-feed", "Bearer test.login.jwt"),
        ("/market-data-feeder/v3/session?requestId=r1&code=one-time", None),
    ]


def test_a_subscribe_is_answered_with_a_snapshot_of_its_keys(upstox: FakeUpstox) -> None:
    feed = opened(upstox)
    feed.subscribe([RELIANCE, NIFTY])
    snapshot = feed.read(5)
    feed.close()

    assert snapshot is not None
    assert snapshot.kind is FrameKind.SNAPSHOT
    assert {key: q.price for key, q in snapshot.quotes.items()} == {
        RELIANCE: Decimal("1377.5"),
        NIFTY: Decimal("25800.6"),
    }
    assert upstox.requests[0]["method"] == "sub"
    assert upstox.requests[0]["data"] == {"mode": "ltpc", "instrumentKeys": [RELIANCE, NIFTY]}


def test_an_unsubscribe_reaches_upstox(upstox: FakeUpstox) -> None:
    feed = opened(upstox)
    feed.subscribe([RELIANCE, NIFTY])
    feed.read(5)
    feed.unsubscribe([NIFTY])
    feed.subscribe([NIFTY])
    feed.read(5)
    feed.close()

    assert [r["method"] for r in upstox.requests] == ["sub", "unsub", "sub"]
    assert upstox.subscribed == {RELIANCE, NIFTY}


def test_live_frames_follow_and_silence_reads_as_none(upstox: FakeUpstox) -> None:
    feed = opened(upstox)
    upstox.push({RELIANCE: Tick(1380.05, quantity=4)})
    live = feed.read(5)
    quiet = feed.read(0.05)
    feed.close()

    assert live is not None
    assert live.kind is FrameKind.LIVE
    assert live.quotes[RELIANCE].price == Decimal("1380.05")
    assert quiet is None


def test_a_closed_socket_is_a_drop(upstox: FakeUpstox) -> None:
    feed = opened(upstox)
    upstox.drop()

    with pytest.raises(FeedDroppedError):
        feed.read(5)


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_login_is_told_apart_from_a_drop(upstox: FakeUpstox, status: int) -> None:
    upstox.refuse_with = status

    with pytest.raises(UpstoxLoginRejectedError):
        open_feed(LOGIN, upstox.url, timeout=5)


def test_any_other_refusal_is_a_drop(upstox: FakeUpstox) -> None:
    upstox.refuse_with = 503

    with pytest.raises(FeedDroppedError):
        open_feed(LOGIN, upstox.url, timeout=5)


@pytest.mark.parametrize(
    "location", ["ws://feeds.example.com/v3", "wss://127.0.0.1/v3", "ws://upstox.com.example/x"]
)
def test_a_redirect_off_upstox_is_not_followed(upstox: FakeUpstox, location: str) -> None:
    upstox.redirect_to = location

    with pytest.raises(FeedDroppedError, match="redirected"):
        open_feed(LOGIN, upstox.url, timeout=5)
    assert len(upstox.handshakes) == 1


def test_nothing_listening_is_a_drop() -> None:
    with FakeUpstox().running() as fake:
        url = fake.url

    with pytest.raises(FeedDroppedError):
        open_feed(LOGIN, url, timeout=5)
