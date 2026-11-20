"""The official RSS feeds the News feed reads, and how one is fetched.

Only feeds a site publishes as RSS are listed, each at the address its site gives (measured
from the VPS on 20 Nov 2026). A redirect is never followed and an answer that is not XML, such
as a bot challenge's HTML page, fails the feed. Nothing here reads the pages an item links to.
"""

from collections.abc import Mapping
from dataclasses import dataclass

import httpx2

from alphapulse.models.enums import NewsSource, Source

USER_AGENT = "AlphaPulse/0.1 python-httpx"
# RBI's notifications feed was 221 KB on 20 Nov 2026.
MAX_FEED_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class Feed:
    source: NewsSource
    # Who the raw response is kept under.
    publisher: Source
    label: str
    url: str


FEEDS: tuple[Feed, ...] = (
    # Listed on sebi.gov.in/rss.html: "latest Press Releases, Circulars, Orders / Rulings".
    Feed(NewsSource.SEBI, Source.SEBI, "SEBI", "https://www.sebi.gov.in/sebirss.xml"),
    # Listed on rbi.org.in/Scripts/rss.aspx, which also lists speeches, tenders and publications.
    Feed(
        NewsSource.RBI_PRESS_RELEASES,
        Source.RBI,
        "RBI press releases",
        "https://rbi.org.in/pressreleases_rss.xml",
    ),
    Feed(
        NewsSource.RBI_NOTIFICATIONS,
        Source.RBI,
        "RBI notifications",
        "https://rbi.org.in/notifications_rss.xml",
    ),
    # PIB's RSS page lists pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3, which redirects to
    # www and then to the Hindi feed (Lang=2). With the region the page itself uses (reg=3) it
    # answers the English feed directly.
    Feed(
        NewsSource.PIB_PRESS_RELEASES,
        Source.PIB,
        "PIB press releases",
        "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3&reg=3",
    ),
)
FEED_BY_SOURCE: Mapping[NewsSource, Feed] = {feed.source: feed for feed in FEEDS}


def enabled_feeds(*, rbi: bool) -> tuple[Feed, ...]:
    """The feeds the scheduled job reads: RBI's only when `NEWS_RBI_FEEDS` is set."""
    return tuple(feed for feed in FEEDS if rbi or feed.publisher != Source.RBI)


class FeedError(Exception):
    """A feed did not answer with its RSS."""


def feed_client(transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    return httpx2.Client(
        transport=transport,
        headers={"User-Agent": USER_AGENT},
        timeout=30.0,
        follow_redirects=False,
    )


def fetch_feed(client: httpx2.Client, feed: Feed) -> tuple[bytes, str]:
    """The feed's bytes as sent and their content type."""
    try:
        with client.stream("GET", feed.url) as response:
            status = response.status_code
            content_type = response.headers.get("Content-Type", "")
            if 300 <= status < 400:
                location = response.headers.get("Location", "nowhere")
                raise FeedError(f"{feed.url} redirected to {location}, which is not followed")
            if status != 200:
                raise FeedError(f"{feed.url} answered HTTP {status}")
            if "xml" not in content_type.lower():
                raise FeedError(f"{feed.url} sent {content_type or 'no content type'}, not RSS")
            content = bytearray()
            for chunk in response.iter_bytes():
                content += chunk
                if len(content) > MAX_FEED_BYTES:
                    raise FeedError(f"{feed.url} is over {MAX_FEED_BYTES} bytes")
    except httpx2.TransportError as error:
        raise FeedError(f"{feed.url} could not be reached: {error}") from error
    return bytes(content), content_type
