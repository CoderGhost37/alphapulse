"""What the Trend 20 screen reads for a rule in `rule.RULES`: the rule, its latest published
review, its 20 members and its record, which name no holding; and, behind the portfolio lock,
what the rule means for his Groww holdings and a budget he states. Money and percents are
strings. Nothing here places an order.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from alphapulse.clock import IST
from alphapulse.holdings.broker import broker_book
from alphapulse.http_body import problems
from alphapulse.market_calendar import Calendar
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import IndexBar
from alphapulse.picks import method as picks_method
from alphapulse.picks import plan_store
from alphapulse.picks import read as picks_read
from alphapulse.picks.plan import PlanWaiting
from alphapulse.picks.plan_store import CASH_PATTERN
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.trendcalm import rule, store
from alphapulse.trendcalm.research import FINDINGS
from alphapulse.trendcalm.rule import AboveSlot, LeftWhy, NoPrice, RuleSpec, Shares, StalePrice

router = APIRouter(prefix="/api/trendcalm", tags=["trendcalm"])
# What the rule means for his own holdings, which api.py puts behind the portfolio lock.
advice_router = APIRouter(prefix="/api/trendcalm", tags=["trendcalm"])

MONEY = Decimal("0.01")


def _spec(key: str) -> RuleSpec:
    found = rule.RULES.get(key)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No rule is named {key}.")
    return found


def _no_run(spec: RuleSpec) -> HTTPException:
    return HTTPException(
        status.HTTP_404_NOT_FOUND, f"The {spec.name} job has not stored a run yet."
    )


def _money(value: Decimal) -> str:
    return str(value.quantize(MONEY))


def _quantity(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _pct(value: float | None, places: int = 1) -> str | None:
    return None if value is None else f"{value * 100:.{places}f}"


class TrendCalmConstantOut(BaseModel):
    label: str
    value: str


class TrendCalmStockOut(BaseModel):
    isin: str
    name: str
    symbol: str | None


class TrendCalmCloseOut(BaseModel):
    close: str
    close_date: date


class TrendCalmMemberOut(TrendCalmStockOut):
    since: date = Field(description="The trade session it entered at.")
    entry_price: str | None = Field(description="None until its trade session's close arrives.")
    rank: int | None = Field(
        description="Its rank at the latest review's signal. None outside the universe then."
    )
    kept_young: bool = Field(
        description="It stays only because it is under a year old and above its entry price."
    )
    r12_pct: str | None = Field(description="Its 12-month return at the signal, percent.")
    vol_pct: str | None = Field(description="Its yearly volatility at the signal, percent.")
    sector_code: str | None
    sector_name: str | None
    price: TrendCalmCloseOut | None = Field(description="Its latest stored close.")


class TrendCalmLeaverOut(TrendCalmStockOut):
    since: date
    why: LeftWhy
    rank: int | None = Field(description="Its rank. None when outside the universe.")
    keep_rank: int = Field(description="The rank it needed to stay.")


class TrendCalmReviewOut(BaseModel):
    rule_version: int = Field(description="The rule's version when it was published.")
    trade_date: date
    signal_date: date
    published_at: IstDatetime
    open: bool = Field(description="True until the trade session's closes arrive.")
    universe_size: int
    eligible: int


class TrendCalmNextOut(BaseModel):
    signal_date: date
    trade_date: date


class TrendCalmPeriodOut(BaseModel):
    key: str
    start: date
    end: date
    rule: str = Field(description="After charges and tax, percent a year.")
    gross: str = Field(description="Before charges and tax, percent a year.")
    nifty: str
    basket: str = Field(description="The equal weight of the universe, no costs.")


class TrendCalmFallsOut(BaseModel):
    rule: str
    gross: str
    nifty: str
    basket: str


class TrendCalmYearOut(BaseModel):
    year: int
    rule: str
    nifty: str


class TrendCalmPointOut(BaseModel):
    day: date
    rule: str
    nifty: str


class TrendCalmSoldOut(BaseModel):
    rule: str
    rule_pct: str
    nifty: str
    nifty_pct: str


class TrendCalmStartsOut(BaseModel):
    years: int
    count: int
    in_profit: int
    ahead: int
    median_rule: str | None
    median_nifty: str | None
    worst_rule: str | None
    worst_nifty: str | None
    worst_gap: str | None
    best_gap: str | None


class TrendCalmPairOut(BaseModel):
    months: list[int]
    marked: str
    sold: str
    worst_fall: str
    own: bool


class TrendCalmSmallOut(BaseModel):
    amount: str
    marked_pct: str
    sold: str
    sold_pct: str
    charges_before_final: str
    charges_total: str
    tax_total: str
    worst_fall: str
    fell_to: str = Field(description="What the book fell to at its worst, from this amount.")


class TrendCalmFixesOut(BaseModel):
    ticks: int
    actions: int
    demergers: int


class TrendCalmRecordOut(BaseModel):
    label: str
    first_trade: date
    last_session: date
    years: str
    start_amount: str
    reviews: int
    fixes: TrendCalmFixesOut
    chart: list[TrendCalmPointOut] = Field(description="Month-end values, in rupees.")
    periods: list[TrendCalmPeriodOut]
    worst_fall: TrendCalmFallsOut
    calendar_years: list[TrendCalmYearOut]
    years_ahead: int
    sold: TrendCalmSoldOut = Field(description="Everything sold and taxed on the last session.")
    charges_before_final: str
    tax_before_final: str
    charges_total: str = Field(description="With the final sale.")
    tax_total: str = Field(description="With the final sale.")
    orders: int
    orders_a_year: str
    starts: list[TrendCalmStartsOut]
    month_pairs: list[TrendCalmPairOut]
    small: TrendCalmSmallOut


class TrendCalmWaitingOut(BaseModel):
    signal_date: date
    trade_date: date
    prices_of: date = Field(description="The session whose closes it waits for.")


class TrendCalmFirstOut(BaseModel):
    published_on: date = Field(description="The IST day the list was first published here.")
    review_date: date = Field(description="The trade session of the first review stored.")


class TrendCalmPoolOut(BaseModel):
    words: str = Field(
        description='The stocks the latest review picked from, to follow "the": "200 most traded".'
    )
    above: str | None = Field(
        description='The more traded stocks the pool skips, to follow "the". None when it '
        "skips none."
    )


class TrendCalmNotesOut(BaseModel):
    """What the research found about this rule, each shown beside what it qualifies."""

    pool: str | None = Field(description="Beside the exact rule.")
    members: str | None = Field(description="Beside the members.")
    record: str | None = Field(description="Beside the record's headline figures.")
    fall: str | None = Field(description="Beside the record's worst fall.")


class TrendCalmOilOut(BaseModel):
    month: str = Field(description="The latest month FRED has both series for, as YYYY-MM.")
    year_before: str = Field(description="The month a year before it, as YYYY-MM.")
    ratio: float = Field(
        description="A barrel of Brent in rupees, the month's average over the year before's."
    )


class TrendCalmOut(BaseModel):
    rule: str = Field(description="The rule's key.")
    name: str
    pool: TrendCalmPoolOut
    notes: TrendCalmNotesOut
    shared: list[str] = Field(
        description="The ISINs of the members that the other rule's latest review holds too."
    )
    shared_with: str = Field(description="The other rule's name.")
    oil: TrendCalmOilOut | None = Field(
        description="Brent in rupees against a year earlier. None when FRED has no month with "
        "both series and the year before."
    )
    rule_version: int = Field(description="The rule's version today.")
    rule_text: list[str]
    constants: list[TrendCalmConstantOut]
    review: TrendCalmReviewOut
    next_review: TrendCalmNextOut
    members: list[TrendCalmMemberOut]
    entrants: list[TrendCalmStockOut]
    leavers: list[TrendCalmLeaverOut]
    record: TrendCalmRecordOut
    caveats: list[str]
    taken_at: IstDatetime
    restated: bool = Field(
        description="A fresh replay's list differs from the published review: prices, sectors "
        "or the rule changed since it was published."
    )
    first_published: TrendCalmFirstOut | None
    waiting: TrendCalmWaitingOut | None = Field(
        description="A review that cannot go on until a session's closes are all stored."
    )


def _stock(found: dict[str, store.Named], isin: str) -> dict[str, Any]:
    named = found.get(isin)
    return {
        "isin": isin,
        "name": named.name if named else isin,
        "symbol": named.symbol if named else None,
    }


def _price(close: rule.Close | None) -> TrendCalmCloseOut | None:
    return (
        None if close is None else TrendCalmCloseOut(close=str(close.price), close_date=close.day)
    )


def _record(record: dict[str, Any]) -> TrendCalmRecordOut:
    found = {key: value for key, value in record.items() if key not in ("caveats", "waiting")}
    found["periods"] = [{**p, "start": p["from"], "end": p["to"]} for p in record["periods"]]
    return TrendCalmRecordOut.model_validate(found)


def _pool(spec: RuleSpec, size: int) -> TrendCalmPoolOut:
    """The pool of a review that picked from `size` stocks."""
    return TrendCalmPoolOut(words=rule.pool_words(spec, size), above=rule.above_words(spec))


def _oil(db: Db) -> TrendCalmOilOut | None:
    found = store.oil_reading(db)
    if found is None:
        return None
    return TrendCalmOilOut(
        month=f"{found.month:%Y-%m}", year_before=f"{found.year_before:%Y-%m}", ratio=found.ratio
    )


RuleKey = Annotated[str, Query(alias="rule", description="A rule's key: `trend20` or `midcap20`.")]


@router.get("", responses=problems(404))
def trendcalm(db: Db, now: Now, key: RuleKey = rule.TREND20.key) -> TrendCalmOut:
    """A rule, its latest published review with its 20 members, the stocks that came and
    went, and the record. Names no holding. 404 for a key that names no rule, and before the
    rule's first run.
    """
    spec = _spec(key)
    run = store.latest_run(db, spec)
    row = store.latest_review(db, spec)
    if run is None or row is None:
        raise _no_run(spec)
    latest = store.as_review(row)
    other = rule.other(spec)
    theirs = store.latest_members(db, other)
    notes = FINDINGS[spec.key].notes
    isins = sorted(
        {m.isin for m in latest.members} | {x.isin for x in latest.leavers} | set(latest.entrants)
    )
    found = store.named(db, isins)
    prices = store.closes(db, [m.isin for m in latest.members], now)
    signal, trade = rule.next_review(latest.signal, load_calendar(db))
    start = store.starting_point(db, spec)
    return TrendCalmOut(
        rule=spec.key,
        name=spec.name,
        pool=_pool(spec, latest.universe),
        notes=TrendCalmNotesOut(
            pool=notes.pool, members=notes.members, record=notes.record, fall=notes.fall
        ),
        shared=[m.isin for m in latest.members if m.isin in theirs],
        shared_with=other.name,
        oil=_oil(db),
        rule_text=rule.rule_text(spec),
        constants=[TrendCalmConstantOut(label=a, value=b) for a, b in rule.constants_text(spec)],
        rule_version=rule.RULE_VERSION,
        review=TrendCalmReviewOut(
            rule_version=row.members.get("rule_version", rule.RULE_VERSION),
            trade_date=row.trade_date,
            signal_date=row.signal_date,
            published_at=row.published_at,
            open=row.open,
            universe_size=row.universe_size,
            eligible=latest.eligible,
        ),
        next_review=TrendCalmNextOut(signal_date=signal, trade_date=trade),
        members=[
            TrendCalmMemberOut(
                **_stock(found, m.isin),
                since=m.entered,
                entry_price=None if m.entry_price is None else str(m.entry_price),
                rank=m.rank,
                kept_young=m.kept_young,
                r12_pct=_pct(m.r12),
                vol_pct=_pct(m.vol),
                sector_code=found[m.isin].sector_code if m.isin in found else None,
                sector_name=found[m.isin].sector_name if m.isin in found else None,
                price=_price(prices.get(m.isin)),
            )
            for m in latest.members
        ],
        entrants=[TrendCalmStockOut(**_stock(found, isin)) for isin in latest.entrants],
        leavers=[
            TrendCalmLeaverOut(
                **_stock(found, x.isin),
                since=x.entered,
                why=x.why,
                rank=x.rank,
                keep_rank=x.keep_rank,
            )
            for x in latest.leavers
        ],
        record=_record(run.record),
        caveats=list(run.record.get("caveats", [])),
        taken_at=run.taken_at,
        restated=run.restated,
        first_published=None
        if start is None
        else TrendCalmFirstOut(
            published_on=start.published_at.astimezone(IST).date(), review_date=start.trade_date
        ),
        waiting=_waiting(db, spec),
    )


class TrendCalmAdviceIn(BaseModel):
    rule: str = Field(default=rule.TREND20.key, description="A rule's key.")
    budget: str = Field(
        pattern=CASH_PATTERN,
        description="The rupees he gives this rule, above 0, with at most twelve whole digits "
        "and two decimal places.",
        examples=["150000"],
    )


class TrendCalmReasonOut(BaseModel):
    signal_date: date = Field(description="The signal session the ranks and return are at.")
    kept_young: bool = Field(
        description="It stays only because it is under a year old and above its entry price."
    )
    rank: int | None = Field(description="None outside the universe at the signal.")
    r12_pct: str | None
    universe_size: int


class TrendCalmBuyOut(TrendCalmStockOut):
    reason: TrendCalmReasonOut
    price: TrendCalmCloseOut | None
    sizing: Literal["shares", "above_slot", "no_price", "stale_price", "not_sized"] = Field(
        description="not_sized outside the days orders are sized in; stale_price when its "
        "latest close is older than the session before the latest stored one."
    )
    shares: int | None
    amount: str | None
    charges: str | None = Field(description="Estimated charges on the buy.")


class TrendCalmHeldOut(TrendCalmStockOut):
    reason: TrendCalmReasonOut
    price: TrendCalmCloseOut | None
    quantity: str = Field(description="His shares at Groww's latest sync, as a fact.")


class TrendCalmWaitOut(BaseModel):
    quantity: str
    bought: date
    long_term_from: date = Field(description="The first day a sale of these is long-term.")


class TrendCalmOwnOut(BaseModel):
    sell_now: str = Field(
        description="His shares that are long-term already, or at or below their buy price."
    )
    waits: list[TrendCalmWaitOut] = Field(
        description="His lots under a year old and above their buy price, oldest first."
    )
    behind: str = Field(
        description="His shares bought after a lot that waits and not in profit themselves. "
        "A demat sells the oldest shares first, so they cannot be sold before it."
    )


class TrendCalmLeftOut(TrendCalmStockOut):
    since: date
    left_on: date
    why: LeftWhy
    rank: int | None
    keep_rank: int
    price: TrendCalmCloseOut | None
    quantity: str | None = Field(description="His shares at Groww's latest sync. None: none.")
    fund_rank: int | None = Field(description="Its rank when Fund picks lists it in its top 35.")
    pending: bool = Field(description="It leaves at a review still to trade, on left_on.")
    own: TrendCalmOwnOut | None = Field(
        description="The rule's exits read from his own lots. None when he holds none, when it "
        "is still to leave, when his imported trades do not account for the shares Groww "
        "shows, or when no current close says whether a lot under a year old is in profit."
    )


class TrendCalmAdviceOut(BaseModel):
    pool: TrendCalmPoolOut
    shared: list[str] = Field(
        description="The ISINs among the buys, the held and the left that the other rule's "
        "latest review holds."
    )
    budget: str
    slot: str = Field(description="The budget over 20.")
    sizing: bool = Field(
        description="True in the 30 days from the latest review's trade, once Groww has synced "
        "his whole book since the previous session."
    )
    sizes_until: date | None = Field(
        description="The last day the sizes are good for: the window's end, or sooner the last "
        "day Groww's sync counts as fresh. None when nothing is sized."
    )
    in_window: bool = Field(description="Today is in the 30 days from the review's trade.")
    groww_waiting: PlanWaiting | None = Field(
        description="Why Groww's holdings are not his whole book today, so nothing is sized."
    )
    upcoming_trade: date | None = Field(
        description="The trade session of a published review still to trade. None otherwise."
    )
    waiting: TrendCalmWaitingOut | None = Field(
        description="A review that cannot go on until a session's closes are all stored."
    )
    review_date: date
    window_ends: date = Field(description="The last day orders are sized on.")
    next_review: date
    holdings_as_of: date | None = Field(description="Groww's latest sync. None before the first.")
    groww_synced_at: IstDatetime | None
    buys: list[TrendCalmBuyOut]
    held: list[TrendCalmHeldOut]
    left: list[TrendCalmLeftOut]
    buy_amount: str = Field(description="The sized buys at their closes.")
    buy_charges: str


def _reason(m: rule.Member, review: rule.Review) -> TrendCalmReasonOut:
    return TrendCalmReasonOut(
        signal_date=review.signal,
        rank=m.rank,
        r12_pct=_pct(m.r12),
        universe_size=review.universe,
        kept_young=m.kept_young,
    )


def _own(own: rule.Own | None) -> TrendCalmOwnOut | None:
    if own is None:
        return None
    return TrendCalmOwnOut(
        sell_now=_quantity(own.sell_now),
        behind=_quantity(own.behind),
        waits=[
            TrendCalmWaitOut(
                quantity=_quantity(w.quantity), bought=w.bought, long_term_from=w.long_term_from
            )
            for w in own.waits
        ],
    )


def _sizes_until(advice: rule.Advice, synced_on: date | None, calendar: Calendar) -> date | None:
    """The last day the sizes hold: the window's end, or sooner the last day Groww's sync still
    counts as his book, the next session after it.
    """
    if not advice.sizing or synced_on is None:
        return None
    return min(advice.window_ends, calendar.next_trading_day(synced_on))


def _waiting(db: Db, spec: RuleSpec) -> TrendCalmWaitingOut | None:
    run = store.latest_run(db, spec)
    found = None if run is None else run.record.get("waiting")
    return None if found is None else TrendCalmWaitingOut.model_validate(found)


def _fresh_from(db: Db, now: datetime, calendar: Calendar) -> date | None:
    """The oldest close a buy is sized from: the session before the latest stored one, and
    never older than the session before the latest the calendar says has closed, so a stalled
    price feed does not leave old closes looking current. On a trade day's morning the latest
    closed session is the day before, so its close still sizes.
    """
    days = list(
        db.scalars(
            select(IndexBar.day)
            .where(IndexBar.index_code == rule.SESSION_INDEX)
            .order_by(IndexBar.day.desc())
            .limit(2)
        )
    )
    stored = days[-1] if days else None
    at = now.astimezone(IST)
    today = calendar.session(at.date())
    closed = (
        at.date()
        if today is not None and at >= today.closes_at
        else calendar.previous_trading_day(at.date())
    )
    by_calendar = calendar.previous_trading_day(closed)
    return by_calendar if stored is None else max(stored, by_calendar)


def _fund_ranks(db: Db) -> dict[str, int]:
    month = picks_read.current_month(db)
    if month is None:
        return {}
    ranked = picks_read.consensus_of(db, month).ranked[: picks_method.EXIT_RANK]
    return {r.stock.isin: r.rank for r in ranked}


@advice_router.post("/advice", responses=problems(404, 422))
def trendcalm_advice(body: TrendCalmAdviceIn, db: Db, now: Now) -> TrendCalmAdviceOut:
    """What a rule's latest review means for his Groww holdings and the budget he states: what
    to buy in the 30 days from a review, what he already holds, and every stock that left which
    he still holds, read from his own buy dates where his imported trades give them. Each rule
    counts his whole Groww book as its own. A read that takes a body, so the amount stays out
    of URLs and logs.
    """
    spec = _spec(body.rule)
    budget = Decimal(body.budget)
    if budget <= 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The budget is above 0.")
    row = store.latest_review(db, spec)
    if row is None:
        raise _no_run(spec)
    latest = store.as_review(row)
    broker = broker_book(db)
    book = picks_read.stock_book(db, broker)
    holdings = {h.isin: h.quantity for h in book.stocks}
    leavers = store.stored_leavers(db, spec)
    isins = sorted({m.isin for m in latest.members} | {x.leaver.isin for x in leavers})
    prices = store.closes(db, isins, now)
    today = now.astimezone(IST).date()
    calendar = load_calendar(db)
    waiting = plan_store.groww_waiting(db, broker, today)
    left = {x.leaver.isin for x in leavers}
    lots = store.own_lots(
        db, broker, {h.isin: h.instrument_id for h in book.stocks if h.isin in left}, today
    )
    advice = rule.advise(
        latest,
        leavers,
        holdings,
        prices,
        budget,
        today,
        _fund_ranks(db),
        book_known=waiting is None,
        fresh_from=_fresh_from(db, now, calendar),
        lots=lots,
    )
    found = store.named(db, isins)
    _, trade = rule.next_review(latest.signal, calendar)
    buys = []
    for line in advice.buys:
        sizing: Literal["shares", "above_slot", "no_price", "stale_price", "not_sized"]
        match line.sizing:
            case Shares():
                sizing = "shares"
            case AboveSlot():
                sizing = "above_slot"
            case NoPrice():
                sizing = "no_price"
            case StalePrice():
                sizing = "stale_price"
            case _:
                sizing = "not_sized"
        sized = line.sizing if isinstance(line.sizing, Shares) else None
        buys.append(
            TrendCalmBuyOut(
                **_stock(found, line.member.isin),
                reason=_reason(line.member, latest),
                price=_price(line.close),
                sizing=sizing,
                shares=None if sized is None else sized.shares,
                amount=None if sized is None else _money(sized.amount),
                charges=None if sized is None else _money(sized.charges),
            )
        )
    listed = (
        {line.member.isin for line in advice.buys}
        | {line.member.isin for line in advice.held}
        | {line.leaver.isin for line in advice.left}
    )
    return TrendCalmAdviceOut(
        pool=_pool(spec, latest.universe),
        shared=sorted(listed & store.latest_members(db, rule.other(spec))),
        budget=_money(advice.budget),
        slot=_money(advice.slot),
        sizing=advice.sizing,
        sizes_until=_sizes_until(advice, book.as_of, calendar),
        in_window=advice.in_window,
        groww_waiting=waiting,
        upcoming_trade=latest.trade if today < latest.trade else None,
        waiting=_waiting(db, spec),
        review_date=advice.review_trade,
        window_ends=advice.window_ends,
        next_review=trade,
        holdings_as_of=book.as_of,
        groww_synced_at=None if broker is None else broker.synced_at,
        buys=buys,
        held=[
            TrendCalmHeldOut(
                **_stock(found, line.member.isin),
                reason=_reason(line.member, latest),
                price=_price(line.close),
                quantity=_quantity(line.quantity),
            )
            for line in advice.held
        ],
        left=[
            TrendCalmLeftOut(
                **_stock(found, line.leaver.isin),
                since=line.leaver.entered,
                left_on=line.left_on,
                why=line.leaver.why,
                rank=line.leaver.rank,
                keep_rank=line.leaver.keep_rank,
                price=_price(line.close),
                quantity=None if line.quantity is None else _quantity(line.quantity),
                fund_rank=line.fund_rank,
                pending=line.pending,
                own=_own(line.own),
            )
            for line in advice.left
        ],
        buy_amount=_money(advice.buy_amount),
        buy_charges=_money(advice.buy_charges),
    )
