"""What the Overview screen reads: one route with every card's figures, behind the portfolio
lock. Money and percents are strings. A card that cannot be worked out carries its reason and
leaves the others standing.
"""

import logging
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.valuation import Portfolio, portfolio
from alphapulse.models import TrendCalmReview
from alphapulse.models.enums import PlanAction
from alphapulse.overview import read
from alphapulse.overview.figures import MoneyKind, Share
from alphapulse.overview.read import Doubt, Fix
from alphapulse.picks import plan_store
from alphapulse.picks import read as picks_read
from alphapulse.picks.plan import PlanWaiting
from alphapulse.picks.plan_store import PlannedToday
from alphapulse.system_api import Db, Now
from alphapulse.trendcalm import rule as trendcalm_rule
from alphapulse.trendcalm import store as trendcalm_store

router = APIRouter(prefix="/api/overview", tags=["overview"])
logger = logging.getLogger(__name__)

MONEY = Decimal("0.01")
FAILED = "This card could not be worked out. The error is in the api's log."


def _money(value: Decimal) -> str:
    return str(value.quantize(MONEY))


def _maybe_money(value: Decimal | None) -> str | None:
    return None if value is None else _money(value)


def _text(value: Decimal) -> str:
    return f"{value.normalize():f}"


class OverviewCardOut(BaseModel):
    """A card's fields default to empty so a card can carry only its reason, and the schema
    still lists every field as sent.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class OverviewNextStepOut(BaseModel):
    isin: str
    name: str
    symbol: str | None
    action: PlanAction
    shares: str | None = Field(description="Shares to place; what is left when part is done.")
    amount: str | None = Field(description="About how many rupees, at the plan's price.")
    part_done: bool = Field(description="Groww shows part of the step done.")
    check: bool = Field(
        description="Today warns about the step's share count: no count is given, see Today."
    )


class OverviewNextStepsOut(OverviewCardOut):
    reason: str | None = None
    month: date | None = Field(default=None, description="The fund month. Null with no list.")
    has_plan: bool = False
    waiting: PlanWaiting | None = Field(default=None, description="Why there is no plan yet.")
    steps: list[OverviewNextStepOut] = Field(
        default_factory=list, description="The first three steps not done: sales, then buys."
    )
    left: int = Field(default=0, description="Steps not done.")
    total: int = Field(default=0, description="Steps that can be placed.")


class OverviewTwinPointOut(BaseModel):
    day: date = Field(
        description="The last Nifty 50 session of a month, the latest one, or a later trade."
    )
    priced_on: date = Field(description="The Nifty 50 close the twin is valued at.")
    put_in: str = Field(description="Rupees put in up to the day, net of what came out.")
    twin: str = Field(description="What the same rupees in the Nifty 50 were worth that day.")


class OverviewLeftOutOut(BaseModel):
    count: int = Field(description="Groww holdings with no lots, which the card leaves out.")
    value: str = Field(description="Their value at Groww's quantity and the latest closes.")
    unpriced: int


class OverviewStalePriceOut(BaseModel):
    label: str
    day: date = Field(description="The day of its latest stored close or NAV.")


class OverviewIndexOut(OverviewCardOut):
    reason: str | None = None
    fix: Fix | None = Field(default=None, description="Where to put right what the reason says.")
    value: str | None = Field(default=None, description="The holdings in the ledger, today.")
    value_as_of: date | None = Field(default=None, description="The latest price day valued.")
    value_from: date | None = Field(default=None, description="The oldest price day valued.")
    put_in: str | None = Field(default=None, description="Rupees put in, net of rupees out.")
    taken_out: str | None = Field(default=None, description="Every rupee he took out.")
    gain: str | None = Field(
        default=None, description="Value and rupees out less rupees in, sold and held."
    )
    twin_value: str | None = None
    twin_paid_out: str | None = Field(
        default=None, description="What the twin paid out of what he took out."
    )
    twin_short: str | None = Field(
        default=None, description="What he took out beyond what the twin had; 0 when none."
    )
    twin_short_since: date | None = Field(
        default=None, description="The first day he took out more than the twin had."
    )
    twin_gain: str | None = None
    ahead: str | None = Field(
        default=None,
        description="His value and rupees out less the twin's value and payouts; negative behind.",
    )
    twin_as_of: date | None = Field(default=None, description="The close the twin is valued at.")
    stale_prices: list[OverviewStalePriceOut] = Field(
        default_factory=list,
        description="Holdings priced more than 7 days before the newest price valued.",
    )
    points: list[OverviewTwinPointOut] = Field(default_factory=list)
    left_out: OverviewLeftOutOut | None = None


class OverviewUnvouchedOut(BaseModel):
    label: str
    fix: Fix | None = Field(description="Where to put its ledger right.")
    doubt: Doubt | None = Field(description="Why the app cannot vouch for it.")
    valued: bool = Field(
        description="Valued at Groww's count; false when its value is not shown at all."
    )


UNVOUCHED = (
    "Holdings whose ledger the app cannot vouch for, valued at Groww's count with no gain and "
    "left out of the lots."
)


def _unvouched(found: tuple[read.Unvouched, ...]) -> list[OverviewUnvouchedOut]:
    return [
        OverviewUnvouchedOut(label=u.label, fix=u.fix, doubt=u.doubt, valued=u.valued)
        for u in found
    ]


class OverviewSoonOut(BaseModel):
    name: str
    long_term_on: date
    quantity: str
    units: bool = Field(description="A mutual fund's units, not shares.")
    gain: str


class OverviewAllowanceOut(OverviewCardOut):
    reason: str | None = Field(default=None, description="Why the figures are missing.")
    financial_year: int | None = Field(default=None, description="2026 is FY 2026-27.")
    allowance: str | None = None
    used: str | None = None
    left: str | None = None
    above: str | None = Field(
        default=None, description="Long-term equity gains after set-off beyond the allowance."
    )
    profile_note: str | None = Field(
        default=None, description="Why the realised report leaves the tax profile's figures out."
    )
    missing_sales: int = Field(
        default=0,
        description="Sales Groww shows that are not in the imported trades, which the used "
        "figure leaves out.",
    )
    soon: list[OverviewSoonOut] | None = Field(
        default=None,
        description="Equity lots at a gain turning long-term in the next 60 days, at most five. "
        "Null when the lots could not be read.",
    )
    soon_reason: str | None = Field(default=None, description="Why `soon` is null.")
    soon_unknown: int = Field(default=0, description="Equity lots with no tax term to place.")
    unvouched: list[OverviewUnvouchedOut] = Field(default_factory=list, description=UNVOUCHED)


class OverviewSliceOut(BaseModel):
    kind: MoneyKind
    value: str
    percent: str


class OverviewWhereOut(OverviewCardOut):
    reason: str | None = None
    slices: list[OverviewSliceOut] = Field(default_factory=list)
    total: str | None = None
    unpriced: list[str] = Field(default_factory=list, description="Held with no price yet.")
    cash: str | None = Field(default=None, description="Cash he stated in the current plan.")
    cash_on: date | None = None
    cash_unknown: bool = Field(
        default=False, description="The plan could not be read, so stated cash is not known."
    )
    fund_list_known: bool = False
    trend_calm_known: bool = False
    fund_list_unreadable: bool = Field(
        default=False, description="The fund list could not be read: its stocks count as other."
    )
    trend_calm_unreadable: bool = Field(
        default=False, description="The Trend 20 list could not be read."
    )
    unvouched: list[OverviewUnvouchedOut] = Field(default_factory=list, description=UNVOUCHED)


class OverviewShareOut(BaseModel):
    label: str
    value: str
    percent: str


class OverviewSectorsOut(OverviewCardOut):
    reason: str | None = None
    bars: list[OverviewShareOut] = Field(default_factory=list)
    stock_value: str | None = None
    heavy: OverviewShareOut | None = Field(default=None, description="A named sector above 25%.")
    unpriced: int = Field(default=0, description="Stocks with no price, left out of the shares.")
    unvouched: list[OverviewUnvouchedOut] = Field(default_factory=list, description=UNVOUCHED)


class OverviewHoldingOut(BaseModel):
    key: str = Field(description="The ISIN, or the AMFI code.")
    label: str
    name: str
    value: str
    percent: str = Field(description="Of everything priced.")
    gain: str | None = Field(
        description="Null for a Groww holding with no lots, or one the app cannot vouch for."
    )
    gain_percent: str | None
    no_lots: bool = Field(description="Groww lists it with no lots yet.")


class OverviewLargestOut(OverviewCardOut):
    reason: str | None = None
    holdings: list[OverviewHoldingOut] = Field(default_factory=list)
    unpriced: int = Field(default=0, description="Holdings with no price, left out of the shares.")
    unvouched: list[OverviewUnvouchedOut] = Field(default_factory=list, description=UNVOUCHED)


class OverviewFundRuleOut(OverviewCardOut):
    reason: str | None = None
    month: date | None = None
    next_due: date | None = None
    held: int | None = Field(default=None, description="Null when his holdings could not be read.")
    size: int | None = None


class OverviewRecordPointOut(BaseModel):
    day: date
    rule: str
    nifty: str


class OverviewTrendCalmWaitingOut(BaseModel):
    signal_date: date
    trade_date: date
    prices_of: date = Field(description="The session whose closes it waits for.")


class OverviewTrendCalmRuleOut(OverviewCardOut):
    reason: str | None = None
    latest_trade: date | None = None
    next_trade: date | None = None
    size: int | None = None
    held: int | None = None
    rule_a_year: str | None = None
    nifty_a_year: str | None = None
    rule_worst_fall: str | None = None
    nifty_worst_fall: str | None = None
    chart: list[OverviewRecordPointOut] = Field(default_factory=list)
    review_open: bool = Field(
        default=False, description="The latest review waits for its trade session's closes."
    )
    started: date | None = Field(
        default=None, description="The trade session of the first review stored here."
    )
    waiting: OverviewTrendCalmWaitingOut | None = Field(
        default=None, description="A due review waiting for its signal session's closes."
    )


class OverviewFreshOut(BaseModel):
    day: date | None
    age_days: int | None
    fresh: bool
    behind: int = Field(description="Holdings with an old or no price, or not matching lots.")


class OverviewFreshnessOut(OverviewCardOut):
    reason: str | None = None
    groww: OverviewFreshOut | None = None
    prices: OverviewFreshOut | None = None
    fund_list: OverviewFreshOut | None = None
    trades: OverviewFreshOut | None = None


class OverviewOut(BaseModel):
    as_of: date
    next_steps: OverviewNextStepsOut
    index: OverviewIndexOut
    allowance: OverviewAllowanceOut
    where: OverviewWhereOut
    sectors: OverviewSectorsOut
    largest: OverviewLargestOut
    fund_picks: OverviewFundRuleOut
    trend_calm: OverviewTrendCalmRuleOut
    freshness: OverviewFreshnessOut


def _guarded[T](
    db: Session, make: Callable[[], T], failed: Callable[[str], T], *, queries: bool = True
) -> T:
    # One card's error must not take down the page, so it is logged and the card says so. For
    # a card that queries, a savepoint keeps a failed query from aborting the session the other
    # cards read on; a card worked out from what was already read needs none.
    try:
        if not queries:
            return make()
        with db.begin_nested():
            return make()
    except Exception:
        logger.exception("An Overview card could not be worked out")
        return failed(FAILED)


def _share(share: Share) -> OverviewShareOut:
    return OverviewShareOut(
        label=share.label, value=_money(share.value), percent=str(share.percent)
    )


def _next_steps(planned: PlannedToday | None) -> OverviewNextStepsOut:
    found = read.next_steps(planned)
    return OverviewNextStepsOut(
        month=found.month,
        has_plan=found.has_plan,
        waiting=found.waiting,
        steps=[
            OverviewNextStepOut(
                isin=s.isin,
                name=s.name,
                symbol=s.symbol,
                action=s.action,
                shares=None if s.shares is None else _text(s.shares),
                amount=_maybe_money(s.amount),
                part_done=s.part_done,
                check=s.check,
            )
            for s in found.steps
        ],
        left=found.left,
        total=found.total,
    )


def _index(db: Session, book: Portfolio) -> OverviewIndexOut:
    gone = read.left_out(book)
    left_out = OverviewLeftOutOut(
        count=gone.count, value=_money(gone.value), unpriced=gone.unpriced
    )
    found = read.index_card(db, book)
    if isinstance(found, read.Refused):
        return OverviewIndexOut(reason=found.reason, fix=found.fix, left_out=left_out)
    twin = found.twin
    return OverviewIndexOut(
        value=_money(found.value),
        value_as_of=found.value_as_of,
        value_from=found.value_from,
        put_in=_money(twin.put_in),
        taken_out=_money(twin.taken_out),
        gain=_money(found.gain),
        twin_value=_money(twin.value),
        twin_paid_out=_money(twin.paid_out),
        twin_short=_money(twin.short),
        twin_short_since=twin.short_since,
        twin_gain=_money(twin.gain),
        ahead=_money(found.ahead),
        twin_as_of=twin.as_of,
        stale_prices=[OverviewStalePriceOut(label=label, day=day) for label, day in found.stale],
        points=[
            OverviewTwinPointOut(
                day=p.day, priced_on=p.priced_on, put_in=_money(p.put_in), twin=_money(p.value)
            )
            for p in twin.points
        ],
        left_out=left_out,
    )


SOON_FAILED = "The lots could not be read, so lots turning long-term are not shown."


def _allowance(db: Session, book: Portfolio, inputs: read.Shared) -> OverviewAllowanceOut:
    found = read.allowance_card(db, book, inputs)
    figures = found.figures
    soon = _guarded(db, lambda: read.turning_soon(book, inputs), lambda _: None, queries=False)
    return OverviewAllowanceOut(
        reason=found.reason,
        financial_year=found.financial_year,
        allowance=None if figures is None else _money(figures.allowance),
        used=None if figures is None else _money(figures.used),
        left=None if figures is None else _money(figures.left),
        above=None if figures is None else _money(figures.above),
        profile_note=found.profile_note,
        missing_sales=found.missing_sales,
        soon=None
        if soon is None
        else [
            OverviewSoonOut(
                name=lot.name,
                long_term_on=lot.long_term_on,
                quantity=_text(lot.quantity),
                units=lot.units,
                gain=_money(lot.gain),
            )
            for lot in soon.lots
        ],
        soon_reason=SOON_FAILED if soon is None else None,
        soon_unknown=0 if soon is None else soon.unknown,
        unvouched=_unvouched(read.unvouched_rows(book)),
    )


def _where(
    held: list[read.Position],
    known: read.Lists,
    planned: PlannedToday | None,
    plan_failed: bool,
) -> OverviewWhereOut:
    found = read.where(held, known, planned, plan_failed)
    return OverviewWhereOut(
        slices=[
            OverviewSliceOut(kind=MoneyKind(s.label), value=_money(s.value), percent=str(s.percent))
            for s in found.shares
        ],
        total=_money(found.total),
        unpriced=list(found.unpriced),
        cash=_maybe_money(found.cash),
        cash_on=found.cash_on,
        cash_unknown=found.cash_unknown,
        fund_list_known=known.fund_list is not None,
        trend_calm_known=known.trend_calm is not None,
        fund_list_unreadable=known.fund_failed,
        trend_calm_unreadable=known.trend_calm_failed,
        unvouched=_unvouched(read.unvouched_of(held)),
    )


def _sectors(db: Session, held: list[read.Position]) -> OverviewSectorsOut:
    found = read.sectors(db, held)
    return OverviewSectorsOut(
        bars=[_share(bar) for bar in found.bars],
        stock_value=_money(found.stock_value),
        heavy=None if found.heavy is None else _share(found.heavy),
        unpriced=found.unpriced,
        unvouched=_unvouched(read.unvouched_of([p for p in held if p.stock])),
    )


def _largest(held: list[read.Position]) -> OverviewLargestOut:
    return OverviewLargestOut(
        holdings=[
            OverviewHoldingOut(
                key=row.key,
                label=row.label,
                name=row.name,
                value=_money(row.value),
                percent=str(row.percent),
                gain=_maybe_money(row.gain),
                gain_percent=None if row.gain_percent is None else str(row.gain_percent),
                no_lots=row.no_lots,
            )
            for row in read.largest(held)
        ],
        unpriced=read.unpriced_count(held),
        unvouched=_unvouched(read.unvouched_of(held)),
    )


def _fund_rule(known: read.Lists, held: list[read.Position] | None) -> OverviewFundRuleOut:
    found = read.fund_rule(known, held)
    if found.month is None:
        return OverviewFundRuleOut(reason="No fund list is stored yet.", size=found.size)
    return OverviewFundRuleOut(
        month=found.month, next_due=found.next_due, held=found.held, size=found.size
    )


def _trend_calm(
    db: Session, review: TrendCalmReview | None, held: list[read.Position] | None
) -> OverviewTrendCalmRuleOut:
    found = read.trend_calm_rule(db, review, held)
    if isinstance(found, str):
        return OverviewTrendCalmRuleOut(reason=found)
    return OverviewTrendCalmRuleOut(
        latest_trade=found.latest_trade,
        next_trade=found.next_trade,
        size=found.size,
        held=found.held,
        rule_a_year=found.rule_a_year,
        nifty_a_year=found.nifty_a_year,
        rule_worst_fall=found.rule_worst_fall,
        nifty_worst_fall=found.nifty_worst_fall,
        chart=[OverviewRecordPointOut(day=p.day, rule=p.rule, nifty=p.nifty) for p in found.chart],
        review_open=found.review_open,
        started=found.started,
        waiting=None
        if found.waiting is None
        else OverviewTrendCalmWaitingOut(
            signal_date=found.waiting[0],
            trade_date=found.waiting[1],
            prices_of=found.waiting[2],
        ),
    )


def _fresh(found: read.Fresh, today: date) -> OverviewFreshOut:
    return OverviewFreshOut(
        day=found.day,
        age_days=None if found.day is None else (today - found.day).days,
        fresh=found.fresh,
        behind=found.behind,
    )


def _freshness(db: Session, book: Portfolio, fund_month: date | None) -> OverviewFreshnessOut:
    found = read.freshness(db, book, fund_month)
    today = book.as_of
    return OverviewFreshnessOut(
        groww=_fresh(found.groww, today),
        prices=_fresh(found.prices, today),
        fund_list=_fresh(found.fund_list, today),
        trades=_fresh(found.trades, today),
    )


@router.get("")
def overview(db: Db, now: Now) -> OverviewOut:
    """Every Overview card: the next steps of the plan, the holdings against a Nifty 50 index
    fund, the year's tax-free allowance, where the money is, the sectors, the largest holdings,
    the two rules and how fresh the data is.
    """
    # Neither reader works out what the page does not show: no XIRR, and none of Today's news,
    # price ranges or sectors.
    book: Portfolio | None = _guarded(db, lambda: portfolio(db, now, rates=False), lambda _: None)
    planned: PlannedToday | str | None = _guarded(
        db, lambda: plan_store.today(db, now, details=False), lambda reason: reason
    )
    # Each list is read on its own, so a fault in one never hides the other or the ring.
    fund: read.FundList | str | None = _guarded(db, lambda: read.fund_list(db), lambda r: r)
    trend: read.TrendCalmList | str | None = _guarded(
        db, lambda: read.trend_calm_list(db), lambda r: r
    )
    known = read.lists_of(
        None if isinstance(fund, str) else fund,
        isinstance(fund, str),
        None if isinstance(trend, str) else trend,
        isinstance(trend, str),
    )
    # What he holds, or None when the holdings could not be read: then every card that needs
    # them says so, and none counts him as holding nothing.
    held: list[read.Position] | None = (
        None
        if book is None
        else _guarded(db, lambda: read.positions(book), lambda _: None, queries=False)
    )
    inputs: read.Shared | None = (
        None if book is None else _guarded(db, lambda: read.shared(db, book), lambda _: None)
    )

    def with_book[T](
        make: Callable[[Portfolio, list[read.Position]], T],
        failed: Callable[[str], T],
        *,
        queries: bool = True,
    ) -> T:
        if book is None or held is None:
            return failed(FAILED)
        return _guarded(db, lambda: make(book, held), failed, queries=queries)

    def allowance(b: Portfolio) -> OverviewAllowanceOut:
        if inputs is None:
            return OverviewAllowanceOut(reason=FAILED)
        return _allowance(db, b, inputs)

    def review() -> TrendCalmReview | None:
        if known.trend_calm_failed:
            return trendcalm_store.latest_review(db, trendcalm_rule.TREND20)
        return known.review

    def fund_month() -> date | None:
        if not known.fund_failed:
            return known.fund_month
        month = picks_read.current_month(db)
        return None if month is None else month.month

    plan = None if isinstance(planned, str) else planned
    return OverviewOut(
        as_of=now.astimezone(IST).date() if book is None else book.as_of,
        next_steps=OverviewNextStepsOut(reason=planned)
        if isinstance(planned, str)
        else _guarded(
            db,
            lambda: _next_steps(plan),
            lambda r: OverviewNextStepsOut(reason=r),
            queries=False,
        ),
        index=with_book(lambda b, _: _index(db, b), lambda r: OverviewIndexOut(reason=r)),
        allowance=with_book(lambda b, _: allowance(b), lambda r: OverviewAllowanceOut(reason=r)),
        where=with_book(
            lambda _, h: _where(h, known, plan, isinstance(planned, str)),
            lambda r: OverviewWhereOut(reason=r),
            queries=False,
        ),
        sectors=with_book(lambda _, h: _sectors(db, h), lambda r: OverviewSectorsOut(reason=r)),
        largest=with_book(
            lambda _, h: _largest(h), lambda r: OverviewLargestOut(reason=r), queries=False
        ),
        fund_picks=OverviewFundRuleOut(reason=FAILED)
        if known.fund_failed
        else _guarded(
            db,
            lambda: _fund_rule(known, held),
            lambda r: OverviewFundRuleOut(reason=r),
            queries=False,
        ),
        trend_calm=_guarded(
            db,
            lambda: _trend_calm(db, review(), held),
            lambda r: OverviewTrendCalmRuleOut(reason=r),
        ),
        freshness=with_book(
            lambda b, _: _freshness(db, b, fund_month()),
            lambda r: OverviewFreshnessOut(reason=r),
        ),
    )
