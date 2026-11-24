"""Stores news items as sent, links them to instruments, and drops items past retention."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Select, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.models import (
    Candidate,
    Instrument,
    Lot,
    NewsItem,
    NewsItemInstrument,
    WatchlistEntry,
)
from alphapulse.models.enums import CandidateState, NewsSource
from alphapulse.models.research import NEWS_HEADING_LENGTH, NEWS_LINK_LENGTH, NEWS_SUMMARY_LENGTH
from alphapulse.picks.read import book_isins, listed_isins

# The plan's feed shows 7 days; 90 bound the table and leave room to look back.
RETENTION = timedelta(days=90)
# Names in these states are followed, as are names held and names on the watchlist.
FOLLOWED_STATES = (CandidateState.RESEARCHING, CandidateState.CANDIDATE, CandidateState.WATCHLIST)
_ELLIPSIS = "…"


@dataclass(frozen=True)
class Incoming:
    source: NewsSource
    external_id: str
    heading: str
    summary: str
    link: str
    # None when the source sends no time.
    published_at: datetime | None
    instrument_ids: frozenset[int] = frozenset()


def clip(text: str, limit: int) -> str:
    """The text with its whitespace collapsed, cut to `limit` characters with an ellipsis."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + _ELLIPSIS


def held_instruments() -> Select[int | None]:
    """Instruments with units left in an open lot, in any account."""
    return select(Lot.instrument_id).where(
        Lot.instrument_id.is_not(None), Lot.remaining_quantity > 0
    )


def openly_followed(session: Session) -> Select[int]:
    """Ids of the shares and ETFs followed for a reason other than his holding them: on the
    watchlist, in research, candidate or watchlist state on the candidate board, or among the
    fund picks down to the exit rank. While the portfolio is locked a route names only these.
    """
    watched = select(WatchlistEntry.instrument_id).where(WatchlistEntry.removed_at.is_(None))
    researched = select(Candidate.instrument_id).where(Candidate.state.in_(FOLLOWED_STATES))
    return select(Instrument.id).where(
        or_(
            Instrument.id.in_(watched),
            Instrument.id.in_(researched),
            Instrument.isin.in_(listed_isins(session)),
        )
    )


def followed_instruments(session: Session) -> list[tuple[int, str]]:
    """`(instrument id, ISIN)` of every share or ETF followed openly or held, in an open lot
    or in Groww's latest holdings, by ISIN.
    """
    found = session.execute(
        select(Instrument.id, Instrument.isin)
        .where(
            or_(
                Instrument.id.in_(openly_followed(session)),
                Instrument.id.in_(held_instruments()),
                Instrument.isin.in_(book_isins(session)),
            )
        )
        .order_by(Instrument.isin)
    )
    return [(instrument_id, isin) for instrument_id, isin in found]


def upsert(session: Session, items: Iterable[Incoming], artifact_id: int, now: datetime) -> int:
    """Each item inserted, or updated where its text, link or sent time changed, and linked to
    its instruments. Returns rows written. Items older than retention are not stored, so a
    feed that keeps old items does not write and sweep them on every run.
    """
    cutoff = now - RETENTION
    written = 0
    for item in items:
        if item.published_at is not None and item.published_at < cutoff:
            continue
        heading = clip(item.heading, NEWS_HEADING_LENGTH)
        summary = clip(item.summary, NEWS_SUMMARY_LENGTH) or None
        link, external_id = item.link.strip(), item.external_id.strip()
        if len(link) > NEWS_LINK_LENGTH or len(external_id) > NEWS_LINK_LENGTH:
            continue
        stored = session.scalars(
            select(NewsItem).where(
                NewsItem.source == item.source, NewsItem.external_id == external_id
            )
        ).one_or_none()
        if stored is None:
            stored = NewsItem(
                source=item.source,
                external_id=external_id,
                heading=heading,
                summary=summary,
                link=link,
                published_at=item.published_at or now,
                published_sent=item.published_at is not None,
                fetched_at=now,
                raw_artifact_id=artifact_id,
            )
            session.add(stored)
            session.flush()
            written += 1
        elif (stored.heading, stored.summary, stored.link) != (heading, summary, link) or (
            item.published_at is not None and stored.published_at != item.published_at
        ):
            stored.heading, stored.summary, stored.link = heading, summary, link
            if item.published_at is not None:
                stored.published_at, stored.published_sent = item.published_at, True
            stored.raw_artifact_id = artifact_id
            session.flush()
            written += 1
        written += _link(session, stored.id, item.instrument_ids)
    return written


def _link(session: Session, item_id: int, instrument_ids: Collection[int]) -> int:
    if not instrument_ids:
        return 0
    added = session.scalars(
        insert(NewsItemInstrument)
        .values([{"news_item_id": item_id, "instrument_id": i} for i in sorted(instrument_ids)])
        .on_conflict_do_nothing()
        .returning(NewsItemInstrument.instrument_id)
    ).all()
    return len(added)


def sweep(session: Session, sources: Collection[NewsSource], now: datetime) -> int:
    """Deletes the sources' items published before retention, with their links."""
    removed = session.scalars(
        delete(NewsItem)
        .where(NewsItem.source.in_(sources), NewsItem.published_at < now - RETENTION)
        .returning(NewsItem.id)
    ).all()
    return len(removed)
