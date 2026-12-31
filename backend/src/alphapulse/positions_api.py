"""GET /api/positions: how each stock and ETF Groww holds has done since he bought it, behind the
portfolio lock. Live quotes come from Redis through `LiveReader`; this process calls no broker.
"""

import logging
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from alphapulse.daily.rule import BuyLater, CallState, NoCallWhy, SaleLater
from alphapulse.daily.store import DayWaiting
from alphapulse.holdings.broker import Reconciliation
from alphapulse.live import FeedStatus, LiveReader, Quote, Symbol
from alphapulse.positions.read import (
    Basis,
    Entry,
    NoVersus,
    Position,
    Stop,
    Totals,
    Versus,
    track,
)
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.tax.plan import AloneTax

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/positions", tags=["positions"])

PAISA = Decimal("0.01")


def _paisa(value: Decimal) -> Decimal:
    return value.quantize(PAISA)


def _maybe(value: Decimal | None) -> Decimal | None:
    return None if value is None else _paisa(value)


class PositionMarketOut(BaseModel):
    open: bool = Field(description="A session is open now, by the stored market calendar.")
    trading_day: bool = Field(description="False on a holiday or weekend.")
    next_opens_at: IstDatetime = Field(
        description="When the session open now opened, or else when the next one opens."
    )
    feed: str | None = Field(
        description="The feed's phase (`live`, `idle`, `connecting`, `backoff`, `halted`), null "
        "when no feed is alive or Redis did not answer."
    )
    redis_unreachable: bool


class PositionPriceOut(BaseModel):
    basis: Basis = Field(
        description="`live`: a trade of today's open session while the feed is live. "
        "`last_trade`: a quote newer than the stored close while the feed is not live or the "
        "session has closed. `close`: the latest stored close."
    )
    price: Exact
    traded_at: IstDatetime | None
    day: date = Field(description="The IST session of the price.")


class PositionBuyOut(BaseModel):
    on: date
    quantity: Exact


class PositionEntryOut(BaseModel):
    quantity: Exact
    average_price: Exact = Field(description="What a share cost, before buying fees, 4 places.")
    buys: list[PositionBuyOut] = Field(description="The open lots, oldest first, FIFO.")


class PositionVersusOut(BaseModel):
    index: str
    excess_pct: Exact | None = Field(
        description="The return since the buys less the index's on the same rupees and days, "
        "percentage points. Both at the stored close of `as_of`, never live."
    )
    as_of: date | None
    reason: str | None = Field(description="Why there is no comparison.")


class PositionStopOut(BaseModel):
    line: Exact = Field(description="Today's stop line: the 200-day average at `session`.")
    session: date
    distance: Exact = Field(description="The price shown less the line, a share.")
    distance_pct: Exact = Field(description="The distance against the price shown, percent.")
    met: bool = Field(
        description="At the close of `session` the close and the 50-day were both under the "
        "line. A live price never sets it."
    )
    under_now: bool = Field(description="The price shown is under the line. A note only.")


class PositionCallOut(BaseModel):
    verb: Literal["buy", "sell", "trim", "hold", "no_call"]
    rank: int | None = Field(description="The momentum rank on the day's Trend 20 board.")
    state: CallState | None = Field(description="How far Groww shows the order done.")
    later: SaleLater | BuyLater | None = Field(description="Why the sale or buy waits.")
    why: NoCallWhy | None = Field(description="Why there is no call.")


class PositionTurningOut(BaseModel):
    on: date = Field(description="The first day a sale of these shares is long-term.")
    days: int
    quantity: Exact


class PositionTaxOut(BaseModel):
    tax: Exact | None = Field(
        description="What selling today at the price shown adds to the year's tax. Negative "
        "when it lowers it."
    )
    refused: str | None = Field(description="Why there is no estimate.")


class PositionOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    quantity: Exact = Field(description="Groww's count at its latest sync.")
    reconciliation: Reconciliation
    entry: PositionEntryOut | None
    entry_missing: str | None = Field(description="Why what it cost is not known.")
    price: PositionPriceOut | None
    quote_left_out: str | None = Field(
        description="Why a trade newer than the stored close is not the price: too old, or on "
        "another basis than the close."
    )
    value: Exact | None
    unsettled: str | None = Field(
        description="Why there is no value though there is a price: a split or bonus may have "
        "put the count and the price on different bases."
    )
    gain: Exact | None
    gain_pct: Exact | None
    gain_missing: str | None = Field(
        description="Why there is no gain though the cost and the value are known: the price is "
        "from before he had every share."
    )
    day_change: Exact | None = Field(
        description="The change of the price's own session. Null once today's session has "
        "opened and the price is older."
    )
    day_change_pct: Exact | None
    versus: list[PositionVersusOut]
    stop: PositionStopOut | None
    stop_missing: str | None
    call: PositionCallOut | None
    call_missing: str | None
    turning: list[PositionTurningOut] | None = Field(
        description="Short-term shares, a day at a time, with when each turns long-term. Empty "
        "when every share is long-term, null when what it cost or its tax term is not known."
    )
    turning_missing: str | None
    tax: PositionTaxOut


class PositionTotalsOut(BaseModel):
    """Each figure over the holdings that have it, null when none does."""

    value: Exact | None
    value_left_out: int
    invested: Exact | None
    gain: Exact | None
    gain_pct: Exact | None
    gain_left_out: int
    day_change: Exact | None
    day_change_pct: Exact | None
    day_change_of: date | None = Field(description="The one session the changes are of.")
    day_change_left_out: int
    versus: list[PositionVersusOut]
    versus_left_out: int
    stops_met: int | None = Field(description="Null when no holding has a stop line.")
    stops_left_out: int
    tax: PositionTaxOut = Field(
        description="Selling every holding today, worked together, so the yearly exemption is "
        "used once."
    )
    tax_left_out: int


class PositionsOut(BaseModel):
    market: PositionMarketOut
    groww_synced_at: IstDatetime | None
    incomplete_sync: bool = Field(
        description="Groww's latest sync listed a holding the app could not save, so the positions "
        "and totals are not his whole book."
    )
    today_waiting: DayWaiting | None = Field(
        description="Why Today's calls are not today's. The calls shown are then from `calls_from`."
    )
    calls_from: date | None
    tax_note: str | None = Field(
        description="Why the tax profile's figures are left out of every tax here."
    )
    positions: list[PositionOut]
    totals: PositionTotalsOut


def _versus(found: Sequence[Versus | NoVersus]) -> list[PositionVersusOut]:
    return [
        PositionVersusOut(index=v.index, excess_pct=None, as_of=None, reason=v.reason)
        if isinstance(v, NoVersus)
        else PositionVersusOut(index=v.index, excess_pct=v.excess_pct, as_of=v.as_of, reason=None)
        for v in found
    ]


def _tax(found: AloneTax) -> PositionTaxOut:
    return PositionTaxOut(tax=_maybe(found.tax), refused=found.refused)


def _entry(entry: Entry | None) -> PositionEntryOut | None:
    if entry is None:
        return None
    return PositionEntryOut(
        quantity=entry.quantity.normalize(),
        average_price=entry.average_price,
        buys=[PositionBuyOut(on=b.on, quantity=b.quantity.normalize()) for b in entry.buys],
    )


def _stop(stop: Stop | None) -> PositionStopOut | None:
    if stop is None:
        return None
    return PositionStopOut(
        line=_paisa(stop.line),
        session=stop.session,
        distance=_paisa(stop.distance),
        distance_pct=stop.distance_pct,
        met=stop.met,
        under_now=stop.distance < 0,
    )


def _position(p: Position) -> PositionOut:
    return PositionOut(
        isin=p.instrument.isin,
        symbol=p.instrument.symbol,
        name=p.instrument.name,
        quantity=p.quantity.normalize(),
        reconciliation=p.reconciliation.status,
        entry=_entry(p.entry),
        entry_missing=p.entry_missing,
        price=None
        if p.shown is None
        else PositionPriceOut.model_validate(p.shown, from_attributes=True),
        quote_left_out=p.quote_left_out,
        value=_maybe(p.value),
        unsettled=p.unsettled,
        gain=_maybe(p.gain),
        gain_pct=p.gain_pct,
        gain_missing=p.gain_missing,
        day_change=_maybe(p.day_change),
        day_change_pct=p.day_change_pct,
        versus=_versus(p.versus),
        stop=_stop(p.stop),
        stop_missing=p.stop_missing,
        call=None
        if p.call is None
        else PositionCallOut.model_validate(p.call, from_attributes=True),
        call_missing=p.call_missing,
        turning=None
        if p.turning is None
        else [
            PositionTurningOut(on=t.on, days=t.days, quantity=t.quantity.normalize())
            for t in p.turning
        ],
        turning_missing=p.turning_missing,
        tax=_tax(p.tax),
    )


def _totals(totals: Totals) -> PositionTotalsOut:
    return PositionTotalsOut(
        value=_maybe(totals.value),
        value_left_out=totals.value_left_out,
        invested=_maybe(totals.invested),
        gain=_maybe(totals.gain),
        gain_pct=totals.gain_pct,
        gain_left_out=totals.gain_left_out,
        day_change=_maybe(totals.day_change),
        day_change_pct=totals.day_change_pct,
        day_change_of=totals.day_change_of,
        day_change_left_out=totals.day_change_left_out,
        versus=_versus(totals.versus),
        versus_left_out=totals.versus_left_out,
        stops_met=totals.stops_met,
        stops_left_out=totals.stops_left_out,
        tax=_tax(totals.tax),
        tax_left_out=totals.tax_left_out,
    )


def _live(request: Request) -> tuple[dict[Symbol, Quote], FeedStatus | None, bool]:
    reader = LiveReader(request.app.state.redis)
    try:
        return reader.quotes(), reader.status(), False
    except RedisError:
        log.warning("could not read the live quotes from Redis", exc_info=True)
        return {}, None, True


@router.get("")
def get_positions(request: Request, db: Db, now: Now) -> PositionsOut:
    """Every Groww holding: what it cost from its lots, its price now, its gain and the day's
    change, its return against the Nifty 50 and the Nifty 500 since its buys, Today's stop line
    and call for it, when its short-term shares turn long-term, and the tax of selling it today.
    Live quotes annotate and never change a call. Worked from one snapshot of the database, so an
    import or a sync committed meanwhile cannot mix the lots shown with the lots taxed.
    """
    db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    quotes, feed, unreachable = _live(request)
    found = track(db, now, quotes, feed)
    market = found.market
    return PositionsOut(
        market=PositionMarketOut(
            open=market.open,
            trading_day=market.session is not None,
            next_opens_at=market.next_session.opens_at,
            feed=market.feed,
            redis_unreachable=unreachable,
        ),
        groww_synced_at=found.synced_at,
        incomplete_sync=found.incomplete,
        today_waiting=found.today_waiting,
        calls_from=found.calls_from,
        tax_note=found.tax_note,
        positions=[_position(p) for p in found.positions],
        totals=_totals(found.totals),
    )
