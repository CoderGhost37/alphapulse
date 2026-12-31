"""Each stock and ETF Groww holds, against what he paid for it. Read when asked, never stored.

Holdings. Every holding of Groww's latest sync. Its entry, the average price and the buy dates,
comes from the open lots of the Groww demat, FIFO as the lot engine folds them, and only while
the lots he has today are exactly Groww's count and add up: otherwise the entry, the gain, the
comparison with the index and the tax are withheld with why. While a split or bonus waits to be
confirmed, or one went ex after the price's day or too near the sync for Groww to have counted it
(`picks.plan_store.basis_day`), the count and the price may be on different bases, so the value is
withheld too. The same holds, with no action on file, while the stored closes differ from those a
Today day of the last 30 sessions used, because the history was then adjusted for one. By 30
sessions Groww has credited any new shares, so its count is on the new basis or never changed.
Shares allotted in a demerger wait for a price from their ex-date on, and, for the sessions Groww
may take to credit them, for its count to equal the lots. Nothing guesses a cost.

Price. During a session, a quote the feed wrote for a trade of today is the price, `live` while
the feed is live and the session open. A quote newer than the stored close outside that, as
after the close before the day's bars arrive or while the feed is down, is the `last_trade`.
Otherwise the price is the latest stored close. A quote counts only when it traded, by now, in
the hours of today's session or the one before, because the quotes in Redis never expire, and only
when its own previous close is within 0.5% of the stored close, as on Holdings. Without that match
the two may count different shares, as after a split: the stored close stays, with why, while
Groww's count equals the lots, and the value is withheld while it does not. A gain, a day's change
and a tax need a price from when he had every share. The day's change is from the quote's own
previous close, or from the close of the trading day before the latest one. Once today's session
has opened an older price has no day's change, and the total adds up one session's changes only.

Index. The open lots' cost, on each lot's own buy day, in the Nifty 50 and the Nifty 500 price
indices (`overview.twin.index_twin`), against the holding at its stored close. Both sides are at
the close of one day, on or after the last buy, or there is no comparison: a share bought today
waits for today's close, and a buy on a day whose index close is missing has none. Dividends are
in neither.

Stop. The line and the call are the stored Today day's, read and never worked again: the
200-day average at the close the day was built from, and whether the close and the 50-day were
both under it then. A live price under the line is noted, and changes no call.

Tax. Selling the whole holding today at the price shown, as `tax.plan.sell_all_tax` works it:
each holding alone, and every holding together, so the yearly exemption is used once in the
total.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from enum import StrEnum

from sqlalchemy import Date, and_, cast, column, func, literal, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.daily import rule
from alphapulse.daily import store as today_store
from alphapulse.holdings.broker import Check, Reconciliation
from alphapulse.holdings.day_change import closes_before
from alphapulse.holdings.lots import tax_class_of, term_of
from alphapulse.holdings.valuation import HoldingValue, Price, latest_closes, money, portfolio
from alphapulse.ledger.rebuild import day_text, describe
from alphapulse.live import FeedStatus, Live, Quote, Symbol
from alphapulse.lots.engine import NOT_BLOCKING, Lot
from alphapulse.market_calendar import Calendar, MarketSession
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import (
    Account,
    CorporateAction,
    DailyDay,
    IndexBar,
    Instrument,
    PriceBar,
)
from alphapulse.models.enums import AssetClass, CorporateActionType, TaxTerm, Timeframe
from alphapulse.overview.twin import Close, NoTwin, index_twin
from alphapulse.picks.plan_store import basis_day, split_days, unsaved
from alphapulse.tax.plan import AloneTax, PlannedSale, SellAllTax, sell_all_tax
from alphapulse.tax.rules import Rule, stored_rules
from alphapulse.upstox.market_indices import NIFTY_50

PERCENT = Decimal("0.01")
HUNDRED = Decimal(100)
ZERO = Decimal(0)
# NSE's previous close further than this from the stored one, in percent, means a split, bonus or
# special dividend moved it. The same number as Holdings' live prices use in the frontend.
SAME_BASIS_PCT = Decimal("0.5")
# Trades of the post-close session are stamped up to 16:00, half an hour after the close.
POST_CLOSE = timedelta(minutes=35)
# NSE stamps a trade and this server reads the time, so a trade of this second may look early.
CLOCK_SKEW = timedelta(seconds=5)
# The indices each holding is set against: (index code, the name shown).
INDICES = ((NIFTY_50.code, NIFTY_50.name), (today_store.NIFTY500, "Nifty 500"))


class Basis(StrEnum):
    LIVE = "live"
    LAST_TRADE = "last_trade"
    CLOSE = "close"


@dataclass(frozen=True)
class Shown:
    basis: Basis
    price: Decimal
    # The quote's trade, None for a close.
    traded_at: datetime | None
    # The IST session of the price.
    day: date
    # What the day's change is from, None without it.
    previous: Decimal | None


@dataclass(frozen=True)
class MarketNow:
    open: bool
    # Today's session, None on a holiday or a weekend.
    session: MarketSession | None
    next_session: MarketSession
    # The feed's phase, None when no feed is alive or Redis did not answer.
    feed: str | None


@dataclass(frozen=True)
class Buy:
    on: date
    quantity: Decimal


@dataclass(frozen=True)
class Entry:
    quantity: Decimal
    cost: Decimal
    fees: Decimal
    # The open lots, oldest first, with what each still holds.
    buys: tuple[Buy, ...]
    lots: tuple[Lot, ...]

    @property
    def invested(self) -> Decimal:
        return self.cost + self.fees

    @property
    def average_price(self) -> Decimal:
        """What a share cost, before buying fees."""
        return _ratio(self.cost, self.quantity)


@dataclass(frozen=True)
class Versus:
    index: str
    # The holding's return less the index's, percentage points.
    excess_pct: Decimal
    # The close both sides are at.
    as_of: date


@dataclass(frozen=True)
class NoVersus:
    index: str
    reason: str


@dataclass(frozen=True)
class Stop:
    # The 200-day average at the close of `session`.
    line: Decimal
    session: date
    # The price shown less the line, a share, and against the price; negative under it.
    distance: Decimal
    distance_pct: Decimal
    # The close and the 50-day were both under the line at that close.
    met: bool


@dataclass(frozen=True)
class CallView:
    verb: str
    rank: int | None
    # How far Groww shows the order done, None without an order.
    state: rule.CallState | None
    # Why a sale or a buy waits, or why there is no call.
    later: str | None
    why: str | None


@dataclass(frozen=True)
class _Allotted:
    ex_date: date
    confirmed: bool


@dataclass(frozen=True)
class Turning:
    on: date
    days: int
    quantity: Decimal


@dataclass(frozen=True)
class Position:
    instrument: Instrument
    quantity: Decimal
    reconciliation: Check
    entry: Entry | None
    entry_missing: str | None
    shown: Shown | None
    # Why a newer trade is not the price.
    quote_left_out: str | None
    # Why the count and the price are on different bases, so no value is worked.
    unsettled: str | None
    # Why the price shown is from before he had every share, worked from the lots on file even when
    # they do not add up to Groww's count.
    newest_waits: str | None
    versus: tuple[Versus | NoVersus, ...]
    stop: Stop | None
    stop_missing: str | None
    call: CallView | None
    call_missing: str | None
    # Short-term shares, a day at a time, with when each turns long-term.
    turning: tuple[Turning, ...] | None
    turning_missing: str | None
    tax: AloneTax

    @property
    def value(self) -> Decimal | None:
        if self.shown is None or self.unsettled is not None:
            return None
        return money(self.quantity * self.shown.price)

    @property
    def gain_missing(self) -> str | None:
        """Why there is no gain though the cost and the value are known."""
        if self.entry is None or self.value is None:
            return None
        return self.newest_waits

    @property
    def gain(self) -> Decimal | None:
        value = self.value
        if value is None or self.entry is None or self.gain_missing is not None:
            return None
        return value - self.entry.invested

    @property
    def gain_pct(self) -> Decimal | None:
        return _pct(self.gain, self.entry.invested if self.entry else ZERO)

    @property
    def day_change(self) -> Decimal | None:
        shown = self.shown
        if shown is None or shown.previous is None or self.unsettled is not None:
            return None
        if self.newest_waits is not None:
            return None
        return money(self.quantity * (shown.price - shown.previous))

    @property
    def day_change_pct(self) -> Decimal | None:
        shown = self.shown
        if shown is None or shown.previous is None or self.day_change is None:
            return None
        return _pct(shown.price - shown.previous, shown.previous)


@dataclass(frozen=True)
class Totals:
    """Each figure over the holdings that have it, None when none does, with how many it leaves
    out.
    """

    value: Decimal | None
    value_left_out: int
    invested: Decimal | None
    gain: Decimal | None
    gain_pct: Decimal | None
    gain_left_out: int
    day_change: Decimal | None
    day_change_pct: Decimal | None
    # The one session the day's changes are of.
    day_change_of: date | None
    day_change_left_out: int
    versus: tuple[Versus | NoVersus, ...]
    versus_left_out: int
    # None when no holding has a stop line.
    stops_met: int | None
    stops_left_out: int
    tax: AloneTax
    tax_left_out: int


@dataclass(frozen=True)
class Tracker:
    now: datetime
    market: MarketNow
    synced_at: datetime | None
    # Groww's latest sync listed a holding it could not save, so the positions are not all of them.
    incomplete: bool
    # Why the calls are not today's, when they are not.
    today_waiting: today_store.DayWaiting | None
    calls_from: date | None
    # Why the tax profile's figures are left out of every tax here.
    tax_note: str | None
    positions: tuple[Position, ...]
    totals: Totals


def _pct(part: Decimal | None, whole: Decimal) -> Decimal | None:
    if part is None or whole == 0:
        return None
    return _ratio(part * HUNDRED, whole, PERCENT)


def _ratio(part: Decimal, whole: Decimal, places: Decimal = Decimal("0.0001")) -> Decimal:
    with localcontext() as context:
        context.prec = 60
        return (part / whole).quantize(places, ROUND_HALF_EVEN)


def _units(quantity: Decimal) -> str:
    return f"{quantity.normalize():f}"


def same_basis(one: Decimal, other: Decimal) -> bool:
    """Whether two closes of one session count the same shares."""
    if one <= 0 or other <= 0:
        return False
    return abs(one - other) * HUNDRED <= SAME_BASIS_PCT * other


@dataclass(frozen=True)
class Refused:
    """Why a trade newer than the stored close is not a price to value the holding at."""

    reason: str
    # Its own previous close does not vouch for the stored close, so the stored close may be from
    # before a split. A trade refused for its time says nothing of the stored close.
    doubts_close: bool


def quote_refused(
    close: Price | None, quote: Quote | None, now: datetime, calendar: Calendar
) -> Refused | None:
    """None when the trade is a price, or when there is none newer than the stored close."""
    if quote is None or quote.traded_at is None:
        return None
    day, today = quote.traded_at.astimezone(IST).date(), now.astimezone(IST).date()
    if close is not None and day <= close.day:
        return None
    if quote.traded_at > now + CLOCK_SKEW:
        return Refused("The feed's last trade is stamped later than now, so it is left out.", False)
    if day < calendar.previous_trading_day(today):
        reason = f"The feed's last trade is of {day_text(day)}, too old to be its price."
        return Refused(reason, False)
    hours = calendar.session(day)
    if hours is None or not hours.opens_at <= quote.traded_at <= hours.closes_at + POST_CLOSE:
        reason = (
            f"The feed's last trade is stamped {day_text(day)} outside the market's hours, so it "
            "is left out."
        )
        return Refused(reason, False)
    if close is None:
        reason = "No close is stored to check the feed's price against, so it is left out."
        return Refused(reason, False)
    if quote.previous_close is None:
        reason = "The feed sent no previous close to check its price against, so it is left out."
        return Refused(reason, True)
    if not same_basis(quote.previous_close, close.value):
        if close.day != calendar.previous_trading_day(day):
            reason = (
                "The close of the session before the feed's last trade is not stored yet, so its "
                "price is left out."
            )
            return Refused(reason, True)
        reason = (
            "The feed's previous close is not the stored close, as after a split, bonus or "
            "special dividend, so its price is left out."
        )
        return Refused(reason, True)
    return None


def _split_at_close(
    close: Price | None, before: tuple[date, Decimal] | None, quote: Quote | None
) -> bool:
    """Whether the feed's previous close of the stored close's own session is not the stored close
    of the session before, so the stored close is from after a split and that one from before it.
    """
    if close is None or before is None or quote is None or quote.traded_at is None:
        return False
    if quote.previous_close is None or quote.traded_at.astimezone(IST).date() != close.day:
        return False
    return not same_basis(quote.previous_close, before[1])


def _newest_waits(row: HoldingValue | None, shown: Shown | None, today: date) -> str | None:
    """Why `shown` is from before he had every share he has today, by the lots on file."""
    if row is None or shown is None:
        return None
    if _all_there(_open_lots(row, today), shown.day):
        return None
    return (
        "It waits for a price from the day its newest shares came; the latest is of "
        f"{day_text(shown.day)}."
    )


def _open_lots(row: HoldingValue, today: date) -> tuple[Lot, ...]:
    return tuple(
        lot for lot in row.book.lots if lot.remaining_quantity > 0 and lot.available_from <= today
    )


def shown_price(
    close: Price | None,
    before: tuple[date, Decimal] | None,
    quote: Quote | None,
    live: bool,
    opened: bool,
    today: date,
) -> Shown | None:
    """`quote` is one `quote_refused` does not refuse; it counts only for a trade on a later IST
    day than the stored close. `opened` is whether today's session has opened: from then on an
    older price says nothing of the day's change.
    """
    traded_at = None if quote is None else quote.traded_at
    if quote is not None and traded_at is not None:
        day = traded_at.astimezone(IST).date()
        if close is None or day > close.day:
            basis = Basis.LIVE if live and day == today else Basis.LAST_TRADE
            previous = None if opened and day < today else quote.previous_close
            return Shown(basis, quote.price, traded_at, day, previous)
    if close is None:
        return None
    unknown = close.stale is not None or before is None or (opened and close.day < today)
    previous = None if unknown or before is None else before[1]
    return Shown(Basis.CLOSE, close.value, None, close.day, previous)


def _entry(row: HoldingValue | None, found: Check, today: date) -> Entry | str:
    if found.status is Reconciliation.NO_LOTS or row is None:
        return (
            "No trade of this holding is on file, so what it cost is not known. Upload the "
            "Groww trade export on Portfolio."
        )
    issues = [describe(i, row.book) for i in row.book.issues if i.kind not in NOT_BLOCKING]
    if issues:
        return f"The holding's lots do not add up. {' '.join(issues)}"
    if found.status is Reconciliation.UNRECONCILED:
        return (
            f"Groww shows {_units(found.reported)} and the lots hold "
            f"{_units(found.held or ZERO)}, so what it cost is not known until they agree. "
            "Upload the Groww trade export on Portfolio."
        )
    if row.quantity != found.reported:
        return (
            f"The lots hold {_units(row.quantity)} today and Groww's latest sync shows "
            f"{_units(found.reported)}, so what it cost waits for Groww's next sync."
        )
    lots = tuple(sorted(_open_lots(row, today), key=lambda lot: lot.acquired_on))
    return Entry(
        quantity=row.quantity,
        cost=row.cost,
        fees=row.fees,
        buys=tuple(Buy(lot.acquired_on, lot.remaining_quantity) for lot in lots),
        lots=lots,
    )


def _index_closes(session: Session, since: date, through: date) -> dict[str, list[Close]]:
    found: dict[str, list[Close]] = {code: [] for code, _ in INDICES}
    rows = session.execute(
        select(IndexBar.index_code, IndexBar.day, IndexBar.close)
        .where(
            IndexBar.index_code.in_(list(found)),
            IndexBar.day >= since - timedelta(days=10),
            IndexBar.day <= through,
        )
        .order_by(IndexBar.day)
    )
    for code, day, close in rows:
        found[code].append(Close(day, close))
    return found


def _all_there(lots: Sequence[Lot], on: date) -> bool:
    """Every lot's shares existed on `on`. Shares of a demerged company keep their parent's buy
    day and came only on its ex-date.
    """
    return all(lot.available_from <= on for lot in lots)


def versus(
    lots: Sequence[Lot],
    value: Decimal,
    on: date,
    closes: Mapping[str, Sequence[Close]],
    calendar: Calendar,
) -> tuple[Versus | NoVersus, ...]:
    """The lots' cost in each index on each lot's buy day, against `value`, the lots at the
    close of `on`. Overview's twin counts a buy at the index's last close before it when its own
    day has none; here the index needs a close of each buy's trading day, and one of `on`.
    """
    if not _all_there(lots, on):
        waits = (
            "It waits for the close of the day its newest shares came; the latest is of "
            f"{day_text(on)}."
        )
        return _none(waits)
    # Bonus shares cost nothing, so they put nothing in the index on their day.
    paid = [(lot.acquired_on, lot.remaining_cost + lot.remaining_fees) for lot in lots]
    flows = [(day, -amount) for day, amount in paid if amount != 0]
    invested = -sum((amount for _, amount in flows), ZERO)
    found: list[Versus | NoVersus] = []
    for code, name in INDICES:
        if invested == 0:
            found.append(NoVersus(name, "The open lots cost nothing, so there is no return."))
            continue
        stored = {c.day for c in closes[code]}
        gaps = [d for d, _ in flows if d not in stored and calendar.is_trading_day(d)]
        if gaps:
            missing = day_text(min(gaps))
            found.append(NoVersus(name, f"No {name} close of {missing}, a buy's day, is stored."))
            continue
        twin = index_twin(flows, [c for c in closes[code] if c.day <= on], name)
        if isinstance(twin, NoTwin):
            found.append(NoVersus(name, twin.reason))
            continue
        if twin.as_of != on:
            found.append(NoVersus(name, f"No {name} close of {day_text(on)} is stored yet."))
            continue
        excess = _ratio((value - twin.value) * HUNDRED, invested, PERCENT)
        found.append(Versus(index=name, excess_pct=excess, as_of=on))
    return tuple(found)


def _call(
    call: rule.Call | None, day: rule.Day | None, hedge: bool, state: rule.CallState | None
) -> tuple[CallView | None, str | None]:
    if day is None:
        return None, "No day of Today's calls is stored yet."
    if call is None:
        if hedge:
            return None, "Gold and silver ETFs are kept as a hedge, so Today makes no call on them."
        return None, (
            f"Today's calls of {day_text(day.trade_date)} did not include it: it was bought or "
            "synced after they were built."
        )
    rank = None if isinstance(call, rule.NoCall) else call.facts.rank
    later, order = None, None
    if isinstance(call, rule.Sell | rule.Trim | rule.Buy):
        if isinstance(call.order, rule.MarketOrder | rule.LimitOrder):
            order = state
        else:
            later = call.order.value
    why = call.why.value if isinstance(call, rule.NoCall) else None
    view = CallView(call.verb, rank, order, later, why)
    return view, None


def _stop(
    call: rule.Call | None, shown: Shown | None, day: rule.Day | None, moved: bool
) -> tuple[Stop | None, str | None]:
    if day is None or call is None or isinstance(call, rule.NoCall):
        return None, "Today has no stop line for it, so none is shown."
    if shown is None:
        return None, "There is no price to measure the stop line from."
    if moved:
        return None, "A split, bonus or demerger since its close put the stop line on an old price."
    facts = call.facts
    distance = shown.price - facts.ema200
    return (
        Stop(
            line=facts.ema200,
            session=day.prices_session,
            distance=distance,
            distance_pct=_ratio(distance * HUNDRED, shown.price, PERCENT),
            met=facts.trend == -1,
        ),
        None,
    )


def _turning(
    session: Session, instrument: Instrument, entry: Entry, rules: list[Rule], today: date
) -> tuple[tuple[Turning, ...] | None, str | None]:
    tax_class = tax_class_of(session, instrument)
    turning: dict[date, Decimal] = {}
    for lot in entry.lots:
        term = term_of(rules, tax_class, lot.acquired_on, today)
        if term.term is None:
            return None, term.reason
        on = term.long_term_from
        if term.term is TaxTerm.SHORT and on is not None:
            turning[on] = turning.get(on, ZERO) + lot.remaining_quantity
    return tuple(Turning(on, (on - today).days, q) for on, q in sorted(turning.items())), None


def _allotted(session: Session, ids: Collection[int], today: date) -> dict[int, list[_Allotted]]:
    """The demergers up to today that allot shares of each of `ids`. `split_days` finds a demerger
    by the company that split, never by the one whose shares it allots.
    """
    found: dict[int, list[_Allotted]] = {}
    rows = session.execute(
        select(
            CorporateAction.child_instrument_id,
            CorporateAction.ex_date,
            CorporateAction.confirmed_at,
        ).where(
            CorporateAction.type == CorporateActionType.DEMERGER,
            CorporateAction.child_instrument_id.in_(ids),
            CorporateAction.ex_date <= today,
        )
    )
    for child, ex_date, confirmed_at in rows:
        if child is not None:
            found.setdefault(child, []).append(_Allotted(ex_date, confirmed_at is not None))
    return found


def _closes_on(session: Session, ids: Collection[int], day: date) -> dict[int, Decimal]:
    rows = session.execute(
        select(PriceBar.instrument_id, PriceBar.close).where(
            PriceBar.instrument_id.in_(ids),
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at >= datetime.combine(day, time(), IST),
            PriceBar.starts_at < datetime.combine(day + timedelta(days=1), time(), IST),
        )
    )
    return {instrument_id: close for instrument_id, close in rows}


def _adjusted_after(
    session: Session, instruments: Mapping[int, Instrument], since: date, today: date
) -> dict[int, date]:
    """The newest session from `since` on whose stored close is no longer the one a Today day
    kept: the price history was adjusted after it. A new day keeps the adjusted closes, so the
    latest stored day alone would hide it after one night. A day keeps a close for each call, for
    a stock with no call and for each gold or silver ETF.
    """
    by_isin = {row.isin: i for i, row in instruments.items()}
    kept = func.jsonb_array_elements(
        DailyDay.body["day"]["calls"].concat(DailyDay.body["hedge"])
    ).table_valued(column("value", DailyDay.body.type), name="kept", joins_implicitly=True)
    row = kept.c.value
    isin = func.coalesce(row["stock"]["isin"].astext, row["isin"].astext)
    used_close = func.coalesce(row["facts"]["close"].astext, row["close"]["price"].astext)
    # A close with no call may be older than the session.
    used_on = func.coalesce(cast(row["close"]["day"].astext, Date), DailyDay.prices_session)
    rows = session.execute(
        select(isin, used_on, used_close, PriceBar.close)
        .select_from(DailyDay)
        .join(kept, literal(True))
        .join(Instrument, Instrument.isin == isin)
        .join(
            PriceBar,
            and_(
                PriceBar.instrument_id == Instrument.id,
                PriceBar.timeframe == Timeframe.DAY,
                PriceBar.starts_at >= datetime.combine(since, time(), IST),
                cast(func.timezone(IST.key, PriceBar.starts_at), Date) == used_on,
            ),
        )
        .where(
            DailyDay.prices_session >= since,
            DailyDay.trade_date <= today,
            Instrument.id.in_(instruments),
            used_close.is_not(None),
        )
    )
    found: dict[int, date] = {}
    for code, on, used, stored in rows:
        i = by_isin[code]
        if not same_basis(Decimal(used), stored):
            found[i] = max(on, found.get(i, on))
    return found


def _agrees(row: HoldingValue | None, found: Check) -> bool:
    """The lots he has today are exactly Groww's count."""
    return (
        row is not None
        and found.status is Reconciliation.RECONCILED
        and row.quantity == found.reported
    )


UNSETTLED = (
    "A split, bonus or demerger is waiting to be confirmed or is too recent, so its share count "
    "and its price may be on different bases. Confirm it in Alerts if it is listed there."
)
ADJUSTED = (
    "Its prices were adjusted in the last few weeks, as for a split or bonus, and no action on "
    "file explains it, so its share count and its price may be on different bases. Confirm the "
    "action in Alerts once it is listed there."
)


def _market(calendar: Calendar, now: datetime, feed: FeedStatus | None) -> MarketNow:
    today = now.astimezone(IST).date()
    return MarketNow(
        open=calendar.is_open(now),
        session=calendar.session(today),
        next_session=calendar.next_session(now),
        feed=None if feed is None else feed.phase.phase,
    )


def track(
    session: Session,
    now: datetime,
    quotes: Mapping[Symbol, Quote],
    feed: FeedStatus | None,
) -> Tracker:
    today = now.astimezone(IST).date()
    calendar = load_calendar(session)
    market = _market(calendar, now, feed)
    live = market.open and feed is not None and isinstance(feed.phase, Live)
    book = portfolio(session, now, rates=False)
    broker = book.broker
    found = today_store.today(session, now)
    day = None if found.stored is None else found.stored.day
    calls = {} if day is None else {c.stock.isin: c for c in day.calls}

    if broker is None:
        none = SellAllTax({}, AloneTax(None, None), None)
        totals = _totals((), none, ((), 0))
        return Tracker(now, market, None, False, found.waiting, None, None, (), totals)
    account: Account = broker.account
    held = {i: s.quantity for i, s in broker.snapshots.items() if s.quantity > 0}
    instruments = {
        row.id: row for row in session.scalars(select(Instrument).where(Instrument.id.in_(held)))
    }
    rows = {
        row.target.id: row
        for group in book.accounts
        if group.account.id == account.id
        for row in group.holdings
        if isinstance(row.target, Instrument)
    }
    checks = {
        i: (rows[i].reconciliation if i in rows else None) or Check(Reconciliation.NO_LOTS, q, None)
        for i, q in held.items()
    }
    closes = latest_closes(session, held, today)
    # A close with a gap before it says nothing of one session's change.
    before = {
        i: found
        for i, found in closes_before(session, {i: p.day for i, p in closes.items()}).items()
        if found[0] == calendar.previous_trading_day(closes[i].day)
    }
    opened = market.session is not None and now >= market.session.opens_at
    traded = {i: quotes.get(Symbol("isin", instruments[i].isin)) for i in held}
    refused = {i: quote_refused(closes.get(i), traded[i], now, calendar) for i in held}
    shown = {
        i: shown_price(
            closes.get(i),
            before.get(i),
            traded[i] if refused[i] is None else None,
            live,
            opened,
            today,
        )
        for i in held
    }
    priced = {i: price.day for i, price in shown.items() if price is not None}
    basis = {i: basis_day(calendar, priced.get(i, today), broker.as_of) for i in held}
    credited = broker.as_of
    for _ in range(today_store.DEMERGER_CREDIT_SESSIONS):
        credited = calendar.previous_trading_day(credited)
    adjusted = _adjusted_after(session, instruments, credited, today)
    for i in held:
        if _split_at_close(closes.get(i), before.get(i), traded[i]):
            adjusted[i] = max(before[i][0], adjusted.get(i, before[i][0]))
    since = [*basis.values(), *(p.day for p in closes.values()), *adjusted.values()]
    if day is not None:
        since.append(day.prices_session)
    splits = split_days(session, held, min(since, default=today), today, today_store.COUNT_ACTIONS)

    allotted = _allotted(session, held, today)

    def acted(instrument_id: int, after: date) -> bool:
        came = (a.ex_date for a in allotted.get(instrument_id, ()))
        return any(ex > after for ex in (*splits.get(instrument_id, ()), *came))

    def waits(i: int) -> bool:
        if i in rows and rows[i].pending_actions:
            return True
        if any(ex > basis[i] for ex in splits.get(i, ())):
            return True
        agrees = _agrees(rows.get(i), checks[i])
        for came in allotted.get(i, ()):
            if came.ex_date > priced.get(i, today):
                return True
            if came.ex_date > credited and not (came.confirmed and agrees):
                return True
        # The count may be from after a split that the stored close is from before.
        doubt = refused[i]
        return doubt is not None and doubt.doubts_close and not agrees

    unsettled = {i: UNSETTLED for i in held if waits(i)}
    for i, on in adjusted.items():
        # An action on file that went ex after that session explains it. Groww may still show the
        # old count, so its count must equal the lots too.
        if not any(ex > on for ex in splits.get(i, ())):
            unsettled.setdefault(i, ADJUSTED)
        elif not _agrees(rows.get(i), checks[i]):
            unsettled.setdefault(i, UNSETTLED)
    newest_waits = {i: _newest_waits(rows.get(i), shown[i], today) for i in held}
    entries = {
        i: unsettled[i] if i in unsettled else _entry(rows.get(i), checks[i], today) for i in held
    }
    first = min(
        (b.on for e in entries.values() if isinstance(e, Entry) for b in e.buys), default=today
    )
    index_closes = _index_closes(
        session, first, max((p.day for p in closes.values()), default=today)
    )
    rules = stored_rules(session)
    sales, untaxed = [], {}
    for i, price in shown.items():
        known = entries[i]
        if price is None or isinstance(known, str):
            continue
        stale = closes[i].stale if price.basis is Basis.CLOSE else None
        reason = newest_waits[i] or stale
        if reason is None:
            sales.append(PlannedSale(i, held[i], price.price))
        else:
            untaxed[i] = reason
    lined = {} if day is None else _closes_on(session, held, day.prices_session)
    taxes = sell_all_tax(session, account, sales, today)

    positions = []
    for instrument_id, quantity in held.items():
        instrument = instruments[instrument_id]
        close, price = closes.get(instrument_id), shown[instrument_id]
        doubt = refused[instrument_id]
        got = entries[instrument_id]
        entry = got if isinstance(got, Entry) else None
        missing = got if isinstance(got, str) else None
        compared: tuple[Versus | NoVersus, ...] = ()
        turning, turning_missing = None, None
        if entry is not None:
            if close is None:
                compared = _none("No close is stored.")
            elif acted(instrument_id, close.day):
                compared = _none("It waits for a close after its split, bonus or demerger.")
            else:
                at_close = money(quantity * close.value)
                compared = versus(entry.lots, at_close, close.day, index_closes, calendar)
            turning, turning_missing = _turning(session, instrument, entry, rules, today)
        call = calls.get(instrument.isin)
        hedge = instrument.asset_class in (AssetClass.GOLD, AssetClass.SILVER)
        progress = found.progress.get(instrument.isin)
        view, call_missing = _call(call, day, hedge, None if progress is None else progress.state)
        moved = instrument_id in unsettled or (
            day is not None and acted(instrument_id, day.prices_session)
        )
        if call is not None and not isinstance(call, rule.NoCall) and instrument_id in lined:
            # Its history was adjusted since the line was worked.
            moved = moved or not same_basis(lined[instrument_id], call.facts.close)
        stop, stop_missing = _stop(call, price, day, moved)
        positions.append(
            Position(
                instrument=instrument,
                quantity=quantity,
                reconciliation=checks[instrument_id],
                entry=entry,
                entry_missing=missing,
                shown=price,
                quote_left_out=None if doubt is None else doubt.reason,
                unsettled=unsettled.get(instrument_id),
                newest_waits=newest_waits[instrument_id],
                versus=compared,
                stop=stop,
                stop_missing=stop_missing,
                call=view,
                call_missing=call_missing,
                turning=turning,
                turning_missing=turning_missing,
                tax=taxes.alone.get(instrument_id)
                or AloneTax(
                    None,
                    missing
                    or untaxed.get(instrument_id)
                    or "There is no price, so there is no estimate.",
                ),
            )
        )
    positions.sort(key=lambda p: (p.value is None, -(p.value or ZERO), p.instrument.symbol or ""))
    comparable = {i: c for i, c in closes.items() if not acted(i, c.day)}
    return Tracker(
        now=now,
        market=market,
        synced_at=broker.synced_at,
        incomplete=unsaved(session, broker),
        today_waiting=found.waiting,
        calls_from=None if day is None else day.trade_date,
        tax_note=taxes.note,
        positions=tuple(positions),
        totals=_totals(positions, taxes, _compared(positions, index_closes, comparable, calendar)),
    )


def _none(reason: str) -> tuple[NoVersus, ...]:
    return tuple(NoVersus(name, reason) for _, name in INDICES)


def _compared(
    positions: Sequence[Position],
    index_closes: Mapping[str, Sequence[Close]],
    closes: Mapping[int, Price],
    calendar: Calendar,
) -> tuple[tuple[Versus | NoVersus, ...], int]:
    """The holdings together against each index at the newest close, and how many are left out:
    those with no known cost, no close of that day, or shares that came after it. An index close
    missing on any buy's day withholds that index's whole total, with why.
    """
    known = [(p, p.entry, closes.get(p.instrument.id)) for p in positions]
    on = max((c.day for _, entry, c in known if entry is not None and c is not None), default=None)
    if on is None:
        return _none("No holding has both a known cost and a close."), len(positions)
    value, counted = ZERO, 0
    lots: list[Lot] = []
    for p, entry, close in known:
        if entry is None or close is None or close.day != on:
            continue
        if not _all_there(entry.lots, on):
            continue
        value += money(p.quantity * close.value)
        lots += entry.lots
        counted += 1
    if not lots:
        return _none(f"No holding can be compared at the close of {day_text(on)}."), len(positions)
    return versus(lots, value, on, index_closes, calendar), len(positions) - counted


def _totals(
    positions: Sequence[Position],
    taxes: SellAllTax,
    compared: tuple[tuple[Versus | NoVersus, ...], int],
) -> Totals:
    values = [p.value for p in positions if p.value is not None]
    gains = [(p.gain, p.entry.invested) for p in positions if p.gain is not None and p.entry]
    invested = sum((cost for _, cost in gains), ZERO)
    gain = sum((g for g, _ in gains), ZERO)
    changes = [
        (p.shown.day, p.day_change, p.quantity * p.shown.previous)
        for p in positions
        if p.shown is not None and p.shown.previous is not None and p.day_change is not None
    ]
    newest = max((on for on, _, _ in changes), default=None)
    counted = [(change, before) for on, change, before in changes if on == newest]
    day_change = sum((change for change, _ in counted), ZERO)
    stops = [p.stop for p in positions if p.stop is not None]
    return Totals(
        value=sum(values, ZERO) if values else None,
        value_left_out=len(positions) - len(values),
        invested=invested if gains else None,
        gain=gain if gains else None,
        gain_pct=_pct(gain, invested),
        gain_left_out=len(positions) - len(gains),
        day_change=day_change if counted else None,
        day_change_pct=_pct(day_change, sum((before for _, before in counted), ZERO)),
        day_change_of=newest,
        day_change_left_out=len(positions) - len(counted),
        versus=compared[0],
        versus_left_out=compared[1],
        stops_met=sum(1 for stop in stops if stop.met) if stops else None,
        stops_left_out=len(positions) - len(stops),
        tax=taxes.together,
        tax_left_out=len(positions) - sum(1 for p in positions if p.tax.tax is not None),
    )
