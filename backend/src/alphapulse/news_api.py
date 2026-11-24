"""What the News screen and the Dossier's News tab read: stored items newest first, filtered by
source and by name, with the followed names and the sources to filter by.
"""

from collections import defaultdict
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select

from alphapulse.auth_api import BookVisible
from alphapulse.models import (
    Candidate,
    Instrument,
    NewsItem,
    NewsItemInstrument,
    WatchlistEntry,
)
from alphapulse.models.enums import CandidateState, NewsSource
from alphapulse.news.feeds import FEEDS
from alphapulse.news.store import FOLLOWED_STATES, RETENTION, held_instruments, openly_followed
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/news", tags=["news"])

UPSTOX_LABEL = "Upstox"


class NewsNameOut(BaseModel):
    isin: str
    symbol: str | None
    name: str


class NewsFollowedOut(NewsNameOut):
    held: bool | None = Field(
        description="Units left in an open lot now. Null while the portfolio is locked."
    )
    watched: bool = Field(description="On the watchlist now.")
    candidate_state: CandidateState | None


class NewsItemOut(BaseModel):
    id: int
    source: NewsSource
    heading: str
    summary: str | None = Field(description="As sent: text only, clipped to 1,000 characters.")
    link: str
    published_at: IstDatetime
    published_sent: bool = Field(
        description="False when the source sends no time and published_at is when AlphaPulse "
        "first fetched the item."
    )
    fetched_at: IstDatetime
    names: list[NewsNameOut] = Field(
        description="The names Upstox returned the item for. While the portfolio is locked, "
        "only those followed for a reason other than holding them."
    )


class NewsSourceOut(BaseModel):
    source: NewsSource
    label: str
    url: str | None = Field(description="The official feed's address; null for Upstox.")


class NewsPageOut(BaseModel):
    items: list[NewsItemOut] = Field(description="Newest first.")
    total: int
    next_offset: int | None = Field(description="Pass as `offset` for the next page.")
    sources: list[NewsSourceOut]
    followed: list[NewsFollowedOut] = Field(
        description="Names held, on the watchlist or in research, candidate or watchlist "
        "state, which Upstox's news is fetched for. While the portfolio is locked, a name "
        "followed only because it is held is left out."
    )


def _sources() -> list[NewsSourceOut]:
    return [NewsSourceOut(source=NewsSource.UPSTOX, label=UPSTOX_LABEL, url=None)] + [
        NewsSourceOut(source=feed.source, label=feed.label, url=feed.url) for feed in FEEDS
    ]


def _followed(db: Db, book_visible: bool) -> list[NewsFollowedOut]:
    watched = select(WatchlistEntry.instrument_id).where(WatchlistEntry.removed_at.is_(None))
    held = held_instruments()
    reasons = [Instrument.id.in_(watched), Candidate.state.in_(FOLLOWED_STATES)]
    if book_visible:
        reasons.append(Instrument.id.in_(held))
    found = db.execute(
        select(Instrument, Candidate.state, Instrument.id.in_(watched), Instrument.id.in_(held))
        .outerjoin(Candidate, Candidate.instrument_id == Instrument.id)
        .where(or_(*reasons))
        .order_by(Instrument.symbol, Instrument.isin)
    )
    return [
        NewsFollowedOut(
            isin=instrument.isin,
            symbol=instrument.symbol,
            name=instrument.name,
            held=is_held if book_visible else None,
            watched=on_watchlist,
            candidate_state=state,
        )
        for instrument, state, on_watchlist, is_held in found
    ]


@router.get("")
def list_news(
    db: Db,
    now: Now,
    book_visible: BookVisible,
    days: Annotated[int, Query(ge=1, le=RETENTION.days)] = 7,
    source: NewsSource | None = None,
    isin: Annotated[str | None, Query(pattern=r"^IN[A-Z0-9]{10}$")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> NewsPageOut:
    """Items published in the last `days` days, newest first. An item from a source that sends
    no time counts from when it was first fetched. While the portfolio is locked, an item
    Upstox sent for a name shows only when one of its names is followed for a reason other
    than holding it.
    """
    statement = select(NewsItem).where(NewsItem.published_at >= now - timedelta(days=days))
    linked = NewsItemInstrument.news_item_id == NewsItem.id
    # Each condition a link must meet for its name to be shown.
    nameable = () if book_visible else (NewsItemInstrument.instrument_id.in_(openly_followed(db)),)
    if nameable:
        statement = statement.where(or_(~exists().where(linked), exists().where(linked, *nameable)))
    if source is not None:
        statement = statement.where(NewsItem.source == source)
    if isin is not None:
        instrument_id = db.scalar(select(Instrument.id).where(Instrument.isin == isin))
        if instrument_id is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No instrument has the ISIN {isin}.")
        statement = statement.where(
            exists().where(linked, NewsItemInstrument.instrument_id == instrument_id, *nameable)
        )
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    items = list(
        db.scalars(
            statement.order_by(NewsItem.published_at.desc(), NewsItem.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    names: defaultdict[int, list[NewsNameOut]] = defaultdict(list)
    for item_id, instrument in db.execute(
        select(NewsItemInstrument.news_item_id, Instrument)
        .join(Instrument, Instrument.id == NewsItemInstrument.instrument_id)
        .where(NewsItemInstrument.news_item_id.in_([item.id for item in items]), *nameable)
        .order_by(Instrument.symbol, Instrument.isin)
    ):
        names[item_id].append(
            NewsNameOut(isin=instrument.isin, symbol=instrument.symbol, name=instrument.name)
        )
    return NewsPageOut(
        items=[
            NewsItemOut(
                id=item.id,
                source=item.source,
                heading=item.heading,
                summary=item.summary,
                link=item.link,
                published_at=item.published_at,
                published_sent=item.published_sent,
                fetched_at=item.fetched_at,
                names=names[item.id],
            )
            for item in items
        ],
        total=total,
        next_offset=offset + limit if offset + limit < total else None,
        sources=_sources(),
        followed=_followed(db, book_visible),
    )
