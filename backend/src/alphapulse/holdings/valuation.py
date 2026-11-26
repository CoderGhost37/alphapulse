"""Each holding's end-of-day value, gain, weight and XIRR, per account and in total.

Holding. One account's position in one instrument or scheme, replayed from its ledger by the
lot engine, so the quantity and cost are the open lots' to the paisa.

Cost. The invested cost is what the open lots still carry of their cost and their acquisition
fees, shared over sells by the engine's cumulative rounding. A bonus lot costs nothing.

Price. A share or ETF is valued at its latest stored daily close up to today, a scheme at its
latest AMFI NAV up to today. A price more than 7 days old is marked stale with why. With no
price at all the value, gain, weight and XIRR are missing with the reason, never 0.

Value is the quantity times the price, rounded half to even to 4 places. The unrealised gain
is the value less the invested cost, and its percent is of the invested cost. A weight is the
holding's value as a percent of the total value of every priced holding.

XIRR. Money put in is negative: a buy or switch in costs its amount plus fees. Money out is
positive: a sell or switch out brings its amount less fees, and an IDCW payout or share
dividend its gross amount, before TDS, since TDS is tax paid on Kushagra's behalf and every
other flow is before tax. A dividend reinvestment moves no money, so it is not a flow.

Demerger. A demerger moves cost from one holding to another and no money, so neither holding
has a rate of its own afterwards: its XIRR is missing with that reason, and the totals, which
take both, still count every rupee. Shares allotted in one are held from its ex-date.

Groww. A holding in the Groww demat carries its reconciliation against Groww's latest sync. A
holding Groww lists with no ledger in that account, neither a transaction nor shares allotted
in a demerger, has no lots yet, so it is valued apart from the ledger at Groww's quantity and
left out of the totals, weights and XIRR.

Income. A holding's income received is the gross of its dividends and IDCW payouts, with the
TDS deducted from them alongside. The value today closes the flows on
today's date. Totals take every flow of every holding in the group.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, Decimal, localcontext
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import BrokerBook, Check, broker_book, check
from alphapulse.ledger.actions import pending
from alphapulse.ledger.rebuild import book_of, day_text, describe
from alphapulse.lots.engine import LotBook, through_demerger
from alphapulse.lots.store import Holding, InstrumentHolding, SchemeHolding, holdings
from alphapulse.maths.xirr import (
    DEFAULT_LOWER,
    DEFAULT_UPPER,
    CashFlow,
    XirrConverged,
    XirrMultipleRoots,
    XirrNoRoot,
    XirrNoSignChange,
    xirr,
)
from alphapulse.models import (
    Account,
    Instrument,
    NavSnapshot,
    PriceBar,
    Scheme,
    SchemeTaxClassification,
    Transaction,
)
from alphapulse.models import CashFlow as CashFlowRow
from alphapulse.models.enums import CashFlowKind, Source, Timeframe, TransactionType
from alphapulse.scoring.sector_index import STALE_DAYS

MONEY = Decimal("0.0001")
PERCENT = Decimal("0.0001")
HUNDRED = Decimal(100)
INVESTED = frozenset({TransactionType.BUY, TransactionType.SWITCH_IN})
RETURNED = frozenset({TransactionType.SELL, TransactionType.SWITCH_OUT})


class PriceKind(StrEnum):
    CLOSE = "close"
    NAV = "nav"


@dataclass(frozen=True)
class Price:
    kind: PriceKind
    value: Decimal
    day: date
    stale: str | None


@dataclass(frozen=True)
class Flow:
    on: date
    amount: Decimal
    what: str
    # A dividend or IDCW payout. The Overview's index twin leaves these out on both sides.
    dividend: bool = False


@dataclass(frozen=True)
class Xirr:
    """`percent` is the annual rate in percent, or None with `reason`."""

    percent: Decimal | None
    reason: str | None
    flows: tuple[Flow, ...]
    npv_residual: Decimal | None


@dataclass(frozen=True)
class HoldingValue:
    holding: Holding
    account: Account
    target: Instrument | Scheme
    # `equity`, `gold` or `silver` for a listed instrument; a scheme's tax class, or
    # `unclassified` before AMFI's file classified it.
    asset_class: str
    book: LotBook
    quantity: Decimal
    cost: Decimal
    fees: Decimal
    price: Price | None
    missing_price: str | None
    value: Decimal | None
    realised_gain: Decimal
    # Gross dividends and IDCW payouts, and the TDS deducted from them.
    income: Decimal
    income_tds: Decimal
    payouts: int
    # The ledger's flows, without the value today.
    flows: tuple[Flow, ...]
    xirr: Xirr
    issues: tuple[str, ...]
    pending_actions: tuple[str, ...]
    weight: Decimal | None = None
    # Against Groww's latest sync, for a share or ETF in the Groww demat.
    reconciliation: Check | None = None

    @property
    def invested(self) -> Decimal:
        return self.cost + self.fees

    @property
    def gain(self) -> Decimal | None:
        return None if self.value is None else self.value - self.invested

    @property
    def gain_percent(self) -> Decimal | None:
        return _percent(self.gain, self.invested)

    @property
    def key(self) -> str:
        """How a route names the holding's target: the ISIN, or the AMFI code."""
        target = self.target
        return target.isin if isinstance(target, Instrument) else str(target.amfi_code)

    @property
    def label(self) -> str:
        target = self.target
        if isinstance(target, Instrument):
            return target.symbol or target.name
        return target.name


@dataclass(frozen=True)
class WithoutLots:
    """A holding Groww lists that has no transaction in the Groww demat."""

    account: Account
    target: Instrument
    quantity: Decimal
    average_price: Decimal | None
    price: Price | None
    missing_price: str | None
    value: Decimal | None
    reconciliation: Check

    @property
    def label(self) -> str:
        return self.target.symbol or self.target.name


@dataclass(frozen=True)
class Totals:
    invested: Decimal
    value: Decimal | None
    # Invested cost of the priced holdings only, which the gain is measured against.
    priced_invested: Decimal
    unpriced: int
    xirr: Xirr
    income: Decimal
    income_tds: Decimal

    @property
    def gain(self) -> Decimal | None:
        return None if self.value is None else self.value - self.priced_invested

    @property
    def gain_percent(self) -> Decimal | None:
        return _percent(self.gain, self.priced_invested)


@dataclass(frozen=True)
class AccountHoldings:
    account: Account
    holdings: list[HoldingValue]
    totals: Totals
    without_lots: list[WithoutLots] = field(default_factory=list)


@dataclass(frozen=True)
class Portfolio:
    as_of: date
    accounts: list[AccountHoldings]
    totals: Totals
    broker: BrokerBook | None = None

    @property
    def without_lots(self) -> list[WithoutLots]:
        return [row for group in self.accounts for row in group.without_lots]


def _percent(part: Decimal | None, whole: Decimal) -> Decimal | None:
    if part is None or whole == 0:
        return None
    with localcontext() as context:
        context.prec = 60
        return (part / whole * HUNDRED).quantize(PERCENT, ROUND_HALF_EVEN)


def money(value: Decimal) -> Decimal:
    with localcontext() as context:
        context.prec = 60
        return value.quantize(MONEY, ROUND_HALF_EVEN)


def _units(quantity: Decimal) -> str:
    return f"{quantity.normalize():f}"


def latest_closes(session: Session, instrument_ids: Iterable[int], today: date) -> dict[int, Price]:
    ids = list(instrument_ids)
    if not ids:
        return {}
    end = datetime.combine(today + timedelta(days=1), time(), IST)
    rows = session.execute(
        select(PriceBar.instrument_id, PriceBar.starts_at, PriceBar.close)
        .where(
            PriceBar.instrument_id.in_(ids),
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at < end,
        )
        .ext(distinct_on(PriceBar.instrument_id))
        .order_by(PriceBar.instrument_id, PriceBar.starts_at.desc())
    )
    found = {}
    for instrument_id, starts_at, close in rows:
        day = starts_at.astimezone(IST).date()
        found[instrument_id] = Price(
            PriceKind.CLOSE, close, day, _stale(PriceKind.CLOSE, day, today)
        )
    return found


def latest_navs(session: Session, scheme_ids: Iterable[int], today: date) -> dict[int, Price]:
    ids = list(scheme_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(NavSnapshot.scheme_id, NavSnapshot.nav_date, NavSnapshot.nav)
        .where(NavSnapshot.scheme_id.in_(ids), NavSnapshot.nav_date <= today)
        .ext(distinct_on(NavSnapshot.scheme_id))
        .order_by(NavSnapshot.scheme_id, NavSnapshot.nav_date.desc())
    )
    return {
        scheme_id: Price(PriceKind.NAV, nav, day, _stale(PriceKind.NAV, day, today))
        for scheme_id, day, nav in rows
    }


def _stale(kind: PriceKind, day: date, today: date) -> str | None:
    if day >= today - timedelta(days=STALE_DAYS):
        return None
    if kind is PriceKind.CLOSE:
        return (
            f"The latest stored close is from {day_text(day)}, more than {STALE_DAYS} days "
            "ago. Upstox has sent no newer bar, or the daily bars job has not run since."
        )
    return (
        f"The latest stored NAV is from {day_text(day)}, more than {STALE_DAYS} days ago. AMFI "
        "has published no newer NAV for the scheme, or the NAV job has not run since."
    )


def _missing_price(instrument: Instrument | None) -> str:
    if instrument is not None:
        return (
            f"No daily bar is stored for {instrument.symbol or instrument.name}. The daily bars "
            "job fetches every held share and ETF Upstox lists, so it arrives with its next run."
        )
    return "No NAV is stored for this scheme. AMFI's NAV job stores it with its next run."


def _scheme_classes(session: Session, scheme_ids: Iterable[int]) -> dict[int, str]:
    ids = list(scheme_ids)
    rows = session.execute(
        select(
            SchemeTaxClassification.scheme_id,
            SchemeTaxClassification.override_class,
            SchemeTaxClassification.derived_class,
        ).where(SchemeTaxClassification.scheme_id.in_(ids))
    )
    return {scheme_id: (override or derived).value for scheme_id, override, derived in rows}


def _flows(session: Session, holding: Holding) -> list[Flow]:
    instrument_id = holding.instrument_id if isinstance(holding, InstrumentHolding) else None
    scheme_id = holding.scheme_id if isinstance(holding, SchemeHolding) else None
    flows = []
    rows = session.scalars(
        select(Transaction)
        .where(
            Transaction.account_id == holding.account_id,
            Transaction.instrument_id.is_not_distinct_from(instrument_id),
            Transaction.scheme_id.is_not_distinct_from(scheme_id),
        )
        .order_by(Transaction.trade_date, Transaction.id)
    )
    for row in rows:
        what = f"{row.type.value.replace('_', ' ')} {_units(row.quantity)} (transaction {row.id})"
        if row.type in INVESTED:
            flows.append(Flow(row.trade_date, -(row.amount + row.fees), what.capitalize()))
        elif row.type in RETURNED:
            flows.append(Flow(row.trade_date, row.amount - row.fees, what.capitalize()))
    for payout in _cash_flows(session, holding):
        if payout.kind is CashFlowKind.DIVIDEND:
            tds = f", gross before ₹{payout.tds.normalize():f} TDS" if payout.tds else ""
            what = f"Dividend{tds} (payout {payout.id})"
            flows.append(Flow(payout.paid_on, payout.amount, what, dividend=True))
        else:
            flows.append(Flow(payout.paid_on, -payout.amount, f"Charge (cash flow {payout.id})"))
    return sorted(flows, key=lambda flow: flow.on)


def _cash_flows(session: Session, holding: Holding) -> list[CashFlowRow]:
    instrument_id = holding.instrument_id if isinstance(holding, InstrumentHolding) else None
    scheme_id = holding.scheme_id if isinstance(holding, SchemeHolding) else None
    return list(
        session.scalars(
            select(CashFlowRow)
            .where(
                CashFlowRow.account_id == holding.account_id,
                CashFlowRow.instrument_id.is_not_distinct_from(instrument_id),
                CashFlowRow.scheme_id.is_not_distinct_from(scheme_id),
            )
            .order_by(CashFlowRow.paid_on, CashFlowRow.id)
        )
    )


def solve(flows: Sequence[Flow], value: Decimal | None, today: date, missing: str | None) -> Xirr:
    """XIRR of the flows closed by the value today. `missing` says why there is no value when
    something is still held.
    """
    every = list(flows)
    if value is not None and value != 0:
        every.append(Flow(today, value, "Value today"))
    if missing is not None:
        return Xirr(None, missing, tuple(every), None)
    result = xirr(CashFlow(flow.on, flow.amount) for flow in every)
    match result:
        case XirrConverged(rate, residual):
            with localcontext() as context:
                context.prec = 60
                percent = (rate * HUNDRED).quantize(PERCENT, ROUND_HALF_EVEN)
            return Xirr(percent, None, tuple(every), residual)
        case XirrNoSignChange():
            reason = (
                "Every flow, netted by date, is money in or every one is money out, so no rate "
                "exists."
            )
        case XirrNoRoot():
            reason = (
                f"No rate from {DEFAULT_LOWER * HUNDRED:f}% to {DEFAULT_UPPER * HUNDRED:,f}% a "
                "year brings the flows to zero."
            )
        case XirrMultipleRoots(rates):
            shown = ", ".join(f"{rate * HUNDRED:.2f}%" for rate in rates)
            reason = f"The flows change sign more than once and {len(rates)} rates fit: {shown}."
    return Xirr(None, reason, tuple(every), None)


def _pending_actions(session: Session, holding: InstrumentHolding, today: date) -> list[str]:
    """Splits and bonuses Upstox lists or an uploaded file states that are not entered and
    found shares of the holding at the start of their ex-date. Stored closes are adjusted for
    them, so the quantity and the close are on different bases.
    """
    messages = []
    accounts = [holding.account_id]
    for item in pending(session, holding.instrument_id, accounts=accounts, today=today):
        who = "Upstox lists" if item.source is Source.UPSTOX else "An uploaded NSE file states"
        disputed = f" {item.dispute}." if item.dispute else ""
        entered = "is not entered" if item.entered_id is None else "differs from the entry"
        messages.append(
            f"{who} a {item.ratio_from}:{item.ratio_to} {item.type.value} with ex-date "
            f"{day_text(item.ex_date)} that {entered}.{disputed} Stored closes are adjusted "
            "for it, so until it is confirmed the quantity and the close are on different bases "
            "and the value is wrong."
        )
    return messages


DEMERGER_NO_RATE = (
    "A demerger moved cost between this holding and another with no money moving, so this "
    "holding has no rate of its own. The totals count both."
)


def _fraction(quantity: Decimal) -> str:
    part = quantity - quantity.to_integral_value(ROUND_FLOOR)
    return (
        f"The lots hold {_units(quantity)}, and a demat holds whole shares. A bonus or demerger "
        f"allotted the {_units(part)} of a share and the company paid cash for it: record that "
        f"as a sell of {_units(part)} on the day the cash came, at the cash divided by "
        f"{_units(part)}."
    )


RATE_SKIPPED = "The rate was not worked out for this read."


def _rate(
    flows: Sequence[Flow], value: Decimal | None, today: date, missing: str | None, rates: bool
) -> Xirr:
    """The XIRR, or with `rates` off none at all: its solver is the slow part of a read, and a
    reader that shows no rate need not pay for it.
    """
    if rates:
        return solve(flows, value, today, missing)
    return Xirr(None, RATE_SKIPPED, tuple(flows), None)


def _value(
    session: Session,
    holding: Holding,
    account: Account,
    target: Instrument | Scheme,
    asset_class: str,
    price: Price | None,
    today: date,
    rates: bool = True,
) -> HoldingValue:
    book = book_of(session, holding)
    open_lots = [
        lot for lot in book.lots if lot.remaining_quantity > 0 and lot.available_from <= today
    ]
    quantity = sum((lot.remaining_quantity for lot in open_lots), Decimal(0))
    cost = sum((lot.remaining_cost for lot in open_lots), Decimal(0))
    fees = sum((lot.remaining_fees for lot in open_lots), Decimal(0))
    instrument = target if isinstance(target, Instrument) else None
    missing = None
    value = None
    if quantity > 0:
        if price is None:
            missing = _missing_price(instrument)
        else:
            value = money(quantity * price.value)
    realised = sum(
        (m.proceeds - m.sale_fees - m.cost - m.acquisition_fees for m in book.matches),
        Decimal(0),
    )
    flows = _flows(session, holding)
    dividends = [row for row in _cash_flows(session, holding) if row.kind is CashFlowKind.DIVIDEND]
    pending: list[str] = []
    issues = [describe(issue, book) for issue in book.issues]
    if isinstance(holding, InstrumentHolding) and book.lots:
        pending = _pending_actions(session, holding, today)
        if quantity != quantity.to_integral_value():
            issues.append(_fraction(quantity))
    no_rate = missing
    if no_rate is None and (
        book.entitlements or any(through_demerger(lot.origin) for lot in book.lots)
    ):
        no_rate = DEMERGER_NO_RATE
    return HoldingValue(
        holding=holding,
        account=account,
        target=target,
        asset_class=asset_class,
        book=book,
        quantity=quantity,
        cost=cost,
        fees=fees,
        price=price,
        missing_price=missing,
        value=value,
        realised_gain=realised,
        income=sum((row.amount for row in dividends), Decimal(0)),
        income_tds=sum((row.tds for row in dividends), Decimal(0)),
        payouts=len(dividends),
        flows=tuple(flows),
        xirr=_rate(flows, value, today, no_rate, rates),
        issues=tuple(issues),
        pending_actions=tuple(pending),
    )


def _totals(
    rows: Sequence[HoldingValue], flows: Sequence[Flow], today: date, rates: bool = True
) -> Totals:
    held = [row for row in rows if row.quantity > 0]
    priced = [row for row in held if row.value is not None]
    unpriced = len(held) - len(priced)
    value = sum((row.value for row in priced if row.value is not None), Decimal(0))
    missing = None
    if unpriced:
        missing = (
            f"{unpriced} {'holding has' if unpriced == 1 else 'holdings have'} no price, so the "
            "total has no value today to close the flows."
        )
    return Totals(
        invested=sum((row.invested for row in held), Decimal(0)),
        value=value if priced or not held else None,
        priced_invested=sum((row.invested for row in priced), Decimal(0)),
        unpriced=unpriced,
        xirr=_rate(flows, value, today, missing, rates),
        income=sum((row.income for row in rows), Decimal(0)),
        income_tds=sum((row.income_tds for row in rows), Decimal(0)),
    )


def _without_lots(
    broker: BrokerBook,
    instruments: dict[int, Instrument],
    closes: dict[int, Price],
    traded: set[int],
) -> list[WithoutLots]:
    rows = []
    for instrument_id, snapshot in broker.snapshots.items():
        if instrument_id in traded:
            continue
        instrument = instruments[instrument_id]
        price = closes.get(instrument_id)
        held = snapshot.quantity > 0
        rows.append(
            WithoutLots(
                account=broker.account,
                target=instrument,
                quantity=snapshot.quantity,
                average_price=snapshot.average_price,
                price=price,
                missing_price=_missing_price(instrument) if held and price is None else None,
                value=money(snapshot.quantity * price.value) if price is not None else None,
                reconciliation=check(broker, instrument_id, None),
            )
        )
    return sorted(rows, key=_largest_first)


def _largest_first(row: HoldingValue | WithoutLots) -> tuple[bool, Decimal, str]:
    return row.value is None, -(row.value or Decimal(0)), row.label.lower()


def portfolio(session: Session, now: datetime, *, rates: bool = True) -> Portfolio:
    """Every holding by account, with totals per account and for the whole book, and Groww's
    holdings that have no lots yet. With `rates` off no XIRR is worked out.
    """
    today = now.astimezone(IST).date()
    found = holdings(session)
    broker = broker_book(session)
    accounts = {row.id: row for row in session.scalars(select(Account))}
    instrument_ids = [h.instrument_id for h in found if isinstance(h, InstrumentHolding)]
    scheme_ids = [h.scheme_id for h in found if isinstance(h, SchemeHolding)]
    listed_ids = set(instrument_ids) | set(broker.snapshots if broker else ())
    instruments = {
        row.id: row
        for row in session.scalars(select(Instrument).where(Instrument.id.in_(listed_ids)))
    }
    schemes = {
        row.id: row for row in session.scalars(select(Scheme).where(Scheme.id.in_(scheme_ids)))
    }
    closes = latest_closes(session, listed_ids, today)
    navs = latest_navs(session, scheme_ids, today)
    classes = _scheme_classes(session, scheme_ids)

    rows: list[HoldingValue] = []
    for holding in found:
        account = accounts[holding.account_id]
        if isinstance(holding, InstrumentHolding):
            instrument = instruments[holding.instrument_id]
            row = _value(
                session,
                holding,
                account,
                instrument,
                instrument.asset_class.value,
                closes.get(instrument.id),
                today,
                rates,
            )
            if broker is not None and account.id == broker.account.id:
                row = replace(row, reconciliation=check(broker, instrument.id, row.book))
            rows.append(row)
        else:
            scheme = schemes[holding.scheme_id]
            asset_class = classes.get(scheme.id, "unclassified")
            rows.append(
                _value(
                    session,
                    holding,
                    account,
                    scheme,
                    asset_class,
                    navs.get(scheme.id),
                    today,
                    rates,
                )
            )

    whole = _totals(rows, [flow for row in rows for flow in row.flows], today, rates)
    if whole.value:
        rows = [_weighted(row, whole.value) for row in rows]
    by_account: dict[int, list[HoldingValue]] = defaultdict(list)
    for row in rows:
        by_account[row.account.id].append(row)
    unlotted: list[WithoutLots] = []
    if broker is not None:
        traded = {
            h.instrument_id
            for h in found
            if isinstance(h, InstrumentHolding) and h.account_id == broker.account.id
        }
        unlotted = _without_lots(broker, instruments, closes, traded)
        if unlotted:
            by_account.setdefault(broker.account.id, [])
    groups = [
        AccountHoldings(
            account=accounts[account_id],
            holdings=sorted(members, key=lambda row: (row.quantity == 0, *_largest_first(row))),
            totals=_totals(members, [flow for row in members for flow in row.flows], today, rates),
            without_lots=[row for row in unlotted if row.account.id == account_id],
        )
        for account_id, members in sorted(by_account.items())
    ]
    return Portfolio(as_of=today, accounts=groups, totals=whole, broker=broker)


def _weighted(row: HoldingValue, total: Decimal) -> HoldingValue:
    return replace(row, weight=_percent(row.value, total))
