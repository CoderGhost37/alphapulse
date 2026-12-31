"""Each stock and ETF Groww holds, against what he paid for it. Read when asked, never stored.

Holdings. Every holding of Groww's latest sync. Its entry, the average price and the buy dates,
comes from the open lots of the Groww demat, FIFO as the lot engine folds them, and only while
the lots hold exactly Groww's count and add up: otherwise the entry, the gain, the comparison
with the index and the tax are withheld with why, and only the value shows. Nothing guesses a
cost.

Price. During a session, a quote the feed wrote for a trade of today is the price, `live` while
the feed is live and the session open. A quote newer than the stored close outside that, as
after the close before the day's bars arrive or while the feed is down, is the `last_trade`.
Otherwise the price is the latest stored close. The day's change is from the quote's own
previous close, or from the close stored before the latest one.

Index. The open lots' cost, on each lot's own buy day, in the Nifty 50 and the Nifty 500 price
indices (`overview.twin.index_twin`), against the holding at its stored close on the same day.
Both sides are at a close, so the comparison does not move during the session; dividends are in
neither.

Stop. The line and the call are the stored Today day's, read and never worked again: the
200-day average at the close the day was built from, and whether the close and the 50-day were
both under it then (`daily.rule.trend`), which is when Today sells. A live price under the line
is noted, and changes no call.

Tax. Selling the whole holding today at the price shown, as `tax.plan.plan_tax` works it: each
holding alone, and every holding together, so the yearly exemption is used once in the total.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from enum import StrEnum

from sqlalchemy import select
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
from alphapulse.market_calendar import MarketSession
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import Account, IndexBar, Instrument
from alphapulse.models.enums import AssetClass, TaxTerm
from alphapulse.overview.twin import Close, NoTwin, index_twin
from alphapulse.tax.plan import PlannedSale, PlanTax, plan_tax
from alphapulse.tax.preview import RealisedItem
from alphapulse.tax.rules import Rule, stored_rules
from alphapulse.upstox.market_indices import NIFTY_50

PERCENT = Decimal("0.01")
HUNDRED = Decimal(100)
ZERO = Decimal(0)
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
    unit_cost: Decimal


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
    holding_pct: Decimal
    index_pct: Decimal
    # The holding's return less the index's, percentage points, and the same in rupees.
    excess_pct: Decimal
    excess: Decimal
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
    # The whole holding's fall to the line at the price shown.
    to_line: Decimal
    # The close and the 50-day were both under the line at that close: Today sells.
    met: bool


@dataclass(frozen=True)
class CallView:
    verb: str
    rank: int | None
    trade_date: date
    prices_session: date
    # Why a sale or a buy waits, or why there is no call.
    later: str | None
    why: str | None


@dataclass(frozen=True)
class Turning:
    on: date
    days: int
    quantity: Decimal


@dataclass(frozen=True)
class Terms:
    # Short-term shares, a day at a time, with when each turns long-term.
    turning: tuple[Turning, ...]
    long_term: Decimal


@dataclass(frozen=True)
class Position:
    instrument: Instrument
    quantity: Decimal
    reconciliation: Check
    entry: Entry | None
    entry_missing: str | None
    shown: Shown | None
    versus: tuple[Versus | NoVersus, ...]
    stop: Stop | None
    stop_missing: str | None
    call: CallView | None
    call_missing: str | None
    terms: Terms | None
    terms_missing: str | None
    tax: PlanTax | None

    @property
    def value(self) -> Decimal | None:
        return None if self.shown is None else money(self.quantity * self.shown.price)

    @property
    def gain(self) -> Decimal | None:
        value = self.value
        return None if value is None or self.entry is None else value - self.entry.invested

    @property
    def gain_pct(self) -> Decimal | None:
        return _pct(self.gain, self.entry.invested if self.entry else ZERO)

    @property
    def day_change(self) -> Decimal | None:
        shown = self.shown
        if shown is None or shown.previous is None:
            return None
        return money(self.quantity * (shown.price - shown.previous))

    @property
    def day_change_pct(self) -> Decimal | None:
        shown = self.shown
        if shown is None or shown.previous is None:
            return None
        return _pct(shown.price - shown.previous, shown.previous)


@dataclass(frozen=True)
class Totals:
    value: Decimal
    unpriced: int
    # Over the holdings with an entry and a price.
    invested: Decimal
    gain: Decimal
    gain_pct: Decimal | None
    without_entry: int
    day_change: Decimal
    day_change_pct: Decimal | None
    day_change_left_out: int
    versus: tuple[Versus | NoVersus, ...]
    stops_met: int
    tax: PlanTax | None


@dataclass(frozen=True)
class Tracker:
    now: datetime
    market: MarketNow
    synced_at: datetime | None
    # Why the calls are not today's, when they are not.
    today_waiting: today_store.DayWaiting | None
    calls_from: date | None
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


def shown_price(
    close: Price | None,
    before: tuple[date, Decimal] | None,
    quote: Quote | None,
    live: bool,
    today: date,
) -> Shown | None:
    """A quote counts only for a trade on a later IST day than the stored close, because the
    quotes in Redis never expire.
    """
    traded_at = None if quote is None else quote.traded_at
    if quote is not None and traded_at is not None:
        day = traded_at.astimezone(IST).date()
        if close is None or day > close.day:
            basis = Basis.LIVE if live and day == today else Basis.LAST_TRADE
            return Shown(basis, quote.price, traded_at, day, quote.previous_close)
    if close is None:
        return None
    previous = None if close.stale is not None or before is None else before[1]
    return Shown(Basis.CLOSE, close.value, None, close.day, previous)


def _entry(row: HoldingValue | None, found: Check, today: date) -> Entry | str:
    if found.status is Reconciliation.NO_LOTS or row is None:
        return (
            "No trade of this holding is on file, so what it cost is not known. Upload the "
            "Groww trade export on Portfolio."
        )
    if found.status is Reconciliation.UNRECONCILED:
        return (
            f"Groww shows {_units(found.reported)} and the lots hold "
            f"{_units(found.held or ZERO)}, so what it cost is not known until they agree. "
            "Upload the Groww trade export on Portfolio."
        )
    issues = [describe(i, row.book) for i in row.book.issues if i.kind not in NOT_BLOCKING]
    if issues:
        return f"The holding's lots do not add up. {' '.join(issues)}"
    lots = tuple(
        lot for lot in row.book.lots if lot.remaining_quantity > 0 and lot.available_from <= today
    )
    lots = tuple(sorted(lots, key=lambda lot: lot.acquired_on))
    if not lots:
        return "The lots hold no shares today."
    return Entry(
        quantity=row.quantity,
        cost=row.cost,
        fees=row.fees,
        buys=tuple(Buy(lot.acquired_on, lot.remaining_quantity, lot.unit_cost) for lot in lots),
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


def versus(
    lots: Sequence[Lot], value: Decimal, on: date, closes: Mapping[str, Sequence[Close]]
) -> tuple[Versus | NoVersus, ...]:
    """The lots' cost in each index on each lot's buy day, against `value`, the lots at the
    close of `on`.
    """
    flows = [(lot.acquired_on, -(lot.remaining_cost + lot.remaining_fees)) for lot in lots]
    invested = -sum((amount for _, amount in flows), ZERO)
    found: list[Versus | NoVersus] = []
    for code, name in INDICES:
        if invested == 0:
            found.append(NoVersus(name, "The open lots cost nothing, so there is no return."))
            continue
        twin = index_twin(flows, [c for c in closes[code] if c.day <= on], name)
        if isinstance(twin, NoTwin):
            found.append(NoVersus(name, twin.reason))
            continue
        holding_pct = _ratio((value - invested) * HUNDRED, invested, PERCENT)
        index_pct = _ratio((twin.value - invested) * HUNDRED, invested, PERCENT)
        found.append(
            Versus(
                index=name,
                holding_pct=holding_pct,
                index_pct=index_pct,
                excess_pct=holding_pct - index_pct,
                excess=money(value - twin.value),
                as_of=twin.as_of,
            )
        )
    return tuple(found)


def _call(
    call: rule.Call | None, day: rule.Day | None, hedge: bool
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
    later = None
    if isinstance(call, rule.Sell | rule.Trim | rule.Buy) and not isinstance(
        call.order, rule.MarketOrder | rule.LimitOrder
    ):
        later = call.order.value
    why = call.why.value if isinstance(call, rule.NoCall) else None
    return CallView(call.verb, rank, day.trade_date, day.prices_session, later, why), None


def _stop(
    call: rule.Call | None, shown: Shown | None, quantity: Decimal, day: rule.Day | None
) -> tuple[Stop | None, str | None]:
    if day is None or call is None or isinstance(call, rule.NoCall):
        return None, "Today has no stop line for it, so none is shown."
    if shown is None:
        return None, "There is no price to measure the stop line from."
    facts = call.facts
    distance = shown.price - facts.ema200
    return (
        Stop(
            line=facts.ema200,
            session=day.prices_session,
            distance=distance,
            distance_pct=_ratio(distance * HUNDRED, shown.price, PERCENT),
            to_line=money(quantity * distance),
            met=rule.trend(facts.close, facts.ema50, facts.ema200) == -1,
        ),
        None,
    )


def _terms(
    session: Session, instrument: Instrument, entry: Entry, rules: list[Rule], today: date
) -> tuple[Terms | None, str | None]:
    tax_class = tax_class_of(session, instrument)
    turning: dict[date, Decimal] = {}
    long_term = ZERO
    for lot in entry.lots:
        term = term_of(rules, tax_class, lot.acquired_on, today)
        if term.term is None:
            return None, term.reason
        if term.term is TaxTerm.LONG or term.long_term_from is None:
            long_term += lot.remaining_quantity
        else:
            on = term.long_term_from
            turning[on] = turning.get(on, ZERO) + lot.remaining_quantity
    return (
        Terms(
            tuple(Turning(on, (on - today).days, q) for on, q in sorted(turning.items())),
            long_term,
        ),
        None,
    )


def _market(session: Session, now: datetime, feed: FeedStatus | None) -> MarketNow:
    calendar = load_calendar(session)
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
    market = _market(session, now, feed)
    live = market.open and feed is not None and isinstance(feed.phase, Live)
    book = portfolio(session, now, rates=False)
    broker = book.broker
    found = today_store.today(session, now)
    day = None if found.stored is None else found.stored.day
    calls = {} if day is None else {c.stock.isin: c for c in day.calls}

    if broker is None:
        return Tracker(now, market, None, found.waiting, None, (), _totals((), {}, None, {}, today))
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
    entries = {i: _entry(rows.get(i), checks[i], today) for i in held}
    closes = latest_closes(session, held, today)
    before = closes_before(session, {i: p.day for i, p in closes.items()})
    first = min(
        (b.on for e in entries.values() if isinstance(e, Entry) for b in e.buys), default=today
    )
    index_closes = _index_closes(
        session, first, max((p.day for p in closes.values()), default=today)
    )
    rules = stored_rules(session)
    realised: dict[int, list[RealisedItem]] = {}

    positions = []
    for instrument_id, quantity in held.items():
        instrument = instruments[instrument_id]
        close = closes.get(instrument_id)
        quote = quotes.get(Symbol("isin", instrument.isin))
        shown = shown_price(close, before.get(instrument_id), quote, live, today)
        got = entries[instrument_id]
        entry = got if isinstance(got, Entry) else None
        compared: tuple[Versus | NoVersus, ...] = ()
        terms, terms_missing = None, None
        if entry is not None:
            if close is None:
                compared = tuple(NoVersus(name, "No close is stored.") for _, name in INDICES)
            else:
                at_close = money(quantity * close.value)
                compared = versus(entry.lots, at_close, close.day, index_closes)
            terms, terms_missing = _terms(session, instrument, entry, rules, today)
        call = calls.get(instrument.isin)
        hedge = instrument.asset_class in (AssetClass.GOLD, AssetClass.SILVER)
        view, call_missing = _call(call, day, hedge)
        stop, stop_missing = _stop(call, shown, quantity, day)
        tax = None
        if shown is not None:
            sale = PlannedSale(instrument_id, quantity, shown.price)
            tax = plan_tax(session, account, [sale], today, realised)
        positions.append(
            Position(
                instrument=instrument,
                quantity=quantity,
                reconciliation=checks[instrument_id],
                entry=entry,
                entry_missing=got if isinstance(got, str) else None,
                shown=shown,
                versus=compared,
                stop=stop,
                stop_missing=stop_missing,
                call=view,
                call_missing=call_missing,
                terms=terms,
                terms_missing=terms_missing,
                tax=tax,
            )
        )
    positions.sort(key=lambda p: (p.value is None, -(p.value or ZERO), p.instrument.symbol or ""))
    together = None
    sales = [
        PlannedSale(p.instrument.id, p.quantity, p.shown.price)
        for p in positions
        if p.shown is not None
    ]
    if sales:
        together = plan_tax(session, account, sales, today, realised)
    return Tracker(
        now=now,
        market=market,
        synced_at=broker.synced_at,
        today_waiting=found.waiting,
        calls_from=None if day is None else day.trade_date,
        positions=tuple(positions),
        totals=_totals(positions, index_closes, together, closes, today),
    )


def _totals(
    positions: Sequence[Position],
    index_closes: Mapping[str, Sequence[Close]],
    tax: PlanTax | None,
    closes: Mapping[int, Price],
    today: date,
) -> Totals:
    priced = [p for p in positions if p.value is not None]
    with_entry = [p for p in priced if p.entry is not None and p.gain is not None]
    invested = sum((p.entry.invested for p in with_entry if p.entry), ZERO)
    gain = sum((p.gain for p in with_entry if p.gain is not None), ZERO)
    changed = [p for p in positions if p.day_change is not None]
    day_change = sum((p.day_change for p in changed if p.day_change is not None), ZERO)
    before = sum(
        (p.quantity * p.shown.previous for p in changed if p.shown and p.shown.previous), ZERO
    )
    compared: tuple[Versus | NoVersus, ...] = ()
    lotted = [p for p in positions if p.entry is not None and p.instrument.id in closes]
    if lotted:
        lots = [lot for p in lotted if p.entry is not None for lot in p.entry.lots]
        at_close = sum((money(p.quantity * closes[p.instrument.id].value) for p in lotted), ZERO)
        on = max(closes[p.instrument.id].day for p in lotted)
        compared = versus(lots, at_close, on, index_closes)
    return Totals(
        value=sum((p.value for p in priced if p.value is not None), ZERO),
        unpriced=len(positions) - len(priced),
        invested=invested,
        gain=gain,
        gain_pct=_pct(gain, invested),
        without_entry=sum(1 for p in positions if p.entry is None),
        day_change=day_change,
        day_change_pct=_pct(day_change, money(before)),
        day_change_left_out=len(positions) - len(changed),
        versus=compared,
        stops_met=sum(1 for p in positions if p.stop is not None and p.stop.met),
        tax=tax,
    )
