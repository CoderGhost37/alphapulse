"""Today's calls: the `daily_calls` job that builds one day, and the read behind
`GET /api/today`.

A day is built once, when Groww has synced that morning and the previous session's closes are
stored, and never again, so the orders do not move while he places them. Each call's progress
is worked out when read, from Groww's newest count against the count the day was built from.

The money earlier sales freed is an estimate: Groww's cash cannot be read, so each day carries
the last day's estimate forward by the counts Groww shows changed since. It is stored with the
day, so the next day starts from it. Since v2 it only adds to the book a slot is cut from: no
buy waits for it, and he types on Today the money he puts in.

The day also stores the market it was read in: the Nifty 500 against its 200-day average, the
pool's breadth over its 50-day averages, and India VIX.
"""

import hashlib
import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from enum import StrEnum

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.daily import rule
from alphapulse.daily.rule import Buy, CallState, Input, Progress, Sell, Stock, Trim
from alphapulse.holdings.broker import BrokerBook, broker_book
from alphapulse.jobs.job import JobContext
from alphapulse.ledger.actions import pending
from alphapulse.market_calendar import Calendar, MarketSession
from alphapulse.market_calendar_store import load_calendar
from alphapulse.maths import ema
from alphapulse.models import CorporateAction, DailyDay, HoldingSnapshot, Instrument
from alphapulse.models.enums import AssetClass, CorporateActionType, Source
from alphapulse.picks import plan_store
from alphapulse.picks import read as picks
from alphapulse.stored_bars import index_daily_bars
from alphapulse.trendcalm import rule as trend
from alphapulse.trendcalm import store as trends
from alphapulse.watchlist.readings import Reading, readings

PAISA = Decimal("0.01")
# A count that moves for one of these is not a trade.
COUNT_ACTIONS = tuple(CorporateActionType)
# Groww credits a demerged company's shares some time after the ex-date: its count is not
# trusted for this many sessions from it.
DEMERGER_CREDIT_SESSIONS = 30
# The `daily_calls` job's last run starts at the session's close (`jobs/registry.py`): a build
# that starts this soon after it still counts, and none later, since no order can go in today.
BUILD_GRACE = timedelta(minutes=5)
BREADTH_EMA = 50
MARKET_EMA = 200
NIFTY500 = "NIFTY 500"
VIX = "INDIA VIX"
_LOCK_KEY = int.from_bytes(
    hashlib.blake2b(b"alphapulse.daily_calls", digest_size=8).digest(), "big", signed=True
)


class DayWaiting(StrEnum):
    """Why today's calls are not built."""

    NOT_TRADING_DAY = "not_trading_day"
    NO_GROWW_SYNC = "no_groww_sync"
    GROWW_NOT_TODAY = "groww_not_today"
    # Groww listed a holding the sync could not save, such as an ISIN the app does not know.
    INCOMPLETE_GROWW_SYNC = "incomplete_groww_sync"
    # The previous session's closes are not stored for enough of the Nifty 500.
    NO_PRICES = "no_prices"
    # Every condition holds, and the job builds the day on its next run.
    NOT_BUILT = "not_built"
    # Today's session has closed and the day was not built: no calls today.
    MISSED = "missed"


@dataclass(frozen=True)
class Hedge:
    """Gold and silver ETFs he holds: shown with their value, never called."""

    isin: str
    symbol: str
    name: str
    quantity: Decimal
    close: trend.Close | None


@dataclass(frozen=True)
class Body:
    """What `daily_day.body` holds."""

    day: rule.Day
    # How many stocks today's Trend 20 board ranks.
    pool: int
    hedge: tuple[Hedge, ...]
    # Groww's count of every holding the day was built from, by instrument id.
    counts: dict[int, Decimal]
    # Each held stock in the pool, by ISIN: its place by traded value, 1 the most traded, out
    # of `pool`. Context for the drop-out alert only; empty in days built before 31 Dec 2026.
    traded: dict[str, int] = field(default_factory=dict)


_BODY = TypeAdapter(Body)


@dataclass(frozen=True)
class Stored:
    id: int
    built_at: datetime
    groww_synced_at: datetime
    body: Body

    @property
    def day(self) -> rule.Day:
        return self.body.day


def _stored(row: DailyDay) -> Stored:
    return Stored(row.id, row.built_at, row.groww_synced_at, _BODY.validate_python(row.body))


def called_isins(session: Session) -> list[str]:
    """Every stock the newest stored day has a call for, in the rule's order, then his gold and
    silver ETFs. Read from the stored body as it is, so a day the feed could not parse never
    stops the feed.
    """
    body = session.scalars(select(DailyDay.body).order_by(DailyDay.trade_date.desc()).limit(1))
    stored = body.first() or {}
    calls = stored.get("day", {}).get("calls", [])
    return [c["stock"]["isin"] for c in calls] + [h["isin"] for h in stored.get("hedge", [])]


def _lock(session: Session) -> None:
    session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))


def _ready(
    session: Session, calendar: Calendar, today: date, broker: BrokerBook | None
) -> BrokerBook | DayWaiting:
    """Groww's book when today's day can be built from it, else why not."""
    if not calendar.is_trading_day(today):
        return DayWaiting.NOT_TRADING_DAY
    if broker is None:
        return DayWaiting.NO_GROWW_SYNC
    if broker.as_of < today:
        return DayWaiting.GROWW_NOT_TODAY
    if plan_store.unsaved(session, broker):
        return DayWaiting.INCOMPLETE_GROWW_SYNC
    last = trends.latest_session(session, trends.universe(session))
    if last is None or last < calendar.previous_trading_day(today):
        return DayWaiting.NO_PRICES
    return broker


def _hours(calendar: Calendar, now: datetime) -> MarketSession | None:
    """The session of `now`'s IST day, None on a day with none."""
    return calendar.session(now.astimezone(IST).date())


def _missed(calendar: Calendar, now: datetime) -> bool:
    """Whether today's session closed more than `BUILD_GRACE` before `now`."""
    found = _hours(calendar, now)
    return found is not None and now > found.closes_at + BUILD_GRACE


def _counts(broker: BrokerBook) -> dict[int, Decimal]:
    return {i: s.quantity for i, s in broker.snapshots.items() if s.quantity > 0}


def _closing(day: date) -> datetime:
    return datetime.combine(day, time(23, 59), IST)


@dataclass(frozen=True)
class Ranked:
    board: trend.Board
    # The stocks of the universe, or held, the board could not rank for their history: under a
    # year of sessions, or an unclean year. Not those too cheap to rank, which are outside it.
    unranked: frozenset[str]
    # The share of the pool whose close is over its 50-day average, percent.
    breadth: Decimal | None = None


def _ema_last(series: Sequence[float], period: int) -> float:
    """The last EMA of `series` without its gaps, seeded with the first `period` mean; NaN
    when it has fewer values. A statistic of the breadth, so a float.
    """
    values = [v for v in series if not math.isnan(v)]
    if len(values) < period:
        return math.nan
    found = sum(values[:period]) / period
    alpha = 2 / (period + 1)
    for v in values[period:]:
        found += alpha * (v - found)
    return found


def _breadth(history: trend.History, board: trend.Board) -> Decimal | None:
    """The share of the board's pool whose latest close is over its 50-day average, percent."""
    if not board.standings:
        return None
    last = len(history.days) - 1
    above = 0
    for standing in board.standings:
        k = history.stock[standing.isin]
        close = history.value[k][last]
        ema = _ema_last(history.close[k], BREADTH_EMA)
        if not math.isnan(ema) and not math.isnan(close) and close > ema:
            above += 1
    return (Decimal(above) * 100 / Decimal(len(board.standings))).quantize(Decimal("0.1"))


def _board(session: Session, prices_session: date, held: Collection[trends.Stock]) -> Ranked:
    """Today's Trend 20 board, on the same cleaned closes the Trend 20 job ranks, read with the
    held stocks outside its universe so their history is judged the same way.
    """
    universe = trends.universe(session)
    members = {s.isin for s in universe}
    stocks = [*universe, *(s for s in held if s.isin not in members)]
    days, _ = trends.sessions(session, prices_session)
    history = trend.history(days, trends.bars(session, stocks, days), trends.demergers(session))
    last = len(days) - 1
    eligible = [m for m in trend.measures(history, [last]).get(last, []) if m.isin in members]
    clean = {m.isin for m in trend.measures(history, [last], min_price=0).get(last, [])}
    board = trend.board(eligible, trend.TREND20)
    unranked = frozenset(s.isin for s in stocks if s.isin not in clean)
    return Ranked(board, unranked, _breadth(history, board))


def _market(session: Session, prices_session: date, breadth: Decimal | None) -> rule.Market:
    """The Nifty 500 against its 200-day average at the close of `prices_session`, the pool's
    breadth, and India VIX's latest close, which may be older.
    """
    bars = index_daily_bars(session, NIFTY500, prices_session)
    close = average = None
    if bars and bars[-1].day == prices_session and len(bars) >= MARKET_EMA:
        close = bars[-1].close
        average = ema([b.close for b in bars], MARKET_EMA)[-1].value
    vix = index_daily_bars(session, VIX, prices_session, sessions=1)
    return rule.Market(
        close,
        average,
        breadth,
        vix[-1].close if vix else None,
        vix[-1].day if vix else None,
    )


def _stocks(session: Session, book: picks.StockBook, ranked: Ranked) -> list[tuple[Stock, Decimal]]:
    """Every stock he holds and every stock on the board that could be bought, with his
    shares of it.
    """
    held = {h.isin: h for h in book.stocks}
    wanted = set(held) | {s.isin for s in ranked.board.standings if rule.could_buy(s.rank)}
    rows = session.execute(
        select(Instrument.id, Instrument.isin, Instrument.symbol, Instrument.name).where(
            Instrument.isin.in_(wanted)
        )
    ).all()
    sectors = trends.sectors(session, [trends.Stock(i, isin) for i, isin, _, _ in rows])
    return [
        (
            Stock(isin, i, symbol or name, name, sectors.get(isin)),
            held[isin].quantity if isin in held else Decimal(0),
        )
        for i, isin, symbol, name in sorted(rows, key=lambda r: r.isin)
    ]


def _fund_ranks(session: Session) -> tuple[dict[str, int], dict[str, int]]:
    """Each stock's fund consensus rank and its conviction rank, by ISIN."""
    month = picks.current_month(session)
    consensus = {}
    if month is not None:
        consensus = {r.stock.isin: r.rank for r in picks.consensus_of(session, month).ranked}
    conviction = picks.fund_conviction(session)
    bought = (
        {}
        if conviction is None
        else {r.conviction.stock.isin: r.conviction.rank for r in conviction.stocks}
    )
    return consensus, bought


def _moved(
    session: Session,
    calendar: Calendar,
    ids: Collection[int],
    after: date,
    through: date,
    account: int | None,
) -> set[int]:
    """The instruments whose price or count may not be on one basis: a split, bonus or demerger
    ex after `after` and by `through`; a company demerged into one whose shares may be credited
    in that window; or, with `account`, one that waits to be entered.
    """
    found = set(plan_store.split_days(session, ids, after, through, COUNT_ACTIONS))
    credited = after
    for _ in range(DEMERGER_CREDIT_SESSIONS):
        credited = calendar.previous_trading_day(credited)
    children = session.scalars(
        select(CorporateAction.child_instrument_id).where(
            CorporateAction.type == CorporateActionType.DEMERGER,
            CorporateAction.child_instrument_id.in_(ids),
            CorporateAction.ex_date > credited,
            CorporateAction.ex_date <= through,
        )
    )
    found |= {i for i in children if i is not None}
    if account is not None:
        found |= {i for i in ids if pending(session, i, accounts=[account], today=through)}
    return found


def _inputs(
    session: Session,
    calendar: Calendar,
    broker: BrokerBook,
    book: picks.StockBook,
    ranked: Ranked,
    prices_session: date,
    today: date,
) -> list[Input]:
    stocks = _stocks(session, book, ranked)
    ids = [s.instrument_id for s, _ in stocks]
    read: Mapping[int, Reading | None] = readings(session, ids, prices_session)
    consensus, conviction = _fund_ranks(session)
    basis = plan_store.basis_day(calendar, prices_session, broker.as_of)
    moved = _moved(session, calendar, ids, basis, today, broker.account.id)
    lots = trends.own_lots(
        session, broker, {s.isin: s.instrument_id for s, held in stocks if held > 0}, today
    )
    # NSE sets a stock's tick for the month from its last close of the month before.
    month_closes = trends.closes(
        session, [s.isin for s, _ in stocks], _closing(today.replace(day=1) - timedelta(days=1))
    )
    inputs = []
    for stock, held in stocks:
        reading = read.get(stock.instrument_id)
        standing = ranked.board.by_isin.get(stock.isin)
        inputs.append(
            Input(
                stock=stock,
                held=held,
                close=None
                if reading is None
                else trend.Close(reading.latest.day, reading.latest.close),
                ema50=None if reading is None else reading.ema[50].value,
                ema200=None if reading is None else reading.ema[200].value,
                from_high=None if reading is None else reading.range_52w.from_high,
                rank=None if standing is None else standing.rank,
                month_close=None
                if stock.isin not in month_closes
                else month_closes[stock.isin].price,
                fund_rank=consensus.get(stock.isin),
                conviction_rank=conviction.get(stock.isin),
                corporate_action=stock.instrument_id in moved,
                eligible=stock.isin not in ranked.unranked,
                lots=lots.get(stock.isin),
                atr=None if reading is None else reading.atr.value,
            )
        )
    return inputs


def _hedge(session: Session, broker: BrokerBook, prices_session: date) -> tuple[Hedge, ...]:
    rows = session.scalars(
        select(Instrument).where(
            Instrument.id.in_(_counts(broker)), Instrument.asset_class != AssetClass.EQUITY
        )
    ).all()
    closes = trends.closes(session, [r.isin for r in rows], _closing(prices_session))
    return tuple(
        Hedge(
            r.isin, r.symbol or r.name, r.name, broker.snapshots[r.id].quantity, closes.get(r.isin)
        )
        for r in sorted(rows, key=lambda r: r.symbol or r.name)
    )


def _closes(session: Session, ids: Collection[int], on: date) -> dict[int, trend.Close]:
    """Each instrument's latest close by the end of `on`, with its own day."""
    rows = session.execute(select(Instrument.id, Instrument.isin).where(Instrument.id.in_(ids)))
    by_isin = {isin: i for i, isin in rows}
    closes = trends.closes(session, list(by_isin), _closing(on))
    return {by_isin[isin]: close for isin, close in closes.items()}


def _session_of(calendar: Calendar, synced_at: datetime) -> date:
    """The last session whose close a Groww sync at `synced_at` shows the trades of."""
    local = synced_at.astimezone(IST)
    found = calendar.session(local.date())
    if found is not None and local >= found.closes_at:
        return found.day
    return calendar.previous_trading_day(local.date())


def _syncs(
    session: Session, broker: BrokerBook, since: date
) -> list[tuple[date, datetime, dict[int, Decimal]]]:
    """Groww's last sync of each IST day from `since` to before the book's, with its counts."""
    rows = session.execute(
        select(
            HoldingSnapshot.as_of,
            HoldingSnapshot.instrument_id,
            HoldingSnapshot.quantity,
            HoldingSnapshot.fetched_at,
        ).where(
            HoldingSnapshot.source == Source.GROWW,
            HoldingSnapshot.account_id == broker.account.id,
            HoldingSnapshot.as_of >= since,
            HoldingSnapshot.as_of < broker.as_of,
            HoldingSnapshot.instrument_id.is_not(None),
        )
    ).all()
    days: dict[date, tuple[datetime, dict[int, Decimal]]] = {}
    for as_of, instrument_id, quantity, fetched_at in rows:
        at, counts = days.setdefault(as_of, (fetched_at, {}))
        if quantity > 0 and instrument_id is not None:
            counts[instrument_id] = quantity
        days[as_of] = (max(at, fetched_at), counts)
    return [(d, *days[d]) for d in sorted(days)]


def stored_on(session: Session, trade_date: date) -> Stored | None:
    """The day stored for `trade_date`, as it was built."""
    row = session.scalars(select(DailyDay).where(DailyDay.trade_date == trade_date)).first()
    return None if row is None else _stored(row)


def previous(session: Session, before: date) -> Stored | None:
    """The newest day stored before `before`."""
    return _previous(session, before)


def _previous(session: Session, before: date) -> Stored | None:
    row = session.scalars(
        select(DailyDay)
        .where(DailyDay.trade_date < before)
        .order_by(DailyDay.trade_date.desc())
        .limit(1)
    ).first()
    return None if row is None else _stored(row)


def _reissued(
    before: Collection[int],
    after: Collection[int],
    moved: Collection[int],
    symbols: Mapping[int, str | None],
) -> set[int]:
    """A split that gives a stock a new ISIN shows as one holding gone and another of its
    symbol new in one step. When either has the action, neither count moved for a trade.
    """
    gone = [i for i in before if i not in after]
    new = [i for i in after if i not in before]
    return {
        i
        for old in gone
        for fresh in new
        if symbols.get(old) is not None
        and symbols.get(old) == symbols.get(fresh)
        and (old in moved or fresh in moved)
        for i in (old, fresh)
    }


def _symbols(session: Session, ids: Collection[int]) -> dict[int, str | None]:
    rows = session.execute(select(Instrument.id, Instrument.symbol).where(Instrument.id.in_(ids)))
    return {i: symbol for i, symbol in rows}


def _recounted(
    session: Session,
    calendar: Calendar,
    ids: Collection[int],
    before: Mapping[int, Decimal],
    after: Mapping[int, Decimal],
    since: date,
    through: date,
) -> set[int]:
    """Of `ids` and the holdings new in `after`, those whose count from `before` to `after` may
    have moved for a split, bonus or demerger ex after `since` and by `through`, not a trade,
    with both holdings of a split that gave the stock a new ISIN.
    """
    every = {*ids, *(i for i in after if i not in before)}
    moved = _moved(session, calendar, every, since, through, None)
    return moved | _reissued(before, after, moved, _symbols(session, {*every, *before}))


def _freed_cash(
    session: Session, calendar: Calendar, previous: Stored | None, broker: BrokerBook
) -> Decimal:
    """The previous day's balance carried through each of Groww's daily syncs since, so a sale
    and a buy-back on different sessions each count, at their own session's close.
    """
    if previous is None:
        return Decimal(0)
    then = previous.groww_synced_at.astimezone(IST).date()
    synced = [*_syncs(session, broker, then), (broker.as_of, broker.synced_at, _counts(broker))]
    ids = set(previous.body.counts).union(*(counts for _, _, counts in synced))
    symbols = _symbols(session, ids)
    priced: dict[date, dict[int, trend.Close]] = {}
    steps = []
    start, before = then, previous.body.counts
    for as_of, at, counts in synced:
        on = _session_of(calendar, at)
        if on not in priced:
            priced[on] = _closes(session, ids, on)
        # A split, bonus or demerger leaves out only the step between the two syncs its ex-date
        # falls between; a step between two syncs of one day, that day's.
        after = start if start < as_of else start - timedelta(days=1)
        moved = _moved(session, calendar, ids, after, as_of, None)
        moved |= _reissued(before, counts, moved, symbols)
        steps.append(rule.Count(on, counts, priced[on], frozenset(moved)))
        start, before = as_of, counts
    found = rule.freed_cash(previous.day.freed_cash, previous.body.counts, steps)
    return found.quantize(PAISA, ROUND_HALF_EVEN)


@dataclass(frozen=True)
class Built:
    row: DailyDay
    # False when today's day was already stored.
    new: bool


def build(session: Session, now: datetime) -> Built | DayWaiting:
    """Today's day, built and stored in the caller's transaction when the data allows, it is
    not stored yet and today's session has not closed.
    """
    _lock(session)
    today = now.astimezone(IST).date()
    stored = session.scalars(select(DailyDay).where(DailyDay.trade_date == today)).first()
    if stored is not None:
        return Built(stored, new=False)
    calendar = load_calendar(session)
    if _missed(calendar, now):
        return DayWaiting.MISSED
    ready = _ready(session, calendar, today, broker_book(session))
    if isinstance(ready, DayWaiting):
        return ready
    broker = ready
    prices_session = calendar.previous_trading_day(today)
    freed = _freed_cash(session, calendar, _previous(session, today), broker)
    book = picks.stock_book(session, broker)
    ranked = _board(
        session, prices_session, [trends.Stock(h.instrument_id, h.isin) for h in book.stocks]
    )
    inputs = _inputs(session, calendar, broker, book, ranked, prices_session, today)
    market = _market(session, prices_session, ranked.breadth)
    day = rule.day(today, prices_session, inputs, freed, market)
    held = {h.isin for h in book.stocks}
    body = Body(
        day,
        len(ranked.board.standings),
        _hedge(session, broker, prices_session),
        _counts(broker),
        # The board keeps its pool in order of traded value.
        {s.isin: place for place, s in enumerate(ranked.board.standings, 1) if s.isin in held},
    )
    row = DailyDay(
        trade_date=today,
        prices_session=prices_session,
        built_at=now,
        groww_synced_at=broker.synced_at,
        freed_cash=freed,
        body=_BODY.dump_python(body, mode="json"),
    )
    session.add(row)
    session.flush()
    return Built(row, new=True)


def daily_calls(context: JobContext) -> int:
    found = build(context.session, context.started_at)
    return 1 if isinstance(found, Built) and found.new else 0


# ---------------------------------------------------------------- the read


Order = Sell | Trim | Buy


def _orders(day: rule.Day) -> list[Order]:
    return [c for c in day.calls if isinstance(c, Sell | Trim | Buy)]


def _progress(
    stored: Stored, counts: Mapping[int, Decimal], moved: Collection[int]
) -> dict[str, Progress]:
    """Each of the day's orders by ISIN, against Groww's `counts`. One whose count moved for a
    split, bonus or demerger since stays open: the count no longer says what was traded.
    """
    return {
        c.stock.isin: rule.UNTOLD
        if c.stock.instrument_id in moved
        else rule.progress(c, counts.get(c.stock.instrument_id, Decimal(0)))
        for c in _orders(stored.day)
    }


@dataclass(frozen=True)
class Since:
    """What changed from the day before: its orders Groww's count shows done or partly done
    when this day was built, and the calls new since.
    """

    previous: date
    done: tuple[Stock, ...]
    partly: tuple[Stock, ...]
    new: tuple[Order, ...]


def _since(
    session: Session, calendar: Calendar, stored: Stored, previous: Stored | None
) -> Since | None:
    if previous is None:
        return None
    ids = [c.stock.instrument_id for c in _orders(previous.day)]
    then = previous.groww_synced_at.astimezone(IST).date()
    moved = _recounted(
        session,
        calendar,
        ids,
        previous.body.counts,
        stored.body.counts,
        plan_store.basis_day(calendar, previous.day.prices_session, then),
        stored.groww_synced_at.astimezone(IST).date(),
    )
    done = _progress(previous, stored.body.counts, moved)
    calls = {c.stock.isin: c for c in _orders(previous.day)}
    before = {(c.stock.isin, c.verb) for c in _orders(previous.day)}
    return Since(
        previous.day.trade_date,
        tuple(calls[i].stock for i, p in done.items() if p.state is CallState.DONE),
        tuple(calls[i].stock for i, p in done.items() if p.state is CallState.PARTLY),
        tuple(c for c in _orders(stored.day) if (c.stock.isin, c.verb) not in before),
    )


@dataclass(frozen=True)
class Today:
    # The newest stored day, today's or an older one.
    stored: Stored | None
    # Why today's day is not stored, None when `stored` is today's.
    waiting: DayWaiting | None
    # Groww's newest sync.
    groww_synced_at: datetime | None
    # Today's session has closed, so no order of the day can go in now.
    closed: bool
    # Today's session, by the stored calendar. None on a day with none.
    session: MarketSession | None
    # Each of the day's orders, by ISIN.
    progress: Mapping[str, Progress] = field(default_factory=dict)
    since: Since | None = None


def today(session: Session, now: datetime) -> Today:
    on = now.astimezone(IST).date()
    calendar = load_calendar(session)
    broker = broker_book(session)
    synced = None if broker is None else broker.synced_at
    row = session.scalars(
        select(DailyDay)
        .where(DailyDay.trade_date <= on)
        .order_by(DailyDay.trade_date.desc())
        .limit(1)
    ).first()
    stored = None if row is None else _stored(row)
    hours = _hours(calendar, now)
    closed = hours is not None and now >= hours.closes_at
    waiting = None
    if stored is None or stored.day.trade_date < on:
        ready = _ready(session, calendar, on, broker)
        waiting = ready if isinstance(ready, DayWaiting) else DayWaiting.NOT_BUILT
        if _missed(calendar, now):
            waiting = DayWaiting.MISSED
    if stored is None:
        return Today(None, waiting, synced, closed, hours)
    progress = {c.stock.isin: rule.UNTOLD for c in _orders(stored.day)}
    # A sync that left a holding unsaved, or one older than the day's, cannot say what was done.
    if (
        broker is not None
        and broker.synced_at >= stored.groww_synced_at
        and not plan_store.unsaved(session, broker)
    ):
        ids = [c.stock.instrument_id for c in _orders(stored.day)]
        then = stored.groww_synced_at.astimezone(IST).date()
        counts = _counts(broker)
        moved = _recounted(
            session,
            calendar,
            ids,
            stored.body.counts,
            counts,
            plan_store.basis_day(calendar, stored.day.prices_session, then),
            broker.as_of,
        )
        progress = _progress(stored, counts, moved)
    since = _since(session, calendar, stored, _previous(session, stored.day.trade_date))
    return Today(stored, waiting, synced, closed, hours, progress, since)
