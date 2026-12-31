"""GET /api/positions: how each stock and ETF Groww holds has done since he bought it, behind the
portfolio lock. Live quotes come from Redis through `LiveReader`; this process calls no broker.
"""

import logging
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from alphapulse.daily.store import DayWaiting
from alphapulse.holdings.broker import Reconciliation
from alphapulse.live import FeedStatus, LiveReader, Quote, Symbol
from alphapulse.positions.read import (
    Basis,
    NoVersus,
    Position,
    Totals,
    Turning,
    Versus,
    track,
)
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.tax.plan import PlanTax

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/positions", tags=["positions"])

PAISA = Decimal("0.01")


def _paisa(value: Decimal) -> Decimal:
    return value.quantize(PAISA)


def _maybe(value: Decimal | None) -> Decimal | None:
    return None if value is None else _paisa(value)


class PositionSessionOut(BaseModel):
    opens_at: IstDatetime
    closes_at: IstDatetime


class PositionMarketOut(BaseModel):
    open: bool = Field(description="A session is open now, by the stored market calendar.")
    session: PositionSessionOut | None = Field(
        description="Today's session, null on a holiday or weekend."
    )
    next_session: PositionSessionOut = Field(description="The session open now, or else the next.")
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
    previous: Exact | None = Field(description="What the day's change is from.")


class PositionBuyOut(BaseModel):
    on: date
    quantity: Exact
    unit_cost: Exact


class PositionEntryOut(BaseModel):
    quantity: Exact
    average_price: Exact = Field(description="What a share cost, before buying fees, 4 places.")
    invested: Exact = Field(description="Cost plus buying fees of the open lots.")
    buys: list[PositionBuyOut] = Field(description="The open lots, oldest first, FIFO.")


class PositionVersusOut(BaseModel):
    index: str
    holding_pct: Exact | None
    index_pct: Exact | None
    excess_pct: Exact | None = Field(
        description="The holding's return since its buys less the index's on the same rupees "
        "and days, percentage points. At the stored close, never live."
    )
    excess: Exact | None = Field(description="The same in rupees.")
    as_of: date | None
    reason: str | None = Field(description="Why there is no comparison.")


class PositionStopOut(BaseModel):
    line: Exact = Field(description="Today's stop line: the 200-day average at `session`.")
    session: date
    distance: Exact = Field(description="The price shown less the line, a share.")
    distance_pct: Exact = Field(description="The distance against the price shown, percent.")
    to_line: Exact = Field(description="The whole holding's fall to the line.")
    met: bool = Field(
        description="At that close the close and the 50-day were both under the line, so "
        "Today sells. A live price never sets it."
    )
    under_now: bool = Field(description="The price shown is under the line. A note only.")


class PositionCallOut(BaseModel):
    verb: str = Field(description="`buy`, `sell`, `trim`, `hold` or `no_call`.")
    rank: int | None = Field(description="The momentum rank on the day's Trend 20 board.")
    trade_date: date
    prices_session: date
    later: str | None = Field(description="Why the sale or buy waits.")
    why: str | None = Field(description="Why there is no call.")


class PositionTurningOut(BaseModel):
    on: date = Field(description="The first day a sale of these shares is long-term.")
    days: int
    quantity: Exact


class PositionTaxOut(BaseModel):
    tax: Exact | None = Field(
        description="What selling it all today at the price shown adds to the year's tax. "
        "Negative when it lowers it."
    )
    short_gain: Exact | None
    long_gain: Exact | None
    refused: str | None = Field(description="Why there is no estimate.")
    wait_until: date | None = Field(
        description="The first day short-term shares at a gain turn long-term, within 60 days."
    )
    wait_saves: Exact | None = Field(description="What waiting until then takes off the tax.")
    note: str | None = Field(description="Why the tax profile's figures are left out.")


class PositionOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    asset_class: str
    quantity: Exact = Field(description="Groww's count at its latest sync.")
    reconciliation: Reconciliation
    entry: PositionEntryOut | None
    entry_missing: str | None = Field(description="Why what it cost is not known.")
    price: PositionPriceOut | None
    value: Exact | None
    gain: Exact | None
    gain_pct: Exact | None
    day_change: Exact | None
    day_change_pct: Exact | None
    versus: list[PositionVersusOut]
    stop: PositionStopOut | None
    stop_missing: str | None
    call: PositionCallOut | None
    call_missing: str | None
    turning: list[PositionTurningOut] | None = Field(
        description="Short-term shares, a day at a time, with when each turns long-term. "
        "Null when what it cost or its tax term is not known."
    )
    long_term: Exact | None
    terms_missing: str | None
    tax: PositionTaxOut | None = Field(description="Null without a price.")


class PositionTotalsOut(BaseModel):
    value: Exact
    unpriced: int
    invested: Exact = Field(description="Over the holdings with a known cost and a price.")
    gain: Exact
    gain_pct: Exact | None
    without_entry: int = Field(description="Holdings whose cost is not known, left out of gain.")
    day_change: Exact
    day_change_pct: Exact | None
    day_change_left_out: int
    versus: list[PositionVersusOut]
    stops_met: int
    tax: PositionTaxOut | None = Field(
        description="Selling every holding today, worked together, so the yearly exemption is "
        "used once. Covers only the estimated sales; see `tax_unestimated`."
    )
    tax_unestimated: int


class PositionsOut(BaseModel):
    now: IstDatetime
    market: PositionMarketOut
    groww_synced_at: IstDatetime | None
    today_waiting: DayWaiting | None = Field(
        description="Why Today's calls are not today's. The calls shown are then from `calls_from`."
    )
    calls_from: date | None
    positions: list[PositionOut]
    totals: PositionTotalsOut


def _versus(found: Sequence[Versus | NoVersus]) -> list[PositionVersusOut]:
    out = []
    for item in found:
        if isinstance(item, NoVersus):
            out.append(
                PositionVersusOut(
                    index=item.index,
                    holding_pct=None,
                    index_pct=None,
                    excess_pct=None,
                    excess=None,
                    as_of=None,
                    reason=item.reason,
                )
            )
        else:
            out.append(
                PositionVersusOut(
                    index=item.index,
                    holding_pct=item.holding_pct,
                    index_pct=item.index_pct,
                    excess_pct=item.excess_pct,
                    excess=_paisa(item.excess),
                    as_of=item.as_of,
                    reason=None,
                )
            )
    return out


def _tax(plan: PlanTax | None, instrument_id: int | None) -> PositionTaxOut | None:
    if plan is None:
        return None
    sale = None if instrument_id is None else plan.sales.get(instrument_id)
    return PositionTaxOut(
        tax=_maybe(plan.tax),
        short_gain=_maybe(sale.short_gain) if sale else None,
        long_gain=_maybe(sale.long_gain) if sale else None,
        refused=(sale.refused if sale and sale.refused else plan.refused),
        wait_until=sale.long_term_on if sale else None,
        wait_saves=_maybe(sale.wait_saves) if sale else None,
        note=plan.note,
    )


def _turning(item: Turning) -> PositionTurningOut:
    return PositionTurningOut(on=item.on, days=item.days, quantity=item.quantity.normalize())


def _position(p: Position) -> PositionOut:
    entry, shown, stop, call, terms = p.entry, p.shown, p.stop, p.call, p.terms
    return PositionOut(
        isin=p.instrument.isin,
        symbol=p.instrument.symbol,
        name=p.instrument.name,
        asset_class=p.instrument.asset_class.value,
        quantity=p.quantity.normalize(),
        reconciliation=p.reconciliation.status,
        entry=None
        if entry is None
        else PositionEntryOut(
            quantity=entry.quantity.normalize(),
            average_price=entry.average_price,
            invested=_paisa(entry.invested),
            buys=[
                PositionBuyOut(
                    on=b.on, quantity=b.quantity.normalize(), unit_cost=_paisa(b.unit_cost)
                )
                for b in entry.buys
            ],
        ),
        entry_missing=p.entry_missing,
        price=None
        if shown is None
        else PositionPriceOut(
            basis=shown.basis,
            price=shown.price,
            traded_at=shown.traded_at,
            day=shown.day,
            previous=shown.previous,
        ),
        value=_maybe(p.value),
        gain=_maybe(p.gain),
        gain_pct=p.gain_pct,
        day_change=_maybe(p.day_change),
        day_change_pct=p.day_change_pct,
        versus=_versus(p.versus),
        stop=None
        if stop is None
        else PositionStopOut(
            line=_paisa(stop.line),
            session=stop.session,
            distance=_paisa(stop.distance),
            distance_pct=stop.distance_pct,
            to_line=_paisa(stop.to_line),
            met=stop.met,
            under_now=stop.distance < 0,
        ),
        stop_missing=p.stop_missing,
        call=None
        if call is None
        else PositionCallOut(
            verb=call.verb,
            rank=call.rank,
            trade_date=call.trade_date,
            prices_session=call.prices_session,
            later=call.later,
            why=call.why,
        ),
        call_missing=p.call_missing,
        turning=None if terms is None else [_turning(t) for t in terms.turning],
        long_term=None if terms is None else terms.long_term.normalize(),
        terms_missing=p.terms_missing,
        tax=_tax(p.tax, p.instrument.id),
    )


def _totals(totals: Totals) -> PositionTotalsOut:
    return PositionTotalsOut(
        value=_paisa(totals.value),
        unpriced=totals.unpriced,
        invested=_paisa(totals.invested),
        gain=_paisa(totals.gain),
        gain_pct=totals.gain_pct,
        without_entry=totals.without_entry,
        day_change=_paisa(totals.day_change),
        day_change_pct=totals.day_change_pct,
        day_change_left_out=totals.day_change_left_out,
        versus=_versus(totals.versus),
        stops_met=totals.stops_met,
        tax=_tax(totals.tax, None),
        tax_unestimated=0 if totals.tax is None else totals.tax.unestimated,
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
    Live quotes annotate and never change a call.
    """
    quotes, feed, unreachable = _live(request)
    found = track(db, now, quotes, feed)
    market = found.market
    return PositionsOut(
        now=found.now,
        market=PositionMarketOut(
            open=market.open,
            session=None
            if market.session is None
            else PositionSessionOut(
                opens_at=market.session.opens_at, closes_at=market.session.closes_at
            ),
            next_session=PositionSessionOut(
                opens_at=market.next_session.opens_at, closes_at=market.next_session.closes_at
            ),
            feed=market.feed,
            redis_unreachable=unreachable,
        ),
        groww_synced_at=found.synced_at,
        today_waiting=found.today_waiting,
        calls_from=found.calls_from,
        positions=[_position(p) for p in found.positions],
        totals=_totals(found.totals),
    )
