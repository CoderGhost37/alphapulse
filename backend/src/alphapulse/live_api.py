"""GET /api/live: the feed's latest quotes as server-sent events, relayed from Redis.

Each stream opens with a `snapshot` of every followed name and the feed's state, then sends
`quotes` with the names that changed, at most one event per `Relay.flush`, and `feed` when
the feed's health changes. A stream ends after `Relay.lifetime`, so the browser reconnects and
the session gate runs again. This process holds no Upstox token and only reads Redis.

The feed follows every name he holds, so the quotes' keys would list his holdings. A stream
opened while the portfolio is locked carries only the indices and the names followed for a
reason other than holding them. A stream needs a live login as it opens and at every flush, where
the login and the unlock are read again before anything is sent. When either has changed the stream
ends, after a last `snapshot` without his holdings if only the unlock ended, so an expiry or a lock
in another tab takes at most a flush. Each snapshot says whether his book is visible, which tells an
open page to hide what it already shows of it.
"""

import logging
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Literal

import anyio
from anyio.to_thread import run_sync
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.sse import EventSourceResponse
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from alphapulse.auth_api import LOG_IN, Access, BookVisible, access_now
from alphapulse.feed_api import FeedOut, feed_out
from alphapulse.live import CircuitSide, Quote, Symbol, listen
from alphapulse.models import Instrument
from alphapulse.news.store import openly_followed
from alphapulse.screen_api import Exact
from alphapulse.system_api import IstDatetime

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Relay:
    flush: timedelta = timedelta(seconds=1)
    status_every: timedelta = timedelta(seconds=5)
    lifetime: timedelta = timedelta(minutes=10)
    max_streams: int = 8


class QuoteOut(BaseModel):
    price: Exact
    previous_close: Exact | None = Field(description="The close the 1-day change is from.")
    traded_at: IstDatetime | None
    quantity: int | None = Field(description="Last traded quantity. Null for an index.")
    circuit: CircuitSide | None = Field(
        description="The circuit limit the price is at, by limits read that day. Null when it is "
        "at neither, or when they are not known."
    )


QUOTES_DESCRIPTION = "Keyed by symbol, `isin:<ISIN>` or `index:<code>`."


class SnapshotEvent(BaseModel):
    type: Literal["snapshot"]
    book_visible: bool = Field(
        description="Whether this browser may see the portfolio now. False tells a page to drop "
        "what it shows and keeps of it."
    )
    quotes: dict[str, QuoteOut] = Field(
        description=f"Every quote Redis holds, replacing what the client has. {QUOTES_DESCRIPTION}"
    )
    feed: FeedOut


class QuotesEvent(BaseModel):
    type: Literal["quotes"]
    quotes: dict[str, QuoteOut] = Field(
        description=f"The names whose quote changed since the last event. {QUOTES_DESCRIPTION}"
    )


class FeedEvent(BaseModel):
    type: Literal["feed"]
    feed: FeedOut


LiveEvent = Annotated[SnapshotEvent | QuotesEvent | FeedEvent, Field(discriminator="type")]


def _opened_with(request: Request, book_visible: BookVisible) -> Access:
    """What the stream opens with, always a live login: one may end after the session gate ran."""
    if not access_now(request).logged_in:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, LOG_IN)
    return Access(logged_in=True, book_visible=book_visible)


def _nameable(request: Request, access: Access) -> frozenset[str] | None:
    """The ISINs a stream may carry. None for every ISIN."""
    if access.book_visible:
        return None
    with Session(request.app.state.engine) as db:
        return frozenset(
            db.scalars(select(Instrument.isin).where(Instrument.id.in_(openly_followed(db))))
        )


def _quotes_out(
    quotes: Mapping[Symbol, Quote], nameable: frozenset[str] | None
) -> dict[str, QuoteOut]:
    return {
        str(symbol): QuoteOut.model_validate(quote, from_attributes=True)
        for symbol, quote in quotes.items()
        if nameable is None or symbol.kind == "index" or symbol.code in nameable
    }


def _what_tiles_show(feed: FeedOut) -> object:
    # Today says a buy can go in only while NSE is open, so the open and the close are told too.
    nse = None if feed.status is None else feed.status.nse
    return feed.health, feed.detail, feed.next_at, nse


async def _stream_slot(request: Request) -> AsyncIterator[None]:
    state = request.app.state
    if state.live_streams >= state.relay.max_streams:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Too many live streams open.")
    state.live_streams += 1
    try:
        yield
    finally:
        state.live_streams -= 1


router = APIRouter(prefix="/api", tags=["live"])


@router.get("/live", response_class=EventSourceResponse, dependencies=[Depends(_stream_slot)])
async def stream_live(
    request: Request, opened_with: Annotated[Access, Depends(_opened_with)]
) -> AsyncIterator[LiveEvent]:
    relay: Relay = request.app.state.relay
    try:
        async with listen(request.app.state.live_redis) as listener:
            nameable = await run_sync(_nameable, request, opened_with)
            feed = feed_out(await listener.status())
            quotes = _quotes_out(await listener.quotes(), nameable)
            if await run_sync(access_now, request) != opened_with:
                return
            yield SnapshotEvent(
                type="snapshot", book_visible=opened_with.book_visible, quotes=quotes, feed=feed
            )
            now = anyio.current_time()
            end = now + relay.lifetime.total_seconds()
            flush_at = now + relay.flush.total_seconds()
            status_at = now + relay.status_every.total_seconds()
            pending: dict[Symbol, Quote] = {}
            while (now := anyio.current_time()) < end:
                # A later frame carries the whole quote, so it simply replaces a pending one.
                pending |= await listener.published(timeout=min(flush_at, end) - now)
                now = anyio.current_time()
                if now < flush_at:
                    continue
                flush_at = now + relay.flush.total_seconds()
                access = await run_sync(access_now, request)
                if access != opened_with:
                    # The browser keeps what it was sent until a snapshot replaces it.
                    if access.logged_in and not access.book_visible:
                        open_names = await run_sync(_nameable, request, access)
                        yield SnapshotEvent(
                            type="snapshot",
                            book_visible=False,
                            quotes=_quotes_out(await listener.quotes(), open_names),
                            feed=feed_out(await listener.status()),
                        )
                    return
                changed = _quotes_out(pending, nameable)
                pending = {}
                if changed:
                    yield QuotesEvent(type="quotes", quotes=changed)
                if now >= status_at:
                    status_at = now + relay.status_every.total_seconds()
                    latest = feed_out(await listener.status())
                    if _what_tiles_show(latest) != _what_tiles_show(feed):
                        feed = latest
                        yield FeedEvent(type="feed", feed=feed)
    except RedisError:
        # Ending the stream is enough: the browser reconnects and starts from a new snapshot.
        log.warning("the live stream lost Redis", exc_info=True)
    except SQLAlchemyError:
        log.warning("the live stream could not read who may see it, so it ended", exc_info=True)
