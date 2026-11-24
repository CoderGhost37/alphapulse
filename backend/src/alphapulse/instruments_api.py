"""Gold and silver ETFs: every fund unit Upstox lists, which of them Kushagra tracks, and
tracking and untracking one with the asset class he gives it.
"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from alphapulse.auth_api import BookVisible
from alphapulse.clock import IST
from alphapulse.http_body import problems
from alphapulse.instruments import listings, tracking
from alphapulse.instruments.tracking import NotListedError, NotTrackedError, TrackRefusedError
from alphapulse.models import Instrument, PriceBar, UpstoxInstrument
from alphapulse.models.enums import AssetClass, Timeframe, UpstoxSegment
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/instruments", tags=["instruments"])


class BarsOut(BaseModel):
    sessions: int
    first_day: date
    last_day: date


class EtfOut(BaseModel):
    isin: str
    symbol: str
    name: str
    listed: bool = Field(description="In Upstox's latest instruments file.")
    asset_class: AssetClass | None = Field(
        description="The class Kushagra gave it, null when he never tracked it."
    )
    tracked_at: IstDatetime | None = Field(description="Null when not tracked.")
    bars: BarsOut | None = Field(
        description="The daily bars stored, null when none. While the portfolio is locked, "
        "null for an ETF that is not tracked, because bars are stored for every ETF he holds."
    )


class TrackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_class: Literal[AssetClass.GOLD, AssetClass.SILVER]


def _bars(db: Db, instrument_ids: list[int]) -> dict[int, BarsOut]:
    rows = db.execute(
        select(
            PriceBar.instrument_id,
            func.count(),
            func.min(PriceBar.starts_at),
            func.max(PriceBar.starts_at),
        )
        .where(PriceBar.instrument_id.in_(instrument_ids), PriceBar.timeframe == Timeframe.DAY)
        .group_by(PriceBar.instrument_id)
    ).all()
    return {
        id_: BarsOut(
            sessions=count,
            first_day=first.astimezone(IST).date(),
            last_day=last.astimezone(IST).date(),
        )
        for id_, count, first, last in rows
    }


def _etfs(db: Db, book_visible: bool, isin: str | None = None) -> list[EtfOut]:
    found = db.execute(
        select(UpstoxInstrument, Instrument)
        .outerjoin(Instrument, Instrument.isin == UpstoxInstrument.isin)
        .where(
            UpstoxInstrument.segment == UpstoxSegment.NSE_EQ,
            UpstoxInstrument.isin.like(f"{listings.FUND_UNIT_PREFIX}%"),
            or_(UpstoxInstrument.removed_on.is_(None), Instrument.tracked_at.is_not(None)),
            *([UpstoxInstrument.isin == isin] if isin else []),
        )
        .order_by(UpstoxInstrument.trading_symbol)
    ).all()
    bars = _bars(
        db,
        [
            instrument.id
            for _, instrument in found
            if instrument is not None and (book_visible or instrument.tracked_at is not None)
        ],
    )
    return [
        EtfOut(
            isin=listing.isin or "",
            symbol=listing.trading_symbol,
            name=listing.name,
            listed=listing.removed_on is None,
            asset_class=None if instrument is None else instrument.asset_class,
            tracked_at=None if instrument is None else instrument.tracked_at,
            bars=None if instrument is None else bars.get(instrument.id),
        )
        for listing, instrument in found
    ]


@router.get("/etfs")
def get_etfs(db: Db, book_visible: BookVisible) -> list[EtfOut]:
    """Every fund unit (ISIN starting INF) in Upstox's latest instruments file, and every
    tracked ETF it no longer lists. Upstox marks none as gold or silver, so each class is
    Kushagra's.
    """
    return _etfs(db, book_visible)


@router.put("/{isin}/tracking", responses=problems(404, 422))
def track_etf(isin: str, body: TrackIn, db: Db, now: Now, book_visible: BookVisible) -> EtfOut:
    """Track a listed fund unit as a gold or silver ETF, so the daily bars job fetches it from
    its next run, backfilling from 2000. Audited. The same class again changes nothing.
    """
    try:
        tracking.track(db, isin, body.asset_class, now=now)
    except NotListedError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except TrackRefusedError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _etfs(db, book_visible, isin)[0]


@router.delete("/{isin}/tracking", responses=problems(404))
def untrack_etf(isin: str, db: Db, now: Now, book_visible: BookVisible) -> EtfOut:
    """Stop tracking an ETF. Its class and stored bars stay, and a watched one is still
    fetched. Audited.
    """
    try:
        tracking.untrack(db, isin, now=now)
    except NotTrackedError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    db.commit()
    return _etfs(db, book_visible, isin)[0]
