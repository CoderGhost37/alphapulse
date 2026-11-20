"""The two news jobs. Both store each response as sent, upsert by source and id, so a rerun
writes nothing new, and sweep their own sources' items past retention.
"""

import logging
from collections.abc import Sequence
from itertools import batched

import httpx2
from sqlalchemy.orm import Session

from alphapulse.jobs.job import JobContext
from alphapulse.models.enums import NewsSource, Source
from alphapulse.news.feeds import FEEDS, Feed, FeedError, enabled_feeds, feed_client, fetch_feed
from alphapulse.news.rss import RssError, parse_rss
from alphapulse.news.store import Incoming, followed_instruments, sweep, upsert
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox import UpstoxClient, open_client
from alphapulse.upstox.client import NEWS_KEYS_PER_CALL, NEWS_MAX_PAGE

log = logging.getLogger(__name__)
JSON = "application/json"


class FeedsFailedError(Exception):
    """One or more feeds failed; the others were stored."""


def fetch_upstox_news(context: JobContext, client: UpstoxClient, store: RawStore) -> int:
    """Upstox's news for every followed name, 30 to a call, every page of each call."""
    session, now = context.session, context.started_at
    followed = followed_instruments(session)
    ids = {isin: instrument_id for instrument_id, isin in followed}
    written = articles = 0
    for batch in batched(sorted(ids), NEWS_KEYS_PER_CALL):
        page_number, total_pages = 1, 1
        while page_number <= min(total_pages, NEWS_MAX_PAGE):
            page = client.news(batch, page_number)
            artifact = store.put(
                session,
                source=Source.UPSTOX,
                name=f"GET {page.path}",
                content=page.body,
                content_type=JSON,
                fetched_at=now,
            )
            incoming = [
                Incoming(
                    source=NewsSource.UPSTOX,
                    external_id=article.link,
                    heading=article.heading,
                    summary=article.summary,
                    link=article.link,
                    published_at=article.published_at,
                    instrument_ids=frozenset(ids[isin] for isin in article.isins),
                )
                for article in page.articles
            ]
            articles += len(incoming)
            written += upsert(session, incoming, artifact.id, now)
            page_number, total_pages = page_number + 1, page.total_pages
    swept = sweep(session, (NewsSource.UPSTOX,), now)
    log.info(
        "Upstox news stored",
        extra={
            "instruments": len(ids),
            "requests": client.requests_sent,
            "articles": articles,
            "rows": written,
            "swept": swept,
        },
    )
    return written + swept


def news_upstox(context: JobContext) -> int:
    settings = Settings()
    with open_client(settings) as client:
        return fetch_upstox_news(context, client, RawStore(settings.raw_data_dir))


def _read_feed(
    session: Session, http: httpx2.Client, store: RawStore, feed: Feed, context: JobContext
) -> int:
    now = context.started_at
    content, content_type = fetch_feed(http, feed)
    artifact = store.put(
        session,
        source=feed.publisher,
        name=f"GET {feed.url}",
        content=content,
        content_type=content_type,
        fetched_at=now,
    )
    items, skipped = parse_rss(content)
    written = upsert(
        session,
        (
            Incoming(
                source=feed.source,
                external_id=item.external_id,
                heading=item.heading,
                summary=item.summary,
                link=item.link,
                published_at=item.published_at,
            )
            for item in items
        ),
        artifact.id,
        now,
    )
    swept = sweep(session, (feed.source,), now)
    log.info(
        "news feed stored",
        extra={
            "feed": feed.source,
            "items": len(items),
            "skipped": skipped,
            "rows": written,
            "swept": swept,
        },
    )
    return written + swept


def fetch_feeds(
    context: JobContext, http: httpx2.Client, store: RawStore, feeds: Sequence[Feed] = FEEDS
) -> int:
    """Each feed in its own transaction, so one that fails leaves the others stored. The run
    then fails, naming each failed feed and why.
    """
    written = 0
    failures: list[str] = []
    for feed in feeds:
        with Session(context.engine) as session:
            try:
                written += _read_feed(session, http, store, feed, context)
            except (FeedError, RssError) as error:
                session.rollback()
                log.warning("news feed failed", extra={"feed": feed.source, "reason": str(error)})
                failures.append(f"{feed.label}: {error}")
                continue
            session.commit()
    if failures:
        raise FeedsFailedError(f"{written} rows stored; failed: " + "; ".join(failures))
    return written


def news_rss(context: JobContext) -> int:
    settings = Settings()
    with feed_client() as http:
        return fetch_feeds(
            context,
            http,
            RawStore(settings.raw_data_dir),
            enabled_feeds(rbi=settings.news_rbi_feeds),
        )
