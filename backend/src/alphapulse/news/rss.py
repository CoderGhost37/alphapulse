"""Reads an RSS 2.0 feed into items, with the standard library.

A feed with a DOCTYPE is refused, so there are no entities to expand. A description is often
HTML (RBI's are whole tables), so its text is taken, without tags, and clipped.
"""

import email.utils
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from xml.etree import ElementTree

from alphapulse.clock import IST

_BOM = b"\xef\xbb\xbf"
_SKIPPED_TAGS = frozenset({"script", "style"})
_ROOT_START = re.compile(rb"<[A-Za-z_]")


class RssError(ValueError):
    """The content is not an RSS 2.0 feed this reader accepts."""


@dataclass(frozen=True)
class FeedItem:
    external_id: str
    heading: str
    summary: str
    link: str
    # None when the item has no date this reader understands.
    published_at: datetime | None


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping += 1
        # Every tag separates words, so table cells and paragraphs do not run together.
        self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED_TAGS and self._skipping:
            self._skipping -= 1
        self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def html_text(markup: str) -> str:
    """The text of an HTML fragment, its whitespace collapsed."""
    parser = _Text()
    parser.feed(markup)
    parser.close()
    return " ".join("".join(parser.parts).split())


def published(sent: str | None) -> datetime | None:
    """An RFC 822 date, the weekday optional, in UTC. Indian official feeds send local times:
    RBI's carry no zone, so a time without one is read in IST.
    """
    if not sent or not sent.strip():
        return None
    try:
        when = email.utils.parsedate_to_datetime(sent.strip())
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=IST)
    return when.astimezone(UTC)


def _child(item: ElementTree.Element, name: str) -> str:
    return (item.findtext(name) or "").strip()


def parse_rss(content: bytes) -> tuple[list[FeedItem], int]:
    """The feed's items in its order, and how many were skipped for having no title or no web
    link.
    """
    data = content.removeprefix(_BOM).lstrip()
    # A DOCTYPE, and with it any entity, can only come before the root element.
    root_start = _ROOT_START.search(data)
    if root_start is None or b"<!doctype" in data[: root_start.start()].lower():
        raise RssError("the feed has a DOCTYPE or no root element")
    try:
        root = ElementTree.fromstring(data)  # noqa: S314 - refused above with a DOCTYPE
    except ElementTree.ParseError as error:
        raise RssError(f"the feed is not well-formed XML: {error}") from None
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise RssError(f"the feed's root is <{root.tag}>, not an RSS channel")
    items: list[FeedItem] = []
    skipped = 0
    for item in channel.iterfind("item"):
        heading = " ".join(_child(item, "title").split())
        link = _child(item, "link")
        if not heading or not link.startswith(("https://", "http://")):
            skipped += 1
            continue
        items.append(
            FeedItem(
                external_id=_child(item, "guid") or link,
                heading=heading,
                summary=html_text(_child(item, "description")),
                link=link,
                published_at=published(item.findtext("pubDate")),
            )
        )
    return items, skipped
