"""What each Overview card reads, through the readers the other screens already use.

The book. The holdings are Portfolio's: every holding with a ledger, valued as Portfolio values
it, and Groww's holdings with no lots yet at Groww's quantity. The index card counts only the
first, as Portfolio's totals do, and says what it leaves out.

Each card returns its figures or the reason it cannot, so one card that cannot be worked out
never hides the others.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import Reconciliation
from alphapulse.holdings.lots import TaxClass, tax_class_of, term_of
from alphapulse.holdings.valuation import HoldingValue, Portfolio
from alphapulse.ledger.rebuild import describe
from alphapulse.lots.engine import NOT_BLOCKING, LotBook, through_demerger
from alphapulse.lots.store import Holding
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import (
    IndexBar,
    Instrument,
    InstrumentSector,
    Sector,
    Transaction,
    TrendCalmReview,
)
from alphapulse.models.enums import AssetClass, PlanAction, TaxAssetClass, TaxTerm
from alphapulse.overview import figures
from alphapulse.overview.figures import Allowance, Share, SoonLot
from alphapulse.overview.twin import Close, NoTwin, Twin, index_twin
from alphapulse.picks import method
from alphapulse.picks import read as picks_read
from alphapulse.picks.plan import SALES, PlanWaiting
from alphapulse.picks.plan_store import PlannedToday, Step
from alphapulse.scoring.sector_index import STALE_DAYS
from alphapulse.suggestions.build import PICKS_SYNC_DAYS
from alphapulse.suggestions.inputs import AMC_DUE_DAY
from alphapulse.tax.choice import NoRuleError, choose_rule
from alphapulse.tax.preview import financial_year, realised_year
from alphapulse.tax.rules import Rule, stored_rules
from alphapulse.trendcalm import rule as trendcalm_rule
from alphapulse.trendcalm import store as trendcalm_store
from alphapulse.upstox.market_indices import NIFTY_50

NO_SECTOR = figures.NO_SECTOR
EQUITY_CLASSES = frozenset({TaxAssetClass.LISTED_EQUITY_SHARE, TaxAssetClass.EQUITY_ORIENTED_FUND})
# Far enough back that a lot bought then is long-term today under any equity rule.
LONG_AGO = timedelta(days=800)


@dataclass(frozen=True)
class Position:
    """One thing he holds: a holding with a ledger, or a Groww holding with no lots yet."""

    # The ISIN, or the AMFI code: the same holding in two accounts shares it.
    key: str
    label: str
    name: str
    isin: str | None
    instrument_id: int | None
    scheme: bool
    metal: bool
    value: Decimal | None
    # Value less what the open lots cost, and that cost. None for a Groww holding with no lots,
    # and for one whose ledger the app cannot vouch for.
    gain: Decimal | None
    invested: Decimal | None
    # Why the ledger's count cannot be trusted: the holding is then valued at Groww's count,
    # or with none to fall back on (`valued` false) not valued at all.
    unvouched: "Refused | None" = None
    valued: bool = True

    @property
    def hidden(self) -> bool:
        """Left out of the ring, the bars and the unpriced lists: its value is not known."""
        return not self.valued

    @property
    def stock(self) -> bool:
        return not self.scheme and not self.metal


def positions(book: Portfolio) -> list[Position]:
    """What he holds. A holding whose ledger fails `_unvouched` is valued at Groww's count, which
    is what he holds, with no gain; with no Groww count to fall back on its value is not shown.
    """
    found = []
    for group in book.accounts:
        for row in group.holdings:
            refused = _unvouched(row)
            quantity = row.quantity
            value = row.value
            valued = True
            if refused is not None:
                groww = _groww_count(row, book)
                valued = groww is not None
                if groww is not None:
                    quantity = groww
                    value = None if row.price is None else figures.money(groww * row.price.value)
                else:
                    value = None
            if quantity <= 0:
                continue
            target = row.target
            isin = target.isin if isinstance(target, Instrument) else None
            found.append(
                Position(
                    key=row.key,
                    label=row.label,
                    name=target.name,
                    isin=isin,
                    instrument_id=target.id if isinstance(target, Instrument) else None,
                    scheme=not isinstance(target, Instrument),
                    metal=isinstance(target, Instrument)
                    and target.asset_class is not AssetClass.EQUITY,
                    value=value,
                    gain=None if refused is not None else row.gain,
                    invested=None if refused is not None else row.invested,
                    unvouched=refused,
                    valued=valued,
                )
            )
        for unlotted in group.without_lots:
            if unlotted.quantity <= 0:
                continue
            target = unlotted.target
            found.append(
                Position(
                    key=target.isin,
                    label=unlotted.label,
                    name=target.name,
                    isin=target.isin,
                    instrument_id=target.id,
                    scheme=False,
                    metal=target.asset_class is not AssetClass.EQUITY,
                    value=unlotted.value,
                    gain=None,
                    invested=None,
                )
            )
    return found


@dataclass(frozen=True)
class Shared:
    """What several cards read, read once: the tax rules, and each holding's replayed book and
    tax class, which the realised report would otherwise read again.
    """

    rules: list[Rule]
    books: dict[Holding, LotBook]
    tax_classes: dict[Holding, TaxClass]


def shared(session: Session, book: Portfolio) -> Shared:
    rows = [row for group in book.accounts for row in group.holdings]
    return Shared(
        rules=stored_rules(session),
        books={row.holding: row.book for row in rows},
        tax_classes={row.holding: tax_class_of(session, row.target) for row in rows},
    )


@dataclass(frozen=True)
class Unvouched:
    label: str
    fix: "Fix | None"
    doubt: "Doubt | None"
    # Valued at Groww's count; false when the value is not shown.
    valued: bool


def unvouched_of(held: Sequence[Position]) -> tuple[Unvouched, ...]:
    """The holdings a card cannot vouch for, each once across accounts."""
    seen: dict[str, Unvouched] = {}
    for p in held:
        if p.unvouched is not None and p.key not in seen:
            seen[p.key] = Unvouched(p.label, p.unvouched.fix, p.unvouched.doubt, p.valued)
    return tuple(sorted(seen.values(), key=lambda u: u.label.lower()))


def unvouched_rows(book: Portfolio) -> tuple[Unvouched, ...]:
    """The same for the rows of Portfolio's book, for the allowance card, each once."""
    seen: dict[str, Unvouched] = {}
    for group in book.accounts:
        for row in group.holdings:
            refused = _unvouched(row)
            if refused is not None and row.quantity > 0 and row.key not in seen:
                valued = _groww_count(row, book) is not None
                seen[row.key] = Unvouched(row.label, refused.fix, refused.doubt, valued)
    return tuple(sorted(seen.values(), key=lambda u: u.label.lower()))


# Next steps.


@dataclass(frozen=True)
class NextStep:
    isin: str
    name: str
    symbol: str | None
    action: PlanAction
    shares: Decimal | None
    amount: Decimal | None
    # Groww shows part of the step done; `shares` are what is left.
    part_done: bool
    # Today flags the step's share count, so the card shows no count and sends him to Today.
    check: bool = False


@dataclass(frozen=True)
class NextSteps:
    # None when no usable fund list is stored.
    month: date | None
    waiting: PlanWaiting | None
    has_plan: bool
    steps: tuple[NextStep, ...]
    left: int
    total: int


def _flagged(step: Step) -> bool:
    """Today's own conditions for a step whose share count it warns about: a split or bonus
    since the step was priced, or a count Groww shows that the plan did not expect.
    """
    groww, line = step.groww, step.line
    if step.split_since is not None:
        return True
    if groww.differs and groww.left is None:
        return True
    return (
        line.action is PlanAction.SELL
        and groww.left is None
        and groww.quantity is not None
        and groww.quantity != line.shares
    )


def next_steps(planned: PlannedToday | None) -> NextSteps:
    """The current plan's first steps not done, as Today orders them: sales, then buys."""
    if planned is None:
        return NextSteps(None, None, False, (), 0, 0)
    if planned.plan is None:
        return NextSteps(planned.month.month, planned.waiting, False, (), 0, 0)
    open_steps = []
    late_split = bool(planned.plan.late_split)
    for step in planned.steps.values():
        line = step.line
        if not line.sized or line.placed_at is not None or step.groww.done:
            continue
        left = step.groww.left
        shares = line.shares if left is None else left
        amount = line.amount
        if left is not None and line.price is not None:
            amount = figures.money(left * line.price)
        check = late_split or _flagged(step)
        if check:
            shares = amount = None
        open_steps.append(
            (
                0 if line.action in SALES else 1,
                line.position,
                NextStep(
                    line.isin,
                    line.name,
                    line.symbol,
                    line.action,
                    shares,
                    amount,
                    left is not None and not check,
                    check,
                ),
            )
        )
    open_steps.sort(key=lambda item: (item[0], item[1]))
    return NextSteps(
        planned.month.month,
        None,
        True,
        tuple(item[2] for item in open_steps[:3]),
        len(open_steps),
        planned.plan.total,
    )


# Your money against an index fund.


@dataclass(frozen=True)
class IndexCard:
    value: Decimal
    # The latest price day among the holdings valued.
    value_as_of: date
    twin: Twin
    # Holdings priced more than `STALE_DAYS` days before `value_as_of`, with their price day.
    stale: tuple[tuple[str, date], ...] = ()
    # The oldest price day among the holdings valued.
    value_from: date | None = None

    @property
    def gain(self) -> Decimal:
        """Since the first trade, sold and held: the value and what he took out, less what he
        put in.
        """
        return self.value - self.twin.put_in

    @property
    def ahead(self) -> Decimal:
        """His value and what he took out, against the twin's value and what it paid out."""
        return self.value + self.twin.taken_out - self.twin.value - self.twin.paid_out


class Fix(StrEnum):
    """Where he puts right what keeps a card from its figures."""

    PORTFOLIO = "portfolio"
    ALERTS = "alerts"


class Doubt(StrEnum):
    """Why the app cannot vouch for a holding's ledger, in the order it is told."""

    # A split or bonus waits to be confirmed: the count and the price are on different bases.
    SPLIT_PENDING = "split_pending"
    # Groww's count differs from the imported trades.
    COUNT_DIFFERS = "count_differs"
    # The ledger does not add up.
    LEDGER = "ledger"


@dataclass(frozen=True)
class Refused:
    reason: str
    fix: Fix | None = None
    doubt: Doubt | None = None


@dataclass(frozen=True)
class LeftOut:
    """Groww's holdings with no lots, which Portfolio's totals leave out."""

    count: int
    value: Decimal
    unpriced: int


def left_out(book: Portfolio) -> LeftOut:
    rows = [row for row in book.without_lots if row.quantity > 0]
    priced = [row.value for row in rows if row.value is not None]
    return LeftOut(len(rows), figures.money(sum(priced, Decimal(0))), len(rows) - len(priced))


def _nifty_closes(session: Session, since: date, today: date) -> list[Close]:
    rows = session.execute(
        select(IndexBar.day, IndexBar.close)
        .where(
            IndexBar.index_code == NIFTY_50.code,
            IndexBar.day >= since - timedelta(days=10),
            IndexBar.day <= today,
        )
        .order_by(IndexBar.day)
    )
    return [Close(day, close) for day, close in rows]


def _units(quantity: Decimal) -> str:
    return f"{quantity.normalize():f}"


def _unvouched(row: HoldingValue) -> Refused | None:
    """Why the ledger's figures for one holding cannot be trusted against its price. A split or
    bonus waiting comes first: after a real split Groww's count differs too, and confirming the
    split is what puts both right.
    """
    if row.quantity > 0 and row.pending_actions:
        return Refused(
            f"A split or bonus of {row.label} is waiting to be confirmed, so its share count "
            "and its price are on different bases. Confirm it in Alerts.",
            Fix.ALERTS,
            Doubt.SPLIT_PENDING,
        )
    check = row.reconciliation
    if check is not None and check.status is Reconciliation.UNRECONCILED:
        held = "none" if check.held is None else _units(check.held)
        return Refused(
            f"Groww holds {_units(check.reported)} of {row.label} and your imported trades hold "
            f"{held}, so the comparison would pair the wrong count with the price. Upload the "
            "Groww trade export on Portfolio.",
            Fix.PORTFOLIO,
            Doubt.COUNT_DIFFERS,
        )
    blocking = [issue for issue in row.book.issues if issue.kind not in NOT_BLOCKING]
    if blocking:
        return Refused(
            f"The ledger of {row.label} does not add up yet: {describe(blocking[0], row.book)}",
            Fix.PORTFOLIO,
            Doubt.LEDGER,
        )
    return None


def _groww_count(row: HoldingValue, book: Portfolio) -> Decimal | None:
    """Groww's count of the holding, when its snapshot is no older than his latest recorded
    trade in it; None when there is none to fall back on.
    """
    check = row.reconciliation
    if check is None or book.broker is None:
        return None
    traded = [flow.on for flow in row.flows if not flow.dividend]
    if traded and book.broker.as_of < max(traded):
        return None
    return check.reported


def index_card(session: Session, book: Portfolio) -> IndexCard | Refused:
    rows = [row for group in book.accounts for row in group.holdings]
    if not rows:
        return Refused("No trade is in the ledger yet, so there is nothing to compare.")
    for row in rows:
        refused = _unvouched(row)
        if refused is not None:
            return refused
        bought = any(flow.amount < 0 and not flow.dividend for flow in row.flows)
        demerged = bool(row.book.entitlements) or any(
            through_demerger(lot.origin) for lot in row.book.lots
        )
        if row.quantity > 0 and not bought and not demerged:
            return Refused(
                f"{row.label} has lots but no dated buy in the ledger, so what went into it "
                "is not known.",
                Fix.PORTFOLIO,
            )
    if book.totals.unpriced or book.totals.value is None:
        return Refused(
            "A holding in the ledger has no price yet, so the value today is not known. It "
            "arrives with the next daily bars."
        )
    flows = [(flow.on, flow.amount) for row in rows for flow in row.flows if not flow.dividend]
    if not flows:
        return Refused("No trade is in the ledger yet, so there is nothing to compare.")
    first = min(day for day, _ in flows)
    twin = index_twin(flows, _nifty_closes(session, first, book.as_of))
    if isinstance(twin, NoTwin):
        return Refused(twin.reason)
    priced = [(row.label, row.price.day) for row in rows if row.quantity > 0 and row.price]
    newest = max((day for _, day in priced), default=book.as_of)
    stale = tuple(
        sorted((label, day) for label, day in priced if newest - day > timedelta(days=STALE_DAYS))
    )
    oldest = min((day for _, day in priced), default=book.as_of)
    return IndexCard(figures.money(book.totals.value), newest, twin, stale, oldest)


# This year's tax-free allowance.


@dataclass(frozen=True)
class AllowanceCard:
    financial_year: int
    figures: Allowance | None
    # Why there are no figures.
    reason: str | None
    # Why the realised report leaves the tax profile's figures out, as it says.
    profile_note: str | None
    # Sales Groww shows that are not in the imported trades: the used figure leaves them out.
    missing_sales: int


def missing_sales(book: Portfolio) -> int:
    """Holdings where Groww shows fewer shares than the lots hold: a sale not imported yet."""
    return sum(
        1
        for group in book.accounts
        for row in group.holdings
        if row.reconciliation is not None
        and row.reconciliation.status is Reconciliation.UNRECONCILED
        and row.reconciliation.held is not None
        and row.reconciliation.reported < row.reconciliation.held
    )


def allowance_card(session: Session, book: Portfolio, inputs: Shared) -> AllowanceCard:
    today = book.as_of
    year = financial_year(today)
    rules = inputs.rules
    found: Allowance | None = None
    reason: str | None = None
    note: str | None = None
    try:
        chosen = choose_rule(rules, TaxAssetClass.LISTED_EQUITY_SHARE, today - LONG_AGO, today)
    except NoRuleError as error:
        chosen = None
        reason = f"No stored tax rule gives this year's allowance: {error}."
    if chosen is not None and chosen.rule.exemption is None:
        reason = f"The stored rule {chosen.rule.code} states no allowance."
    elif chosen is not None and chosen.rule.exemption is not None:
        realised = realised_year(
            session,
            year,
            today,
            rules=rules,
            books=inputs.books,
            tax_classes=inputs.tax_classes,
        )
        note = realised.inputs.profile_note
        if not realised.tax.complete:
            reason = f"What this year's sales used is not known: {realised.tax.cannot_estimate[0]}"
        else:
            found = figures.allowance_used(
                chosen.rule.exemption,
                [line.remaining for line in realised.tax.charges if line.charge.exemption],
            )
    return AllowanceCard(year, found, reason, note, missing_sales(book))


@dataclass(frozen=True)
class Soon:
    lots: tuple[SoonLot, ...]
    # Equity lots with no tax term, which the list cannot place.
    unknown: int


def turning_soon(book: Portfolio, inputs: Shared) -> Soon:
    """Equity lots at a gain he could sell long-term within `figures.SOON_DAYS`. A holding whose
    ledger fails `_unvouched` has lots the app cannot trust, and a locked ELSS lot cannot be sold
    on its long-term day, so both are left out.
    """
    today = book.as_of
    found = []
    unknown = 0
    for group in book.accounts:
        for row in group.holdings:
            if row.quantity <= 0 or row.price is None or _unvouched(row) is not None:
                continue
            tax_class = inputs.tax_classes[row.holding]
            if tax_class.asset_class not in EQUITY_CLASSES:
                continue
            for lot in row.book.lots:
                if lot.remaining_quantity <= 0 or lot.available_from > today:
                    continue
                term = term_of(inputs.rules, tax_class, lot.acquired_on, today)
                if term.term is None:
                    unknown += 1
                    continue
                if term.term is not TaxTerm.SHORT or term.long_term_from is None:
                    continue
                if lot.locked_until is not None and lot.locked_until > term.long_term_from:
                    continue
                gain = (
                    figures.money(lot.remaining_quantity * row.price.value)
                    - lot.remaining_cost
                    - lot.remaining_fees
                )
                found.append(
                    SoonLot(
                        row.label,
                        term.long_term_from,
                        lot.remaining_quantity,
                        gain,
                        units=not isinstance(row.target, Instrument),
                    )
                )
    return Soon(tuple(figures.turning_soon(found, today)), unknown)


# Where your money is, by sector, and the largest holdings.


@dataclass(frozen=True)
class FundList:
    month: date
    isins: frozenset[str]


def fund_list(session: Session) -> FundList | None:
    """The current fund picks, or None before any usable month is stored."""
    month = picks_read.current_month(session)
    if month is None:
        return None
    ranked = picks_read.consensus_of(session, month).ranked[: method.LIST_SIZE]
    return FundList(month.month, frozenset(r.stock.isin for r in ranked))


@dataclass(frozen=True)
class TrendCalmList:
    review: TrendCalmReview
    isins: frozenset[str]


def trend_calm_list(session: Session) -> TrendCalmList | None:
    """The latest stored review's members, or None before any review is stored."""
    review = trendcalm_store.latest_review(session, trendcalm_rule.TREND20)
    if review is None:
        return None
    return TrendCalmList(
        review, frozenset(m.isin for m in trendcalm_store.as_review(review).members)
    )


@dataclass(frozen=True)
class Lists:
    """The two rules' current stocks, each read on its own. None when the rule has nothing
    stored yet or, with its `failed` flag, when it could not be read.
    """

    fund_month: date | None
    fund_list: frozenset[str] | None
    trend_calm: frozenset[str] | None
    # The latest stored review, read once for the ring and the rule card.
    review: TrendCalmReview | None = None
    fund_failed: bool = False
    trend_calm_failed: bool = False


def lists_of(
    fund: FundList | None, fund_failed: bool, trend: TrendCalmList | None, trend_failed: bool
) -> Lists:
    return Lists(
        fund_month=None if fund is None else fund.month,
        fund_list=None if fund is None else fund.isins,
        trend_calm=None if trend is None else trend.isins,
        review=None if trend is None else trend.review,
        fund_failed=fund_failed,
        trend_calm_failed=trend_failed,
    )


def lists(session: Session) -> Lists:
    return lists_of(fund_list(session), False, trend_calm_list(session), False)


@dataclass(frozen=True)
class Where:
    shares: tuple[Share, ...]
    total: Decimal
    unpriced: tuple[str, ...]
    # The money he said was waiting in Groww when he rebuilt the current plan.
    cash: Decimal | None
    cash_on: date | None
    # The plan could not be read, so any cash he stated is not known.
    cash_unknown: bool = False


def where(
    held: Sequence[Position],
    known: Lists,
    planned: PlannedToday | None,
    plan_failed: bool = False,
) -> Where:
    fund_list = set(known.fund_list or ())
    trend_calm = set(known.trend_calm or ())
    priced = [p for p in held if p.value is not None]
    shares = figures.by_kind(
        (
            figures.kind_of(
                scheme=p.scheme,
                metal=p.metal,
                isin=p.isin,
                fund_list=fund_list,
                trend_calm=trend_calm,
            ),
            p.value,
        )
        for p in priced
        if p.value is not None
    )
    cash = cash_on = None
    plan = None if planned is None else planned.plan
    if plan is not None and plan.row.cash_stated:
        cash = figures.money(plan.row.cash)
        cash_on = plan.row.built_at.astimezone(IST).date()
    return Where(
        tuple(shares),
        figures.money(sum((p.value for p in priced if p.value is not None), Decimal(0))),
        tuple(sorted(p.label for p in held if p.value is None and not p.hidden)),
        cash,
        cash_on,
        plan_failed,
    )


def _sector_names(session: Session, ids: Sequence[int]) -> dict[int, str]:
    rows = session.execute(
        select(InstrumentSector.instrument_id, Sector.name)
        .join(Sector, Sector.code == InstrumentSector.sector_code)
        .where(InstrumentSector.instrument_id.in_(ids))
    )
    return {instrument_id: name for instrument_id, name in rows}


@dataclass(frozen=True)
class Sectors:
    bars: tuple[Share, ...]
    stock_value: Decimal
    # The largest named sector, when it is above `figures.SECTOR_WARN_PCT`.
    heavy: Share | None
    # Stocks with no price, which the shares leave out.
    unpriced: int


def sectors(session: Session, held: Sequence[Position]) -> Sectors:
    stocks = [p for p in held if p.stock and p.value is not None]
    names = _sector_names(session, [p.instrument_id for p in stocks if p.instrument_id])
    bars = figures.largest_first(
        (names.get(p.instrument_id or 0, NO_SECTOR), p.value) for p in stocks if p.value is not None
    )
    total = sum((p.value for p in stocks if p.value is not None), Decimal(0))
    unpriced = sum(1 for p in held if p.stock and p.value is None and not p.hidden)
    return Sectors(tuple(bars), figures.money(total), figures.concentrated(bars), unpriced)


@dataclass(frozen=True)
class Largest:
    key: str
    label: str
    name: str
    value: Decimal
    percent: Decimal
    # Summed over the accounts that hold it. None when any has no lots or is not vouched for.
    gain: Decimal | None
    gain_percent: Decimal | None
    # Groww lists it with no lots yet, rather than its gain being withheld.
    no_lots: bool = False


def _summed(values: Sequence[Decimal | None]) -> Decimal | None:
    if any(value is None for value in values):
        return None
    return sum((value for value in values if value is not None), Decimal(0))


def largest(held: Sequence[Position]) -> tuple[Largest, ...]:
    """His largest holdings, each instrument or scheme once across his accounts."""
    groups: dict[str, list[Position]] = {}
    for p in held:
        if p.value is not None:
            groups.setdefault(p.key, []).append(p)
    total = sum((p.value for p in held if p.value is not None), Decimal(0))
    found = []
    for key, members in groups.items():
        value = sum((p.value for p in members if p.value is not None), Decimal(0))
        gain = _summed([p.gain for p in members])
        invested = _summed([p.invested for p in members])
        found.append(
            Largest(
                key=key,
                label=members[0].label,
                name=members[0].name,
                value=figures.money(value),
                percent=figures.percent(value, total),
                gain=gain,
                gain_percent=None
                if gain is None or not invested
                else figures.percent(gain, invested, Decimal("0.0001")),
                no_lots=any(p.invested is None and p.unvouched is None for p in members),
            )
        )
    found.sort(key=lambda row: (-row.value, row.label.lower()))
    return tuple(found[: figures.TOP_HOLDINGS])


def unpriced_count(held: Sequence[Position]) -> int:
    return len({p.key for p in held if p.value is None and not p.hidden})


# The two rules.


@dataclass(frozen=True)
class FundRule:
    month: date | None
    # When the next month's list is due: the AMCs' files arrive by about the 10th.
    next_due: date | None
    held: int | None
    size: int


def _held_of(isins: frozenset[str], held: Sequence[Position] | None) -> int | None:
    """How many of `isins` he holds, or None when his holdings could not be read."""
    if held is None:
        return None
    return len(isins & {p.isin for p in held if p.isin})


def fund_rule(known: Lists, held: Sequence[Position] | None) -> FundRule:
    if known.fund_month is None or known.fund_list is None:
        return FundRule(None, None, None, method.LIST_SIZE)
    month = known.fund_month
    following = (month.replace(day=1) + timedelta(days=62)).replace(day=AMC_DUE_DAY)
    return FundRule(month, following, _held_of(known.fund_list, held), method.LIST_SIZE)


@dataclass(frozen=True)
class RecordPoint:
    day: date
    rule: str
    nifty: str


@dataclass(frozen=True)
class TrendCalmRule:
    latest_trade: date
    next_trade: date
    size: int
    held: int | None
    # From the stored record: percent a year over the whole replay, after charges and tax for
    # the rule, and the worst falls, as the record stores them.
    rule_a_year: str | None
    nifty_a_year: str | None
    rule_worst_fall: str | None
    nifty_worst_fall: str | None
    chart: tuple[RecordPoint, ...]
    # The latest review waits for its trade session's closes to fill its entry prices.
    review_open: bool = False
    # The trade session of the first review stored, where following the rule here began.
    started: date | None = None
    # A due review the job waits to publish until its signal session's closes are stored:
    # its signal and trade sessions and the session whose closes it waits for.
    waiting: tuple[date, date, date] | None = None


TREND_CALM_MISSING = "The Trend 20 rule has no stored review and record yet."


def _waiting(record: dict[str, Any]) -> tuple[date, date, date] | None:
    found = record.get("waiting")
    if not found:
        return None
    return (
        date.fromisoformat(found["signal_date"]),
        date.fromisoformat(found["trade_date"]),
        date.fromisoformat(found["prices_of"]),
    )


def trend_calm_rule(
    session: Session, row: TrendCalmReview | None, held: Sequence[Position] | None
) -> TrendCalmRule | str:
    """`row` is the latest stored review, as `lists` read it. The record and its waiting state
    are the stored run's, as the Trend 20 page reads them.
    """
    run = trendcalm_store.latest_run(session, trendcalm_rule.TREND20)
    waiting = None if run is None else _waiting(run.record)
    if row is None and waiting is not None:
        return (
            f"The first review, trading on {waiting[1].isoformat()}, waits for the closes of "
            f"{waiting[2].isoformat()}."
        )
    if row is None or run is None:
        return TREND_CALM_MISSING
    review = trendcalm_store.as_review(row)
    start = trendcalm_store.starting_point(session, trendcalm_rule.TREND20)
    _, trade = trendcalm_rule.next_review(review.signal, load_calendar(session))
    record = run.record
    whole = next((p for p in record.get("periods", []) if p.get("key") == "whole"), None)
    falls = record.get("worst_fall", {})
    isins = frozenset(m.isin for m in review.members)
    return TrendCalmRule(
        latest_trade=row.trade_date,
        next_trade=trade,
        size=len(isins),
        held=_held_of(isins, held),
        rule_a_year=None if whole is None else whole.get("rule"),
        nifty_a_year=None if whole is None else whole.get("nifty"),
        rule_worst_fall=falls.get("rule"),
        nifty_worst_fall=falls.get("nifty"),
        chart=tuple(
            RecordPoint(date.fromisoformat(p["day"]), str(p["rule"]), str(p["nifty"]))
            for p in record.get("chart", [])
        ),
        review_open=row.open,
        started=None if start is None else start.trade_date,
        waiting=waiting,
    )


# Is the data fresh?


@dataclass(frozen=True)
class Fresh:
    # The latest date the data is from. None when there is none.
    day: date | None
    fresh: bool
    # How many items lag: holdings with an old or no price, or Groww holdings whose lots do not
    # match. 0 for a source that has no items.
    behind: int


def _expected_month(today: date) -> date:
    """The latest fund month whose files should be in by today."""
    back = 1 if today.day >= AMC_DUE_DAY else 2
    month = today.replace(day=1)
    for _ in range(back):
        month = (month - timedelta(days=1)).replace(day=1)
    return month


@dataclass(frozen=True)
class Freshness:
    groww: Fresh
    prices: Fresh
    fund_list: Fresh
    trades: Fresh


def freshness(session: Session, book: Portfolio, fund_month: date | None) -> Freshness:
    """`fund_month` is the current fund month, as `lists` read it. The prices are those
    Portfolio's book valued each held share and ETF at.
    """
    today = book.as_of
    broker = book.broker
    synced = None if broker is None else broker.synced_at.astimezone(IST).date()
    groww = Fresh(synced, synced is not None and (today - synced).days <= PICKS_SYNC_DAYS, 0)

    prices_of = [
        row.price
        for group in book.accounts
        for row in group.holdings
        if row.quantity > 0 and isinstance(row.target, Instrument)
    ] + [row.price for row in book.without_lots if row.quantity > 0]
    behind = sum(1 for price in prices_of if price is None or price.stale is not None)
    latest = max((price.day for price in prices_of if price is not None), default=None)
    prices = Fresh(
        latest,
        latest is not None and behind == 0 and (today - latest).days <= STALE_DAYS,
        behind,
    )

    fund_list = Fresh(
        fund_month, fund_month is not None and fund_month >= _expected_month(today), 0
    )

    account = None if broker is None else broker.account
    traded = None
    if account is not None:
        traded = session.scalar(
            select(func.max(Transaction.trade_date)).where(Transaction.account_id == account.id)
        )
    unmatched = sum(1 for row in book.without_lots if row.quantity > 0) + sum(
        1
        for group in book.accounts
        for row in group.holdings
        if row.reconciliation is not None
        and row.reconciliation.status is not Reconciliation.RECONCILED
    )
    trades = Fresh(traded, broker is not None and unmatched == 0 and traded is not None, unmatched)
    return Freshness(groww, prices, fund_list, trades)
