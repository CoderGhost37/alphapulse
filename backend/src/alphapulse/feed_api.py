"""The live feed's state for the System screen, read from the status the feed keeps in Redis.
This process holds no Upstox token and never opens the socket.
"""

import logging
from enum import StrEnum

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from alphapulse.live import Backoff, FeedStatus, Halted, Idle, LiveReader
from alphapulse.system_api import IstDatetime
from alphapulse.upstox.feed_wire import SegmentStatus

log = logging.getLogger(__name__)


class FeedHealth(StrEnum):
    NOT_RUNNING = "not_running"  # no status in Redis: nothing has written one for 20 s
    REDIS_UNREACHABLE = "redis_unreachable"
    IDLE = "idle"
    CONNECTING = "connecting"
    LIVE = "live"
    BACKOFF = "backoff"
    HALTED = "halted"


class FeedStatusOut(BaseModel):
    since: IstDatetime = Field(description="When the feed entered its current phase.")
    written_at: IstDatetime
    indices: int
    held: int
    watched: int
    today: int = Field(description="Stocks on Today that are not in held or watched.")
    left_out: int = Field(description="Names over the cap of 50 each for held, watched and Today.")
    nse: SegmentStatus | None = Field(description="NSE_EQ in Upstox's latest market_info.")
    last_frame_at: IstDatetime | None
    quotes_last_minute: int
    reconnects: int = Field(description="Drops since the feed process started.")


class FeedOut(BaseModel):
    health: FeedHealth
    detail: str | None = Field(description="Why the feed is backing off or halted.")
    next_at: IstDatetime | None = Field(
        description="When the feed window opens, or when the feed tries again."
    )
    status: FeedStatusOut | None


def feed_out(status: FeedStatus | None) -> FeedOut:
    if status is None:
        return FeedOut(health=FeedHealth.NOT_RUNNING, detail=None, next_at=None, status=None)
    detail, next_at = None, None
    match status.phase:
        case Idle(next_at=at):
            next_at = at
        case Backoff(retry_at=at, detail=why) | Halted(retry_at=at, detail=why):
            detail, next_at = why, at
    return FeedOut(
        health=FeedHealth(status.phase.phase),
        detail=detail,
        next_at=next_at,
        status=FeedStatusOut.model_validate(status.model_dump(exclude={"phase"})),
    )


router = APIRouter(prefix="/api")


@router.get("/feed", tags=["feed"])
def get_feed(request: Request) -> FeedOut:
    try:
        status = LiveReader(request.app.state.redis).status()
    except RedisError:
        log.warning("could not read the feed status from Redis", exc_info=True)
        return FeedOut(health=FeedHealth.REDIS_UNREACHABLE, detail=None, next_at=None, status=None)
    return feed_out(status)
