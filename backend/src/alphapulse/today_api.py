"""What Today reads: the newest stored day of calls, behind the portfolio lock, with each
order's progress from Groww's newest count. Money, prices and shares are strings.
"""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from alphapulse.clock import IST
from alphapulse.daily import rule, store
from alphapulse.daily.rule import BuyLater, CallState, NoCallWhy, Progress, Regime, SaleLater
from alphapulse.picks.charges import Side, charges
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.trendcalm.rule import Wait, long_term_from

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


def _pct(part: Decimal, whole: Decimal) -> str:
    """`part` against `whole` in percent, to two places: negative when under it."""
    return str(((part - whole) / whole * 100).quantize(PAISA))


class TodayFactsOut(BaseModel):
    rank: int | None = Field(description="Today's Trend 20 rank, null outside the pool.")
    close: str
    ema50: str
    ema200: str
    from_high: str | None = Field(description="The close against the 52-week high, percent.")
    fund_rank: int | None
    conviction_rank: int | None
    trend: int = Field(description="1 in an uptrend, -1 in a downtrend, 0 mixed.")
    atr: str | None = Field(description="The 14-day average true range, null when not stored.")
    atr_pct: str | None = Field(description="The average true range against the close, percent.")
    exit_line: str = Field(
        description="The 200-day average: once the close and the 50-day are both under it, the "
        "trend is down and the stock is sold."
    )
    exit_pct: str = Field(description="The exit line against the close, percent.")

    @classmethod
    def of(cls, facts: rule.Facts) -> "TodayFactsOut":
        atr = facts.atr
        return cls(
            rank=facts.rank,
            close=_money(facts.close),
            ema50=_money(facts.ema50),
            ema200=_money(facts.ema200),
            from_high=None if facts.from_high is None else str(facts.from_high.quantize(PAISA)),
            fund_rank=facts.fund_rank,
            conviction_rank=facts.conviction_rank,
            trend=facts.trend,
            atr=_maybe_money(atr),
            atr_pct=None if atr is None else str((atr / facts.close * 100).quantize(PAISA)),
            exit_line=_money(facts.ema200),
            exit_pct=_pct(facts.ema200, facts.close),
        )


class TodayWaitOut(BaseModel):
    quantity: str
    long_term_from: date


def _waits(waits: Sequence[Wait]) -> list[TodayWaitOut]:
    return [
        TodayWaitOut(quantity=_count(w.quantity), long_term_from=w.long_term_from) for w in waits
    ]


class TodayTaxOut(BaseModel):
    short_gain: str
    long_gain: str
    waits: list[TodayWaitOut]
    behind: str
    short: list[TodayWaitOut] = Field(
        description="Today's shares sold short-term, a purchase day at a time, with when each "
        "would turn long-term."
    )

    @classmethod
    def of(cls, tax: rule.Tax | None) -> "TodayTaxOut | None":
        if tax is None:
            return None
        return cls(
            short_gain=_money(tax.short_gain),
            long_gain=_money(tax.long_gain),
            waits=_waits(tax.waits),
            behind=_count(tax.behind),
            short=_waits(tax.short),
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
    """Only in days built before v2."""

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
    limit: str = Field(description="Today's limit, whether or not the buy is placed.")
    share_cost: str = Field(description="One share at today's limit, with its charges.")
    target: str | None = Field(
        description="The money the buy aims at: a slot less what he holds of it at the close. "
        "Null in days built before v2."
    )
    exit_from_limit_pct: str = Field(
        description="The exit line against today's limit, percent: the fall to it from a fill."
    )
    long_term_from: date = Field(
        description="The first day a sale of shares bought today is long-term."
    )
    order: TodayLimitOrderOut | None
    later: BuyLater | None
    progress: TodayProgressOut | None

    @classmethod
    def of(cls, call: rule.Buy, progress: Progress | None, trade_date: date) -> "TodayBuyOut":
        order, later, shown = None, None, None
        if isinstance(call.order, rule.LimitOrder):
            order = TodayLimitOrderOut(
                shares=call.order.shares,
                limit=_money(call.order.limit),
                amount=_money(call.order.amount),
            )
            shown = TodayProgressOut.of(call.order.shares, progress)
        else:
            later = call.order
        return cls(
            stock=TodayStockOut.of(call.stock),
            held=_count(call.held),
            facts=TodayFactsOut.of(call.facts),
            limit=_money(call.limit),
            share_cost=_money(call.limit + charges(Side.BUY, call.limit).total),
            target=_maybe_money(call.target),
            exit_from_limit_pct=_pct(call.facts.ema200, call.limit),
            long_term_from=long_term_from(trade_date),
            order=order,
            later=later,
            progress=shown,
        )


class TodayHoldOut(BaseModel):
    verb: Literal["hold"] = "hold"
    stock: TodayStockOut
    held: str
    value: str
    facts: TodayFactsOut
    short: list[TodayWaitOut] | None = Field(
        description="His shares still short-term, a purchase day at a time, with when each "
        "turns long-term. Empty when every share is long-term, null when his lots are not known."
    )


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
    isin: str
    symbol: str
    name: str
    quantity: str
    close: str | None = Field(description="Null without a close of the prices session.")
    value: str | None = Field(description="Null when `close` is.")


class TodayNewOut(BaseModel):
    verb: Literal["sell", "trim", "buy"]
    symbol: str


class TodaySinceOut(BaseModel):
    previous: date
    done: list[str]
    partly: list[str]
    new: list[TodayNewOut]


class TodayMarketOut(BaseModel):
    """The market the day was read in. Only the Nifty 500 against its average changes a call."""

    regime: Regime
    nifty500: str | None
    nifty500_ema200: str | None
    nifty500_vs_ema_pct: str | None = Field(
        description="The Nifty 500's close against its 200-day average, percent."
    )
    breadth: str | None = Field(
        description="The share of the pool whose close is over its 50-day average, percent."
    )
    breadth_line: str = Field(description="Under this breadth a rising market is narrow.")
    vix: str | None = Field(description="India VIX's latest close, context only.")
    vix_day: date | None

    @classmethod
    def of(cls, market: rule.Market | None) -> "TodayMarketOut | None":
        if market is None:
            return None
        close, average = market.nifty500, market.nifty500_ema200
        return cls(
            regime=rule.regime(market),
            nifty500=_maybe_money(close),
            nifty500_ema200=_maybe_money(average),
            nifty500_vs_ema_pct=None if close is None or average is None else _pct(close, average),
            breadth=None if market.breadth is None else str(market.breadth),
            breadth_line=str(rule.BREADTH_PCT),
            vix=_maybe_money(market.vix),
            vix_day=market.vix_day,
        )


class TodayDayOut(BaseModel):
    trade_date: date
    prices_session: date
    built_at: IstDatetime
    groww_synced_at: IstDatetime
    rule_version: int = Field(description="2 from Today v2; 1 for a day built before it.")
    stock_value: str
    freed_cash: str
    slot: str
    pool: int
    slots: int = Field(description="A slot is the stocks and freed money over this.")
    kept: int | None = Field(
        description="The stocks he keeps after today's sales, each taking a slot. Null before v2."
    )
    buy_rank: int = Field(description="The worst momentum rank a stock is bought at.")
    hold_rank: int = Field(description="A held stock is sold once its rank falls past this.")
    sector_cap: int = Field(description="The most stocks one sector holds.")
    market: TodayMarketOut | None = Field(description="Null in days built before v2.")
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
    opens_at: IstDatetime | None = Field(
        description="When today's session opens, by the stored market calendar. Null on a day "
        "with no session."
    )
    closes_at: IstDatetime | None = Field(
        description="When today's session closes, null on a day with no session. From then on "
        "`closed` is true, so a page left open words nothing as today's after it."
    )
    day: TodayDayOut | None


def _hedge_close(hedge: store.Hedge, session: date) -> Decimal | None:
    return hedge.close.price if hedge.close and hedge.close.day == session else None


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
            return TodayBuyOut.of(call, found, day.trade_date)
        case rule.Hold():
            return TodayHoldOut(
                stock=TodayStockOut.of(call.stock),
                held=_count(call.held),
                value=_money(call.held * call.facts.close),
                facts=TodayFactsOut.of(call.facts),
                short=None if call.short is None else _waits(call.short),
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
        rule_version=day.rule_version,
        stock_value=_money(day.stock_value),
        freed_cash=_money(day.freed_cash),
        slot=_money(day.slot),
        pool=stored.body.pool,
        slots=rule.SLOTS,
        kept=day.kept,
        buy_rank=rule.BUY_RANK,
        hold_rank=rule.HOLD_RANK,
        sector_cap=rule.SECTOR_CAP,
        market=TodayMarketOut.of(day.market),
        calls=[_call(c, progress, day) for c in day.calls],
        hedge=[
            TodayHedgeOut(
                isin=h.isin,
                symbol=h.symbol,
                name=h.name,
                quantity=_count(h.quantity),
                close=_maybe_money(close),
                value=_maybe_money(None if close is None else h.quantity * close),
            )
            for h in stored.body.hedge
            for close in [_hedge_close(h, day.prices_session)]
        ],
        since=_since(found.since),
    )


@router.get("")
def today(db: Db, now: Now) -> TodayOut:
    found = store.today(db, now)
    synced: datetime | None = found.groww_synced_at
    session = found.session
    return TodayOut(
        waiting=found.waiting,
        groww_synced_at=synced,
        closed=found.closed,
        opens_at=None if session is None else session.opens_at,
        closes_at=None if session is None else session.closes_at,
        day=_day(found),
    )
