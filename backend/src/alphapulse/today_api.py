"""What Today reads: the newest stored day of calls, behind the portfolio lock, with each
order's progress from Groww's newest count. Money, prices and shares are strings.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from alphapulse.clock import IST
from alphapulse.daily import rule, store
from alphapulse.daily.rule import BuyLater, CallState, NoCallWhy, Progress, SaleLater
from alphapulse.picks.charges import Side, charges
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/today", tags=["today"])

PAISA = Decimal("0.01")


def _money(value: Decimal) -> str:
    return str(value.quantize(PAISA))


def _maybe_money(value: Decimal | None) -> str | None:
    return None if value is None else _money(value)


def _count(value: Decimal) -> str:
    return f"{value.normalize():f}"


class TodayStockOut(BaseModel):
    isin: str
    symbol: str
    name: str
    sector: str | None

    @classmethod
    def of(cls, stock: rule.Stock) -> "TodayStockOut":
        return cls(isin=stock.isin, symbol=stock.symbol, name=stock.name, sector=stock.sector)


class TodayFactsOut(BaseModel):
    rank: int | None = Field(description="Today's Trend 20 rank, null outside the pool.")
    close: str
    ema50: str
    ema200: str
    from_high: str | None = Field(description="The close against the 52-week high, percent.")
    fund_rank: int | None
    conviction_rank: int | None
    momentum: int
    trend: int

    @classmethod
    def of(cls, facts: rule.Facts) -> "TodayFactsOut":
        return cls(
            rank=facts.rank,
            close=_money(facts.close),
            ema50=_money(facts.ema50),
            ema200=_money(facts.ema200),
            from_high=None if facts.from_high is None else str(facts.from_high.quantize(PAISA)),
            fund_rank=facts.fund_rank,
            conviction_rank=facts.conviction_rank,
            momentum=facts.momentum,
            trend=facts.trend,
        )


class TodayWaitOut(BaseModel):
    quantity: str
    long_term_from: date


class TodayTaxOut(BaseModel):
    short_gain: str
    long_gain: str
    waits: list[TodayWaitOut]
    behind: str

    @classmethod
    def of(cls, tax: rule.Tax | None) -> "TodayTaxOut | None":
        if tax is None:
            return None
        return cls(
            short_gain=_money(tax.short_gain),
            long_gain=_money(tax.long_gain),
            waits=[
                TodayWaitOut(quantity=_count(w.quantity), long_term_from=w.long_term_from)
                for w in tax.waits
            ],
            behind=_count(tax.behind),
        )


class TodayMarketOrderOut(BaseModel):
    shares: int
    amount: str


class TodayLimitOrderOut(BaseModel):
    shares: int
    limit: str
    amount: str


class TodayProgressOut(BaseModel):
    """How far Groww shows today's order done, worked out on read. The order stays as built."""

    state: CallState
    filled: int = Field(description="The order's shares Groww shows done.")
    left: int = Field(description="The order's shares still to place.")

    @classmethod
    def of(cls, shares: int, progress: Progress | None) -> "TodayProgressOut":
        found = rule.UNTOLD if progress is None else progress
        return cls(state=found.state, filled=found.filled, left=shares - found.filled)


class TodaySellOut(BaseModel):
    verb: Literal["sell"] = "sell"
    stock: TodayStockOut
    held: str
    facts: TodayFactsOut
    order: TodayMarketOrderOut | None = Field(description="Today's order, null when it waits.")
    later: SaleLater | None
    progress: TodayProgressOut | None = Field(description="Null when the order waits.")
    tax: TodayTaxOut | None = Field(
        description="Null when his imported trades do not account for Groww's count."
    )


class TodayTrimOut(BaseModel):
    verb: Literal["trim"] = "trim"
    stock: TodayStockOut
    held: str
    keep: int
    facts: TodayFactsOut
    order: TodayMarketOrderOut | None
    later: SaleLater | None
    progress: TodayProgressOut | None
    tax: TodayTaxOut | None


class TodayBuyOut(BaseModel):
    verb: Literal["buy"] = "buy"
    stock: TodayStockOut
    held: str = Field(description="His shares already; above 0 when this buys the rest.")
    facts: TodayFactsOut
    share_cost: str = Field(description="One share at today's limit, with its charges.")
    order: TodayLimitOrderOut | None
    by_money: bool = Field(
        description="The money freed by sales, not the slot, set today's order: it buys fewer "
        "shares than a slot would take."
    )
    later: BuyLater | None
    progress: TodayProgressOut | None

    @classmethod
    def of(cls, call: rule.Buy, progress: Progress | None, slot: Decimal) -> "TodayBuyOut":
        order, later, shown, by_money = None, None, None, False
        if isinstance(call.order, rule.LimitOrder):
            order = TodayLimitOrderOut(
                shares=call.order.shares,
                limit=_money(call.order.limit),
                amount=_money(call.order.amount),
            )
            shown = TodayProgressOut.of(call.order.shares, progress)
            room = rule.slot_shares(slot, call.held, call.facts.close, call.limit)
            by_money = call.order.shares < room
        else:
            later = call.order
        return cls(
            stock=TodayStockOut.of(call.stock),
            held=_count(call.held),
            facts=TodayFactsOut.of(call.facts),
            share_cost=_money(call.limit + charges(Side.BUY, call.limit).total),
            order=order,
            by_money=by_money,
            later=later,
            progress=shown,
        )


class TodayHoldOut(BaseModel):
    verb: Literal["hold"] = "hold"
    stock: TodayStockOut
    held: str
    value: str
    facts: TodayFactsOut


class TodayNoCallOut(BaseModel):
    verb: Literal["no_call"] = "no_call"
    stock: TodayStockOut
    held: str
    value: str | None = Field(
        description="Null without a close of the prices session, or after a split, bonus or "
        "demerger, when the close and the count may be on different bases."
    )
    why: NoCallWhy


TodayCallOut = Annotated[
    TodaySellOut | TodayTrimOut | TodayBuyOut | TodayHoldOut | TodayNoCallOut,
    Field(discriminator="verb"),
]


class TodayHedgeOut(BaseModel):
    symbol: str
    name: str
    quantity: str
    value: str | None


class TodayNewOut(BaseModel):
    verb: Literal["sell", "trim", "buy"]
    symbol: str


class TodaySinceOut(BaseModel):
    previous: date
    done: list[str]
    partly: list[str]
    new: list[TodayNewOut]


class TodayDayOut(BaseModel):
    trade_date: date
    prices_session: date
    built_at: IstDatetime
    groww_synced_at: IstDatetime
    stock_value: str
    freed_cash: str
    slot: str
    pool: int
    most_sales: int = Field(description="The most sales and trims the rule places in a day.")
    most_buys: int = Field(description="The most buys the rule places in a day.")
    slots: int = Field(description="A slot is the stocks and freed money over this.")
    order_slots: int = Field(description="The most slots one sale order sells.")
    most_slots: int = Field(description="The slots a trim keeps.")
    trim_slots: str = Field(description="A holding over this many slots is trimmed.")
    sector_cap: int = Field(description="The most stocks one sector holds.")
    buy_rank: int = Field(description="The worst Trend 20 rank a stock is bought at.")
    calls: list[TodayCallOut]
    hedge: list[TodayHedgeOut]
    since: TodaySinceOut | None


class TodayOut(BaseModel):
    waiting: store.DayWaiting | None = Field(
        description="Why today's calls are not built; null when `day` is today's."
    )
    groww_synced_at: IstDatetime | None
    closed: bool = Field(
        description="Today's session has closed, so none of the day's orders is today's to place."
    )
    closes_at: IstDatetime | None = Field(
        description="When today's session closes, null on a day with no session. From then on "
        "`closed` is true, so a page left open words nothing as today's after it."
    )
    day: TodayDayOut | None


def _sale(call: rule.Sell | rule.Trim, progress: Progress | None) -> TodaySellOut | TodayTrimOut:
    order, later, shown = None, None, None
    if isinstance(call.order, rule.MarketOrder):
        order = TodayMarketOrderOut(shares=call.order.shares, amount=_money(call.order.amount))
        shown = TodayProgressOut.of(call.order.shares, progress)
    else:
        later = call.order
    stock, held = TodayStockOut.of(call.stock), _count(call.held)
    facts, tax = TodayFactsOut.of(call.facts), TodayTaxOut.of(call.tax)
    if isinstance(call, rule.Trim):
        return TodayTrimOut(
            stock=stock,
            held=held,
            keep=call.keep,
            facts=facts,
            order=order,
            later=later,
            progress=shown,
            tax=tax,
        )
    return TodaySellOut(
        stock=stock, held=held, facts=facts, order=order, later=later, progress=shown, tax=tax
    )


def _call(call: rule.Call, progress: dict[str, Progress], day: rule.Day) -> TodayCallOut:
    found = progress.get(call.stock.isin)
    match call:
        case rule.Sell() | rule.Trim():
            return _sale(call, found)
        case rule.Buy():
            return TodayBuyOut.of(call, found, day.slot)
        case rule.Hold():
            return TodayHoldOut(
                stock=TodayStockOut.of(call.stock),
                held=_count(call.held),
                value=_money(call.held * call.facts.close),
                facts=TodayFactsOut.of(call.facts),
            )
        case rule.NoCall():
            return TodayNoCallOut(
                stock=TodayStockOut.of(call.stock),
                held=_count(call.held),
                value=_maybe_money(rule.value(call, day.prices_session)),
                why=call.why,
            )
    raise AssertionError(call)


def _since(since: store.Since | None) -> TodaySinceOut | None:
    if since is None:
        return None
    return TodaySinceOut(
        previous=since.previous,
        done=[s.symbol for s in since.done],
        partly=[s.symbol for s in since.partly],
        new=[TodayNewOut(verb=c.verb, symbol=c.stock.symbol) for c in since.new],
    )


def _day(found: store.Today) -> TodayDayOut | None:
    stored = found.stored
    if stored is None:
        return None
    day = stored.day
    progress = dict(found.progress)
    return TodayDayOut(
        trade_date=day.trade_date,
        prices_session=day.prices_session,
        built_at=stored.built_at.astimezone(IST),
        groww_synced_at=stored.groww_synced_at.astimezone(IST),
        stock_value=_money(day.stock_value),
        freed_cash=_money(day.freed_cash),
        slot=_money(day.slot),
        pool=stored.body.pool,
        most_sales=rule.MOST_SALES,
        most_buys=rule.MOST_BUYS,
        slots=rule.SLOTS,
        order_slots=rule.ORDER_SLOTS,
        most_slots=rule.MOST_SLOTS,
        trim_slots=str(rule.TRIM_SLOTS),
        sector_cap=rule.SECTOR_CAP,
        buy_rank=max(last for last, _ in rule.MOMENTUM_BANDS if rule.could_buy(last)),
        calls=[_call(c, progress, day) for c in day.calls],
        hedge=[
            TodayHedgeOut(
                symbol=h.symbol,
                name=h.name,
                quantity=_count(h.quantity),
                value=_maybe_money(
                    None
                    if h.close is None or h.close.day != day.prices_session
                    else h.quantity * h.close.price
                ),
            )
            for h in stored.body.hedge
        ],
        since=_since(found.since),
    )


@router.get("")
def today(db: Db, now: Now) -> TodayOut:
    found = store.today(db, now)
    synced: datetime | None = found.groww_synced_at
    closes_at: datetime | None = found.closes_at
    return TodayOut(
        waiting=found.waiting,
        groww_synced_at=synced,
        closed=found.closed,
        closes_at=closes_at,
        day=_day(found),
    )
