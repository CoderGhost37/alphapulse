"""Upstox's news for instruments, from `GET /v2/news?category=instrument_keys`.

Measured on 20 Nov 2026 with 1, 5 and 30 keys: `data` maps each requested key that has news to
a list of items, newest first, and leaves out a key with none. Each key had at most 3 items,
whether asked alone or with 29 others, all published in the last 7 days (13 to 20 Nov). An item
is `{heading, summary, thumbnail, article_link, published_time}`: the link is an article on
Upstox's own site and the time is epoch milliseconds. The same article comes under every key it
names. `metadata.page` has `page_number`, `page_size`, `total_records` and `total_pages`; 30
keys gave 18 records on one page of 100.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from alphapulse.upstox.keys import EquityKey

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class NewsArticle:
    """One article as sent, with every requested instrument it was listed under."""

    link: str
    heading: str
    summary: str
    published_at: datetime
    isins: frozenset[str]


@dataclass(frozen=True, eq=False)
class NewsPage:
    path: str
    body: bytes
    articles: tuple[NewsArticle, ...]
    page_number: int
    total_pages: int


def _text(item: Mapping[str, object], name: str) -> str:
    value = item.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name} {value!r} is not text")
    return value.strip()


def _article(item: object, isin: str) -> NewsArticle:
    if not isinstance(item, dict):
        raise ValueError(f"{item!r} is not a news item")
    heading, link = _text(item, "heading"), _text(item, "article_link")
    if not heading:
        raise ValueError(f"an item for {isin} has no heading")
    if not link.startswith("https://"):
        raise ValueError(f"an item for {isin} links to {link!r}, not an https page")
    sent = item.get("published_time")
    if isinstance(sent, bool) or not isinstance(sent, int):
        raise ValueError(f"published_time {sent!r} is not epoch milliseconds")
    published = _EPOCH + timedelta(milliseconds=sent)
    return NewsArticle(link, heading, _text(item, "summary"), published, frozenset({isin}))


def _pages(metadata: object) -> tuple[int, int]:
    page = metadata.get("page") if isinstance(metadata, dict) else None
    number = page.get("page_number") if isinstance(page, dict) else None
    total = page.get("total_pages") if isinstance(page, dict) else None
    if not isinstance(number, int) or not isinstance(total, int) or number < 1 or total < 0:
        raise ValueError(f"metadata {metadata!r} has no page number and total pages")
    return number, total


def parse_news(
    data: object, metadata: object, asked: Collection[str], path: str, body: bytes
) -> NewsPage:
    """The articles in one page, one per link. `asked` is the ISINs requested; an answer for
    any other key fails the read.
    """
    if not isinstance(data, dict):
        raise ValueError(f"{data!r} is not a map of instrument keys")
    wanted = {EquityKey(isin).wire(): isin for isin in asked}
    articles: dict[str, NewsArticle] = {}
    for key, items in data.items():
        isin = wanted.get(key)
        if isin is None:
            raise ValueError(f"news for {key!r}, which was not asked for")
        if not isinstance(items, list):
            raise ValueError(f"news for {key} is not a list")
        for item in items:
            article = _article(item, isin)
            held = articles.get(article.link)
            # The first listing's text is kept; a later key only adds itself.
            articles[article.link] = (
                article
                if held is None
                else NewsArticle(
                    held.link,
                    held.heading,
                    held.summary,
                    held.published_at,
                    held.isins | article.isins,
                )
            )
    number, total = _pages(metadata)
    return NewsPage(path, body, tuple(articles.values()), number, total)
