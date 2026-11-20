"""What the Market screen's strip reads: each market index's latest close with its changes, India
VIX against its 1-year range, the latest FII and DII nets with their 20-session sums, and the
flows' daily history. Every item names its source and the day it is as of.

Changes follow the watchlist's rules (`watchlist.readings`): 1 day against the session before,
1 month and 1 year against the close on the same day that many months before or the session up
to 7 days before it. The 20-session sum adds the latest 20 stored sessions' nets.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, PlainSerializer
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import IndexBar, MarketFlow
from alphapulse.models.enums import FlowParticipant, Source
from alphapulse.scoring.sector_index import STALE_DAYS
from alphapulse.screen_api import Exact
from alphapulse.stored_bars import index_daily_bars
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.upstox.client import CASH_SEGMENT
from alphapulse.upstox.market_indices import INDIA_VIX, MARKET_INDICES, MarketIndex
from alphapulse.watchlist.readings import Change, change_1d, change_back, range_52w
from alphapulse.watchlist_api import ChangeOut, RangeOut

router = APIRouter(prefix="/api/market", tags=["market"])

# Crore amounts are stored with 24 places; they leave as written, without the padding.
Amount = Annotated[
    Decimal, PlainSerializer(lambda value: format(value.normalize(), "f"), return_type=str)
]

FLOW_UNIT = "INR crore"
SUM_SESSIONS = 20
# A year of sessions and the 7 days the 1-year change may reach back.
READ_SESSIONS = 300
HUNDRED = Decimal(100)


class StripIndexOut(BaseModel):
    code: str = Field(description="The code its bars are stored under, such as `NIFTY 50`.")
    name: str
    source: Source
    instrument_key: str = Field(description="Upstox's key for the index.")
    day: date | None = Field(description="The session of the latest stored close: its as-of.")
    close: Exact | None
    sessions: int = Field(description="Stored sessions read, at most a year and a week.")
    stale: str | None = Field(description="Set when the latest close is over 7 days old.")
    artifact_id: int | None = Field(description="The Upstox response the latest close came from.")
    change_1d: ChangeOut | None
    change_1m: ChangeOut | None
    change_1y: ChangeOut | None
    range_1y: RangeOut | None = Field(
        description="India VIX only: its highest high and lowest low over the last year."
    )
    range_position: Exact | None = Field(
        description="India VIX only: where the close sits in its 1-year range, in percent from "
        "the low (0) to the high (100)."
    )
    missing: str | None = Field(description="Why there is no close.")


class FlowFigureOut(BaseModel):
    buy: Amount
    sell: Amount
    net: Amount = Field(description="Buy less sell. Above 0 is net buying.")
    known_from: IstDatetime = Field(description="When AlphaPulse first stored this figure.")
    artifact_id: int = Field(description="The Upstox response it came from.")


class StripFlowOut(BaseModel):
    participant: FlowParticipant
    segment: str = Field(description="Upstox's segment, `NSE_EQ|CASH`: the cash market.")
    unit: str
    source: Source
    day: date | None = Field(description="The latest session with a figure: its as-of.")
    latest: FlowFigureOut | None
    sum_20: Amount | None = Field(description="The nets of the latest 20 stored sessions, added.")
    sum_from: date | None = Field(description="The first session in the sum.")
    missing: str | None = Field(description="Why there is no figure or no sum.")


class NotBuiltOut(BaseModel):
    name: str
    reason: str


class StripOut(BaseModel):
    as_of: IstDatetime = Field(description="When the strip was read.")
    indices: list[StripIndexOut] = Field(description="The market indices, VIX apart.")
    vix: StripIndexOut
    flows: list[StripFlowOut] = Field(description="FII, then DII.")
    not_built: list[NotBuiltOut] = Field(description="Strip items not built yet, with why.")


class FlowDayOut(BaseModel):
    day: date
    fii: FlowFigureOut | None
    dii: FlowFigureOut | None
    fii_sum_20: Amount | None = Field(
        description="FII nets of the 20 stored sessions up to this day, added. Null while "
        "fewer than 20 are stored."
    )
    dii_sum_20: Amount | None


class FlowsOut(BaseModel):
    segment: str
    unit: str
    source: Source
    sessions: int = Field(description="Sessions asked for.")
    days: list[FlowDayOut] = Field(description="Oldest first.")


NOT_BUILT = [
    NotBuiltOut(
        name="Nifty P/E",
        reason="Waiting on niftyindices.com terms: its files are fetched only once its terms "
        "are read and allow it.",
    ),
    NotBuiltOut(
        name="Next RBI policy date",
        reason="Needs the RBI decision: the source for the policy calendar is not chosen yet.",
    ),
]


@dataclass(frozen=True)
class Figure:
    day: date
    buy: Decimal
    sell: Decimal
    net: Decimal
    known_from: datetime
    artifact_id: int

    def out(self) -> FlowFigureOut:
        return FlowFigureOut(
            buy=self.buy,
            sell=self.sell,
            net=self.net,
            known_from=self.known_from,
            artifact_id=self.artifact_id,
        )


def current_flows(session: Session, participant: FlowParticipant, sessions: int) -> list[Figure]:
    """The latest `sessions` stored sessions' cash figures as known now, oldest first."""
    latest = (
        select(MarketFlow)
        .where(MarketFlow.participant == participant, MarketFlow.segment == CASH_SEGMENT)
        .order_by(MarketFlow.day.desc(), MarketFlow.known_from.desc())
        .ext(distinct_on(MarketFlow.day))
        .limit(sessions)
    )
    return [
        Figure(row.day, row.buy, row.sell, row.net, row.known_from, row.raw_artifact_id)
        for row in reversed(session.scalars(latest).all())
    ]


def _change(change: Change) -> ChangeOut:
    return ChangeOut(
        percent=change.percent,
        wanted=change.wanted,
        base_day=None if change.base is None else change.base.day,
        base_close=None if change.base is None else change.base.close,
        reason=change.reason,
    )


def _index(session: Session, index: MarketIndex, today: date) -> StripIndexOut:
    bars = index_daily_bars(session, index.code, today, sessions=READ_SESSIONS)
    shown = {
        "code": index.code,
        "name": index.name,
        "source": Source.UPSTOX,
        "instrument_key": index.key.wire(),
        "sessions": len(bars),
    }
    if not bars:
        return StripIndexOut(
            **shown,
            day=None,
            close=None,
            stale=None,
            artifact_id=None,
            change_1d=None,
            change_1m=None,
            change_1y=None,
            range_1y=None,
            range_position=None,
            missing="No daily bars are stored yet. The daily_bars job fetches them after the "
            "close.",
        )
    latest = bars[-1]
    days = [bar.day for bar in bars]
    artifact = session.scalar(
        select(IndexBar.raw_artifact_id).where(
            IndexBar.index_code == index.code, IndexBar.day == latest.day
        )
    )
    range_out = position = None
    if index == INDIA_VIX:
        found = range_52w(bars, days)
        range_out = RangeOut(
            since=found.since,
            sessions=found.sessions,
            partial=found.partial,
            high=found.high.high,
            high_day=found.high.day,
            low=found.low.low,
            low_day=found.low.day,
            from_high=found.from_high,
            from_low=found.from_low,
        )
        spread = found.high.high - found.low.low
        position = (latest.close - found.low.low) / spread * HUNDRED if spread else None
    age = (today - latest.day).days
    return StripIndexOut(
        **shown,
        day=latest.day,
        close=latest.close,
        stale=f"The latest close is {age} days old." if age > STALE_DAYS else None,
        artifact_id=artifact,
        change_1d=_change(change_1d(bars)),
        change_1m=_change(change_back(bars, days, 1)),
        change_1y=_change(change_back(bars, days, 12)),
        range_1y=range_out,
        range_position=position,
        missing=None,
    )


def _sum(figures: Sequence[Figure]) -> Decimal | None:
    if len(figures) < SUM_SESSIONS:
        return None
    return sum((figure.net for figure in figures[-SUM_SESSIONS:]), Decimal(0))


def _flow(session: Session, participant: FlowParticipant) -> StripFlowOut:
    figures = current_flows(session, participant, SUM_SESSIONS)
    missing = None
    if not figures:
        missing = "No figures are stored yet. The fii_dii job fetches them at 19:00 IST."
    elif len(figures) < SUM_SESSIONS:
        missing = f"Only {len(figures)} sessions are stored, so no 20-session sum."
    return StripFlowOut(
        participant=participant,
        segment=CASH_SEGMENT,
        unit=FLOW_UNIT,
        source=Source.UPSTOX,
        day=figures[-1].day if figures else None,
        latest=figures[-1].out() if figures else None,
        sum_20=_sum(figures),
        sum_from=figures[0].day if len(figures) == SUM_SESSIONS else None,
        missing=missing,
    )


@router.get("/strip")
def get_strip(db: Db, now: Now) -> StripOut:
    """The end-of-day strip: index closes and VIX from the stored daily bars, and the latest
    FII and DII figures, each with its source and as-of.
    """
    today = now.astimezone(IST).date()
    return StripOut(
        as_of=now,
        indices=[_index(db, index, today) for index in MARKET_INDICES if index != INDIA_VIX],
        vix=_index(db, INDIA_VIX, today),
        flows=[_flow(db, participant) for participant in FlowParticipant],
        not_built=NOT_BUILT,
    )


@router.get("/flows")
def get_flows(
    db: Db,
    days: Annotated[int, Query(ge=1, le=1000, description="Latest sessions to return.")] = 120,
) -> FlowsOut:
    """FII and DII cash market figures for the latest `days` stored sessions, as known now,
    with each participant's 20-session sum up to each day.
    """
    read = days + SUM_SESSIONS - 1
    found = {p: current_flows(db, p, read) for p in FlowParticipant}
    by_day = {p: {figure.day: figure for figure in figures} for p, figures in found.items()}
    sums: dict[FlowParticipant, dict[date, Decimal | None]] = {
        p: {
            figure.day: _sum(figures[max(0, n + 1 - SUM_SESSIONS) : n + 1])
            for n, figure in enumerate(figures)
        }
        for p, figures in found.items()
    }
    shown = sorted({day for figures in by_day.values() for day in figures})[-days:]
    fii, dii = FlowParticipant.FII, FlowParticipant.DII

    def figure(participant: FlowParticipant, day: date) -> FlowFigureOut | None:
        held = by_day[participant].get(day)
        return None if held is None else held.out()

    return FlowsOut(
        segment=CASH_SEGMENT,
        unit=FLOW_UNIT,
        source=Source.UPSTOX,
        sessions=days,
        days=[
            FlowDayOut(
                day=day,
                fii=figure(fii, day),
                dii=figure(dii, day),
                fii_sum_20=sums[fii].get(day),
                dii_sum_20=sums[dii].get(day),
            )
            for day in shown
        ],
    )
