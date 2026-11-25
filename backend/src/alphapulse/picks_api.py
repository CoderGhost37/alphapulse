"""What the Today and Fund picks screens read: the list India's fund managers hold most, and what
to do about each stock he holds or lacks, from the month's stored plan once one is built. Money,
prices and weights are strings. Nothing here places an order: Kushagra places every order
himself, and a tick that a step is placed is a note for him that goes nowhere.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from alphapulse.auth_api import BookVisible
from alphapulse.http_body import problems
from alphapulse.models.enums import NewsSource, PlanTaxRefusal, SchemeChangeStatus, SectorStage
from alphapulse.picks import conviction, method, plan, plan_store, read
from alphapulse.picks.method import (
    Action,
    Add,
    BelowOneShare,
    Buy,
    Held,
    Hold,
    HoldWhy,
    Keep,
    Month,
    NoBudget,
    NoPrice,
    Pick,
    Ranked,
    Sell,
    Shares,
    Sizing,
    Trim,
)
from alphapulse.picks.plan import PlanWaiting
from alphapulse.picks.plan_store import (
    CASH_PATTERN,
    Built,
    PlanLineNotFoundError,
    PlanLineNotSizedError,
    PlannedToday,
    PlanNotCurrentError,
    PlanView,
    RebuildRefusal,
    Step,
)
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/picks", tags=["picks"])
# What the list means for his own holdings, which api.py puts behind the portfolio lock.
today_router = APIRouter(prefix="/api/picks", tags=["picks"])

MONEY = Decimal("0.0001")
MonthText = Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")]
IsinPath = Annotated[str, Path(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")]


def _money(value: Decimal) -> str:
    return str(value.quantize(MONEY))


def _maybe_money(value: Decimal | None) -> str | None:
    return None if value is None else _money(value)


def _maybe_text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


class PicksMonthOut(BaseModel):
    month: str = Field(description="The disclosed month, YYYY-MM.")
    previous_month: str | None = Field(description="The month the change counts compare with.")
    schemes_read: int = Field(description="Diversified equity schemes whose holdings were read.")
    schemes_expected: int = Field(description="Diversified equity schemes AMFI lists.")
    schemes_compared: int = Field(description="Schemes read in both months.")
    imported_at: IstDatetime


class PicksPriceOut(BaseModel):
    close: str = Field(description="The last daily close, which share counts use.")
    close_date: date
    month_low: str | None = Field(description="The lowest it traded at in the fund month.")
    month_high: str | None = Field(
        description="The highest it traded at in the fund month, shown for context and never a "
        "buy limit."
    )


class PicksStandingOut(BaseModel):
    rank: int
    previous_rank: int | None
    total_weight_pct: str = Field(description="Each fund's percent in the stock, added up.")
    schemes: int = Field(description="Funds holding it.")
    amcs: int
    share_pct: str = Field(description="Its share of all money the funds hold in stocks.")
    added: int
    increased: int
    reduced: int
    removed: int


class PicksNewsOut(BaseModel):
    heading: str
    link: str
    published_at: IstDatetime
    source: NewsSource


class PicksSectorOut(BaseModel):
    code: str
    name: str
    stage: SectorStage | None
    composite: str | None
    run_at: IstDatetime


class PicksHeldOut(BaseModel):
    quantity: str
    average_price: str | None
    value: str | None = Field(description="At the last close. None with no close.")


class PicksSharesOut(BaseModel):
    kind: Literal["shares"]
    shares: int
    amount: str


class PicksBelowOneShareOut(BaseModel):
    kind: Literal["below_one_share"]


class PicksNoPriceOut(BaseModel):
    kind: Literal["no_price"]


class PicksNoBudgetOut(BaseModel):
    kind: Literal["no_budget"]


PicksSizingOut = Annotated[
    PicksSharesOut | PicksBelowOneShareOut | PicksNoPriceOut | PicksNoBudgetOut,
    Field(discriminator="kind"),
]


class PicksStepOut(BaseModel):
    """One action as the stored plan sized it, its tax, and what Groww shows of it now."""

    can_tick: bool = Field(
        description="A step he can place and tick: a sale, an add, or a buy of at least one "
        "share. Holds, keeps and a buy below one share have nothing to place."
    )
    placed_at: IstDatetime | None = Field(
        description="When he ticked it as placed in Groww. A note for him, sent nowhere."
    )
    charges: str | None = Field(
        description="Estimated Groww charges on the step at the plan's price. None with nothing "
        "to place."
    )
    short_gain: str | None = Field(
        description="A sale's short-term gain at the plan's price, before charges. None when "
        "not worked out."
    )
    long_gain: str | None = Field(description="A sale's long-term gain, likewise.")
    tax_refused: str | None = Field(description="Why a sale's tax is not estimated.")
    tax_refused_kind: PlanTaxRefusal | None = Field(
        description="trades: the sale's trades are missing or do not match Groww, so uploading "
        "them fixes it. lot: a lot or a rule cannot be estimated. None with an estimate."
    )
    long_term_on: date | None = Field(
        description="The first day within 60 days that some of a sale's short-term shares turn "
        "long-term."
    )
    long_term_shares: str | None = Field(description="The shares that turn long-term that day.")
    wait_saves: str | None = Field(
        description="The tax for the year that selling on long_term_on instead would save, at "
        "the same price. None when it cannot be worked out soundly, such as in another "
        "financial year."
    )
    expected_quantity: str | None = Field(
        description="Groww's quantity once the step is done. None for a buy below one share."
    )
    plan_price: str | None = Field(description="The close the step was sized on.")
    plan_price_day: date | None
    cash_after: str | None = Field(
        description="For a buy or add: the sales net of charges less this and every earlier buy "
        "with charges, at the plan's prices. Negative is new money needed."
    )
    groww_quantity: str | None = Field(
        description="Groww's quantity in its latest sync after the plan was built. None before "
        "any such sync."
    )
    groww_done: bool = Field(
        description="Groww shows the step done: a sale at or below the expected quantity, a buy "
        "or add at or above it."
    )
    groww_differs: bool = Field(
        description="Groww's quantity moved, but not to done, or moved the wrong way, or a "
        "split or bonus changed it."
    )
    shares_left: str | None = Field(
        description="The shares still to sell or buy to reach expected_quantity, when Groww's "
        "quantity moved the right way but not all the way. None otherwise."
    )
    split_since: date | None = Field(
        description="The first ex-date of a split or bonus after the step's basis day (the "
        "earlier of its price day and two sessions before the plan's Groww holdings), up to "
        "today. It changes Groww's count with no trade, so while it is set Groww shows the step "
        "done only for a full sale at none."
    )
    drift_pct: str | None = Field(description="The latest close against the plan's price.")


class _ActionOut(BaseModel):
    isin: str
    name: str
    symbol: str | None
    industry: str | None = Field(
        description="The fund file's industry. None when no fund holds it."
    )
    price: PicksPriceOut | None
    news: list[PicksNewsOut] = Field(description="Up to 3 items from the last 14 days.")
    sector: PicksSectorOut | None
    step: PicksStepOut | None = Field(description="The plan's step. None with no plan.")


class PicksBuyOut(_ActionOut):
    action: Literal["buy"]
    standing: PicksStandingOut
    target_weight_pct: str
    uncapped_weight_pct: str
    target_value: str | None = Field(description="None when there is no budget to split.")
    sizing: PicksSizingOut


class PicksAddOut(_ActionOut):
    action: Literal["add"]
    standing: PicksStandingOut
    held: PicksHeldOut
    target_weight_pct: str
    uncapped_weight_pct: str
    current_weight_pct: str
    shares: int
    amount: str


class PicksTrimOut(_ActionOut):
    action: Literal["trim"]
    standing: PicksStandingOut
    held: PicksHeldOut
    target_weight_pct: str
    uncapped_weight_pct: str
    current_weight_pct: str
    shares: int
    amount: str


class PicksHoldOut(_ActionOut):
    action: Literal["hold"]
    standing: PicksStandingOut
    held: PicksHeldOut
    target_weight_pct: str
    uncapped_weight_pct: str
    current_weight_pct: str | None
    why: HoldWhy


class PicksKeepOut(_ActionOut):
    action: Literal["keep"]
    standing: PicksStandingOut
    held: PicksHeldOut
    exit_rank: int = Field(description="It is sold once it ranks below this.")


class PicksSellOut(_ActionOut):
    action: Literal["sell"]
    standing: PicksStandingOut | None = Field(description="None when no fund holds it.")
    held: PicksHeldOut
    shares: str = Field(description="Every share held, as Groww states the quantity.")
    current_weight_pct: str | None = Field(
        description="Its value as a percent of his priced stocks, kept ones included. None "
        "with no close."
    )
    exit_rank: int = Field(description="It would be kept at this rank or above.")


PicksActionOut = Annotated[
    PicksBuyOut | PicksAddOut | PicksTrimOut | PicksHoldOut | PicksKeepOut | PicksSellOut,
    Field(discriminator="action"),
]


class PicksPortfolioOut(BaseModel):
    holdings_as_of: date | None = Field(description="Groww's latest sync. None before the first.")
    groww_synced_at: IstDatetime | None = Field(
        description="When Groww's latest sync ran. None before the first."
    )
    stock_value: str = Field(description="His priced stocks at the last close.")
    budget: str = Field(
        description="What the list's weights are shares of: his priced stocks less kept stocks, "
        "plus the cash he stated for the plan."
    )
    kept_value: str
    unpriced: list[str] = Field(description="Stocks with no close, left out of stock_value.")
    left_alone: list[str] = Field(description="Gold and silver ETFs, which the rule leaves alone.")


class PicksCountsOut(BaseModel):
    sell: int
    trim: int
    buy: int
    add: int
    hold: int
    keep: int


class PicksPlanOut(BaseModel):
    id: int
    month: str = Field(description="The fund month whose list it follows, YYYY-MM.")
    built_at: IstDatetime
    holdings_as_of: date = Field(description="The Groww sync it was built from.")
    list_changed_on: date | None = Field(
        description="The day a corrected file for the month was stored after the plan was "
        "built. The plan keeps its steps."
    )
    rule_changed: bool = Field(
        description="The rule's constants changed after the plan was built. The plan keeps its "
        "steps."
    )
    next_list_due: date = Field(description="About when the next month's list is due.")
    groww_synced_at: IstDatetime | None = Field(description="Groww's latest sync.")
    trades_through: date | None = Field(
        description="The newest trade on file when the plan was built, which its tax rests on."
    )
    sales: str = Field(description="Sells and trims at the plan's prices.")
    sale_charges: str = Field(description="Estimated charges on the sales.")
    buys: str = Field(description="Buys and adds at the plan's prices.")
    buy_charges: str = Field(description="Estimated charges on the buys.")
    cash: str = Field(
        description="The money he said was waiting in Groww when the plan was built, counted "
        "in its budget with his stocks. 0 when cash_stated is false."
    )
    cash_stated: bool = Field(
        description="He stated the cash in a rebuild, zero included. False on a plan the job "
        "built, which counts his stocks only."
    )
    cash_needed: str = Field(
        description="Buys and their charges less the sales net of theirs, less the cash. "
        "Negative is cash left over. Tax is never in it: Groww pays the whole sale money."
    )
    tax: str | None = Field(
        description="The estimated tax the sales that could be estimated add to the year, "
        "together. It covers only those sales when tax_unestimated is above 0: a sale left out "
        "may be a loss. None when the year's tax is not known or no sale could be estimated."
    )
    tax_unestimated: int = Field(description="Sales with no tax estimate.")
    tax_refused: str | None = Field(description="Why tax is None.")
    exemption_used: str | None = Field(
        description="How much of the yearly long-term exemption the sales use."
    )
    tax_note: str | None = Field(
        description="Why the tax profile's figures were left out, when it is for another year."
    )
    earlier_sales_done: bool = Field(
        description="The plan this one replaced in the same month had a sale ticked, or one "
        "that the Groww holdings this plan was built from show done. This plan's tax leaves "
        "those sales out unless their trades were uploaded."
    )
    late_split: list[str] = Field(
        description="Stocks with a split or bonus ex after a step's basis day and on or before "
        "the day the plan was built, recorded only after it was built: the plan was sized on "
        "prices and share counts from either side of it. Empty when none."
    )
    steps_done: int = Field(description="Steps ticked as placed or that Groww shows done.")
    steps_total: int = Field(description="Steps he can place.")


class PicksMatchOut(BaseModel):
    pct: str | None = Field(
        description="The sum over the picks of the smaller of his share and the target share, "
        "as percents of the budget, so kept stocks are outside it and the plan's stated cash "
        "is in it. From the plan's weights when there is a plan. None before Groww's first "
        "sync, or when a held pick has no close."
    )


class PicksTrackingOut(BaseModel):
    started_on: date | None = Field(description="The day of his first plan.")


class PicksTodayOut(BaseModel):
    status: Literal["ready", "no_fund_data"]
    as_of: IstDatetime
    month: PicksMonthOut | None
    portfolio: PicksPortfolioOut | None
    counts: PicksCountsOut
    actions: list[PicksActionOut] = Field(
        description="Sell, trim, buy, add, hold, keep; largest amount first within each. From "
        "the plan's stored lines when there is a plan, else the live advice."
    )
    plan: PicksPlanOut | None = Field(description="The current plan. None before it is built.")
    plan_waiting: PlanWaiting | None = Field(
        description="Why there is no plan for the current list yet. None with a plan."
    )
    waiting_for: list[str] = Field(
        description="The stocks a split_pending wait is about. Empty otherwise."
    )
    match: PicksMatchOut
    tracking: PicksTrackingOut
    method: list[str] = Field(description="How the list and the actions are worked out.")


class PicksPlacedIn(BaseModel):
    placed: StrictBool = Field(
        description="True ticks the step as placed in Groww; false clears it."
    )


class PicksRebuildIn(BaseModel):
    cash: str = Field(
        pattern=CASH_PATTERN,
        description="The money waiting in Groww that he copied from Available to invest, in "
        "rupees with at most twelve whole digits and two decimal places. 0 when none of it is for "
        "stocks.",
        examples=["54000"],
    )
    plan_id: StrictInt | None = Field(
        description="The plan Today showed him when he confirmed, or null when it showed none."
    )


class PicksRebuildRefusedOut(BaseModel):
    detail: str
    reason: PlanWaiting | RebuildRefusal = Field(
        description="A data wait, as plan_waiting gives it; tick_after_sync; plan_changed, "
        "when the plan he confirmed is no longer current; or no_fund_list."
    )
    waiting_for: list[str] = Field(
        description="The stocks a split_pending wait is about. Empty otherwise."
    )
    name: str | None = Field(description="For tick_after_sync, the stock of the newest tick.")
    placed_at: IstDatetime | None = Field(description="For tick_after_sync, the tick's time.")
    synced_at: IstDatetime | None = Field(
        description="For tick_after_sync, Groww's latest sync, older than the tick."
    )


class PicksPickOut(BaseModel):
    rank: int
    previous_rank: int | None
    isin: str
    name: str
    symbol: str | None
    target_weight_pct: str
    uncapped_weight_pct: str
    held: bool | None = Field(
        description="In Groww's latest holdings. Null while the portfolio is locked."
    )
    standing: PicksStandingOut
    price: PicksPriceOut | None


class PicksMoverOut(BaseModel):
    isin: str
    name: str
    symbol: str | None
    rank: int
    previous_rank: int | None
    net_buyers: int = Field(description="Funds that added or increased, less those that cut.")
    added: int
    increased: int
    reduced: int
    removed: int


class FundPicksOut(BaseModel):
    month: PicksMonthOut
    newer_month: PicksMonthOut | None = Field(
        description="A later stored month that covers too few schemes to use."
    )
    months: list[str] = Field(description="Every stored month, newest first.")
    picks: list[PicksPickOut]
    entered: list[PicksMoverOut]
    left: list[PicksMoverOut]
    most_bought: list[PicksMoverOut]
    most_sold: list[PicksMoverOut]
    method: list[str]


def _month_out(month: Month) -> PicksMonthOut:
    return PicksMonthOut(
        month=f"{month.month:%Y-%m}",
        previous_month=None if month.previous_month is None else f"{month.previous_month:%Y-%m}",
        schemes_read=month.schemes_read,
        schemes_expected=month.schemes_expected,
        schemes_compared=month.schemes_compared,
        imported_at=month.imported_at,
    )


def _standing(ranked: Ranked) -> PicksStandingOut:
    stock = ranked.stock
    return PicksStandingOut(
        rank=ranked.rank,
        previous_rank=ranked.previous_rank,
        total_weight_pct=str(stock.total_weight_pct),
        schemes=stock.schemes,
        amcs=stock.amcs,
        share_pct=str(stock.share_pct),
        added=stock.changes.added,
        increased=stock.changes.increased,
        reduced=stock.changes.reduced,
        removed=stock.changes.removed,
    )


def _price(context: read.Context, instrument_id: int | None) -> PicksPriceOut | None:
    close = None if instrument_id is None else context.closes.get(instrument_id)
    if close is None or instrument_id is None:
        return None
    found = context.month_ranges.get(instrument_id)
    return PicksPriceOut(
        close=str(close.price),
        close_date=close.day,
        month_low=None if found is None else str(found.low),
        month_high=None if found is None else str(found.high),
    )


def _held(held: Held) -> PicksHeldOut:
    value = held.value
    return PicksHeldOut(
        quantity=str(held.quantity),
        average_price=None if held.average_price is None else str(held.average_price),
        value=None if value is None else _money(value),
    )


def _sizing(
    sizing: Sizing,
) -> PicksSharesOut | PicksBelowOneShareOut | PicksNoPriceOut | PicksNoBudgetOut:
    match sizing:
        case Shares(count=count):
            return PicksSharesOut(kind="shares", shares=count, amount=_money(sizing.amount))
        case BelowOneShare():
            return PicksBelowOneShareOut(kind="below_one_share")
        case NoPrice():
            return PicksNoPriceOut(kind="no_price")
        case NoBudget():
            return PicksNoBudgetOut(kind="no_budget")


@dataclass(frozen=True)
class _Seen:
    """What an action is shown with beside the rule."""

    context: read.Context
    industries: Mapping[str, str]
    steps: Mapping[str, Step]


def _step(seen: _Seen, isin: str, instrument_id: int | None) -> PicksStepOut | None:
    found = seen.steps.get(isin)
    if found is None:
        return None
    line = found.line
    close = None if instrument_id is None else seen.context.closes.get(instrument_id)
    return PicksStepOut(
        can_tick=line.sized,
        placed_at=line.placed_at,
        charges=_maybe_money(line.charges),
        short_gain=_maybe_money(line.short_gain),
        long_gain=_maybe_money(line.long_gain),
        tax_refused=line.tax_refused,
        tax_refused_kind=line.tax_refused_kind,
        long_term_on=line.long_term_on,
        long_term_shares=_maybe_text(line.long_term_shares),
        wait_saves=_maybe_money(line.wait_saves),
        expected_quantity=_maybe_text(line.expected_quantity),
        plan_price=_maybe_text(line.price),
        plan_price_day=line.price_day,
        cash_after=_maybe_money(found.cash_after),
        groww_quantity=_maybe_text(found.groww.quantity),
        groww_done=found.groww.done,
        groww_differs=found.groww.differs,
        shares_left=_maybe_text(found.groww.left),
        split_since=found.split_since,
        drift_pct=_maybe_text(plan.drift_pct(line.price, None if close is None else close.price)),
    )


def _about(
    seen: _Seen, isin: str, name: str, symbol: str | None, instrument_id: int | None
) -> dict[str, object]:
    context = seen.context
    sector = None if instrument_id is None else context.sectors.get(instrument_id)
    news = () if instrument_id is None else context.news.get(instrument_id, ())
    return {
        "isin": isin,
        "name": name,
        "symbol": symbol,
        "industry": seen.industries.get(isin),
        "step": _step(seen, isin, instrument_id),
        "price": _price(context, instrument_id),
        "news": [
            PicksNewsOut(
                heading=n.heading, link=n.link, published_at=n.published_at, source=n.source
            )
            for n in news
        ],
        "sector": None
        if sector is None
        else PicksSectorOut(
            code=sector.code,
            name=sector.name,
            stage=sector.stage,
            composite=None if sector.composite is None else str(sector.composite),
            run_at=sector.run_at,
        ),
    }


def _of_pick(seen: _Seen, pick: Pick) -> dict[str, object]:
    stock = pick.ranked.stock
    return {
        **_about(seen, stock.isin, stock.name, stock.symbol, stock.instrument_id),
        "standing": _standing(pick.ranked),
        "target_weight_pct": str(pick.target_weight_pct),
        "uncapped_weight_pct": str(pick.uncapped_weight_pct),
    }


def _of_held(seen: _Seen, held: Held) -> dict[str, object]:
    return {
        **_about(seen, held.isin, held.name, held.symbol, held.instrument_id),
        "held": _held(held),
    }


def _action(seen: _Seen, action: Action) -> PicksActionOut:
    match action:
        case Buy(pick=pick, target_value=target, sizing=sizing):
            return PicksBuyOut.model_validate(
                {
                    **_of_pick(seen, pick),
                    "action": "buy",
                    "target_value": None if target is None else _money(target),
                    "sizing": _sizing(sizing),
                }
            )
        case Add() | Trim():
            out = PicksAddOut if isinstance(action, Add) else PicksTrimOut
            return out.model_validate(
                {
                    **_of_pick(seen, action.pick),
                    "held": _held(action.held),
                    "action": "add" if isinstance(action, Add) else "trim",
                    "current_weight_pct": str(action.current_weight_pct),
                    "shares": action.shares.count,
                    "amount": _money(action.shares.amount),
                }
            )
        case Hold(pick=pick, held=held, why=why, current_weight_pct=current):
            return PicksHoldOut.model_validate(
                {
                    **_of_pick(seen, pick),
                    "held": _held(held),
                    "action": "hold",
                    "current_weight_pct": None if current is None else str(current),
                    "why": why,
                }
            )
        case Keep(standing=standing, held=held):
            return PicksKeepOut.model_validate(
                {
                    **_of_held(seen, held),
                    "action": "keep",
                    "standing": _standing(standing),
                    "exit_rank": method.EXIT_RANK,
                }
            )
        case Sell(standing=standing, held=held, current_weight_pct=current):
            return PicksSellOut.model_validate(
                {
                    **_of_held(seen, held),
                    "action": "sell",
                    "standing": None if standing is None else _standing(standing),
                    "shares": str(held.quantity),
                    "current_weight_pct": None if current is None else str(current),
                    "exit_rank": method.EXIT_RANK,
                }
            )


def _mover(ranked: Ranked) -> PicksMoverOut:
    stock = ranked.stock
    return PicksMoverOut(
        isin=stock.isin,
        name=stock.name,
        symbol=stock.symbol,
        rank=ranked.rank,
        previous_rank=ranked.previous_rank,
        net_buyers=stock.changes.net_buyers,
        added=stock.changes.added,
        increased=stock.changes.increased,
        reduced=stock.changes.reduced,
        removed=stock.changes.removed,
    )


def _counts(actions: list[PicksActionOut]) -> PicksCountsOut:
    names: list[str] = [a.action for a in actions]
    return PicksCountsOut(**{kind: names.count(kind) for kind in PicksCountsOut.model_fields})


def _plan_out(view: PlanView) -> PicksPlanOut:
    row, spent = view.row, view.costs
    return PicksPlanOut(
        id=row.id,
        month=f"{row.month:%Y-%m}",
        built_at=row.built_at,
        holdings_as_of=row.holdings_as_of,
        list_changed_on=view.list_changed_on,
        rule_changed=view.rule_changed,
        next_list_due=plan.next_list_due(row.month),
        groww_synced_at=view.groww_synced_at,
        trades_through=row.trades_through,
        sales=_money(spent.sales),
        sale_charges=_money(spent.sale_charges),
        buys=_money(spent.buys),
        buy_charges=_money(spent.buy_charges),
        cash_needed=_money(spent.cash_needed),
        tax=_maybe_money(row.tax_total),
        tax_unestimated=row.tax_unestimated,
        tax_refused=row.tax_refused,
        exemption_used=_maybe_money(row.exemption_used),
        tax_note=row.tax_note,
        cash=_money(row.cash),
        cash_stated=row.cash_stated,
        earlier_sales_done=view.earlier_sales_done,
        late_split=list(view.late_split),
        steps_done=view.done,
        steps_total=view.total,
    )


def _today_out(found: PlannedToday | None, now: datetime) -> PicksTodayOut:
    if found is None:
        return PicksTodayOut(
            status="no_fund_data",
            as_of=now,
            month=None,
            portfolio=None,
            counts=_counts([]),
            actions=[],
            plan=None,
            plan_waiting=None,
            waiting_for=[],
            match=PicksMatchOut(pct=None),
            tracking=PicksTrackingOut(started_on=None),
            method=list(method.METHOD),
        )
    seen = _Seen(found.context, found.industries, found.steps)
    actions = [_action(seen, action) for action in found.advice.actions]
    budget = found.advice.budget
    return PicksTodayOut(
        status="ready",
        as_of=now,
        month=_month_out(found.month),
        portfolio=PicksPortfolioOut(
            holdings_as_of=found.holdings_as_of,
            groww_synced_at=found.groww_synced_at,
            stock_value=_money(budget.stock_value),
            budget=_money(budget.budget),
            kept_value=_money(budget.kept_value),
            unpriced=[h.name for h in budget.unpriced],
            left_alone=list(found.left_alone),
        ),
        counts=_counts(actions),
        actions=actions,
        plan=None if found.plan is None else _plan_out(found.plan),
        plan_waiting=found.waiting,
        waiting_for=list(found.waiting_for),
        match=PicksMatchOut(
            pct=None
            if found.holdings_as_of is None
            else _maybe_text(plan.match_pct(found.advice.actions))
        ),
        tracking=PicksTrackingOut(started_on=found.started_on),
        method=list(method.METHOD),
    )


@today_router.get("/today")
def picks_today(db: Db, now: Now) -> PicksTodayOut:
    """What to do to match the current fund picks: one action for each pick and for each stock
    in Groww's holdings, with the reasons. From the month's stored plan once it is built, with
    its costs, tax and what Groww shows of each step.
    """
    return _today_out(plan_store.today(db, now), now)


@today_router.put("/plan/{plan_id}/lines/{isin}/placed", responses=problems(404, 409, 422))
def set_step_placed(
    plan_id: int, isin: IsinPath, body: PicksPlacedIn, db: Db, now: Now
) -> PicksTodayOut:
    """Tick a step of the current plan as placed in Groww, or clear the tick. A note for him:
    nothing is sent anywhere. Answers with the same body as `GET /api/picks/today`.
    """
    try:
        plan_store.set_placed(db, plan_id, isin, body.placed, now)
    except PlanNotCurrentError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except PlanLineNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except PlanLineNotSizedError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _today_out(plan_store.today(db, now), now)


REFUSED = {
    RebuildRefusal.NO_FUND_LIST: "No month of fund holdings that covers enough schemes is stored.",
    RebuildRefusal.TICK_AFTER_SYNC: "A step was ticked after Groww's latest sync, so Groww's "
    "shares are older than that trade. Rebuild after Groww's next sync.",
    RebuildRefusal.PLAN_CHANGED: "The plan changed since it was shown. Read Today again.",
}


def _refused(built: Built) -> PicksRebuildRefusedOut:
    late = built.late_tick
    reason: PlanWaiting | RebuildRefusal | None = built.refused or built.waiting
    if reason is None:
        raise ValueError("a refused rebuild has a reason")
    return PicksRebuildRefusedOut(
        detail=REFUSED[reason]
        if isinstance(reason, RebuildRefusal)
        else f"No plan can be built yet: {reason.value}.",
        reason=reason,
        waiting_for=list(built.waiting_for),
        name=None if late is None else late.name,
        placed_at=None if late is None else late.placed_at,
        synced_at=None if late is None else late.synced_at,
    )


@today_router.post(
    "/plan/rebuild",
    response_model=PicksTodayOut,
    responses={409: {"model": PicksRebuildRefusedOut}},
)
def rebuild_plan(body: PicksRebuildIn, db: Db, now: Now) -> PicksTodayOut | JSONResponse:
    """Replace the current plan, or build the first one, from today's Groww holdings and the
    money he states is waiting in Groww, under the same data conditions as the `picks_plan`
    job. The old plan stays stored with its ticks, and the new one starts with none. Answers
    with the same body as `GET /api/picks/today`, or 409 with why nothing was built.
    """
    built = plan_store.rebuild(db, now, Decimal(body.cash), body.plan_id)
    if built.plan_id is None:
        db.rollback()
        refused = _refused(built)
        return JSONResponse(refused.model_dump(mode="json"), status.HTTP_409_CONFLICT)
    db.commit()
    return _today_out(plan_store.today(db, now), now)


@router.get("", responses=problems(404))
def fund_picks(
    db: Db, now: Now, book_visible: BookVisible, month: MonthText | None = None
) -> FundPicksOut:
    """The month's 25 picks with their weights, the stocks that came on and went off the list,
    and the stocks most funds bought and sold. The current month unless `month` names another
    stored one. Which of them he holds is left out while the portfolio is locked.
    """
    asked = None if month is None else date.fromisoformat(f"{month}-01")
    found = read.fund_picks(db, now, asked)
    if found is None:
        detail = (
            "No month of fund holdings is stored that covers enough schemes."
            if asked is None
            else f"No fund holdings are stored for {month}."
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail)
    consensus = found.consensus
    return FundPicksOut(
        month=_month_out(consensus.month),
        newer_month=None if found.newer_month is None else _month_out(found.newer_month),
        months=[f"{m:%Y-%m}" for m in found.months],
        picks=[
            PicksPickOut(
                rank=pick.ranked.rank,
                previous_rank=pick.ranked.previous_rank,
                isin=pick.ranked.stock.isin,
                name=pick.ranked.stock.name,
                symbol=pick.ranked.stock.symbol,
                target_weight_pct=str(pick.target_weight_pct),
                uncapped_weight_pct=str(pick.uncapped_weight_pct),
                held=pick.ranked.stock.isin in found.held if book_visible else None,
                standing=_standing(pick.ranked),
                price=_price(found.context, pick.ranked.stock.instrument_id),
            )
            for pick in consensus.picks
        ],
        entered=[_mover(r) for r in consensus.entered()],
        left=[_mover(r) for r in consensus.left()],
        most_bought=[_mover(r) for r in consensus.most_bought()],
        most_sold=[_mover(r) for r in consensus.most_sold()],
        method=list(method.METHOD),
    )


class ConvictionMonthOut(BaseModel):
    month: str = Field(description="The disclosed month, YYYY-MM.")
    previous_month: str = Field(description="The month each scheme is compared with.")
    schemes_compared: int = Field(description="Equity schemes read in both months.")
    schemes_expected: int = Field(description="Equity schemes AMFI lists, every category.")
    amcs_not_compared: list[str] = Field(
        description="Fund houses with an equity scheme in AMFI's list and none compared."
    )
    imported_at: IstDatetime


class ConvictionBuyOut(BaseModel):
    scheme: str
    amc: str
    category: str
    previous_weight_pct: str = Field(description="Its percent of the scheme the month before.")
    weight_pct: str
    rise_pct: str = Field(description="Points of the scheme gained.")
    shares_change_pct: str | None = Field(
        description="The change in share count, adjusted for a split or bonus."
    )


class StreakOut(BaseModel):
    months: int = Field(
        description="Months in a row, ending at the month shown, of conviction buys."
    )
    may_be_longer: bool = Field(
        description="The month before the run is not on file for the scheme: read it as at least."
    )


class ConvictionRowOut(BaseModel):
    rank: int
    isin: str
    name: str
    industry: str
    rise_pct: str = Field(description="Points added across the buying schemes: the rank's key.")
    buying_schemes: int = Field(description="Schemes that made a conviction buy.")
    buying_amcs: int
    sectoral_buying: int = Field(description="Buying schemes that are sectoral or thematic.")
    holders: int = Field(description="Compared schemes that held it the month before.")
    cut: int = Field(description="Compared schemes that reduced or sold it.")
    first_bought: int = Field(description="Compared schemes that bought it for the first time.")
    repeat_buying: int = Field(
        description="Buying schemes that also made a conviction buy of it the month before."
    )
    longest_streak: StreakOut | None = Field(
        description="The longest streak among the repeat buyers. Null when there is none."
    )
    largest: ConvictionBuyOut
    held: bool | None = Field(
        description="In Groww's latest holdings. Null while the portfolio is locked."
    )


class FundConvictionOut(BaseModel):
    month: ConvictionMonthOut
    stocks: list[ConvictionRowOut]
    rule: list[str]


class ConvictionSchemeOut(BaseModel):
    scheme: str
    amc: str
    category: str
    diversified: bool
    status: SchemeChangeStatus
    conviction: bool = Field(description="A conviction buy by the rule.")
    previous_weight_pct: str | None = Field(description="None when it was added.")
    weight_pct: str | None = Field(description="None when it was removed.")
    weight_change_pct: str | None = Field(
        description="Points of the scheme gained, negative when lost. None unless held both months."
    )
    shares_change_pct: str | None
    streak: StreakOut | None = Field(description="Null unless it is a conviction buy.")


class ConvictionStockOut(BaseModel):
    month: ConvictionMonthOut
    isin: str
    name: str
    industry: str
    schemes: list[ConvictionSchemeOut] = Field(
        description="Conviction buys first by rise, then the rest by status."
    )


def _text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _change_month_out(month: read.ChangeMonth) -> ConvictionMonthOut:
    return ConvictionMonthOut(
        month=f"{month.month:%Y-%m}",
        previous_month=f"{month.previous_month:%Y-%m}",
        schemes_compared=month.schemes_compared,
        schemes_expected=month.schemes_expected,
        amcs_not_compared=list(month.amcs_not_compared),
        imported_at=month.imported_at,
    )


def _buy(buy: conviction.ConvictionBuy) -> ConvictionBuyOut:
    change = buy.change
    return ConvictionBuyOut(
        scheme=change.scheme,
        amc=change.amc,
        category=change.category,
        previous_weight_pct=str(change.previous_weight_pct),
        weight_pct=str(change.weight_pct),
        rise_pct=str(buy.rise_pct),
        shares_change_pct=_text(change.shares_change_pct),
    )


def _streak(streak: conviction.Streak) -> StreakOut:
    return StreakOut(months=streak.months, may_be_longer=streak.may_be_longer)


def _conviction_row(listed: conviction.Running, held: bool | None) -> ConvictionRowOut:
    row = listed.conviction
    return ConvictionRowOut(
        rank=row.rank,
        isin=row.stock.isin,
        name=row.stock.name,
        industry=row.stock.industry,
        rise_pct=str(row.rise_pct),
        buying_schemes=len(row.buys),
        buying_amcs=row.amcs,
        sectoral_buying=row.sectoral_buys,
        holders=row.tally.holders,
        cut=row.tally.cut,
        first_bought=row.tally.first_bought,
        repeat_buying=len(listed.repeat_buyers),
        longest_streak=None if listed.longest is None else _streak(listed.longest),
        largest=_buy(row.largest),
        held=held,
    )


def _no_change_month(month: str | None) -> HTTPException:
    detail = (
        "No month of fund scheme changes is stored."
        if month is None
        else f"No fund scheme changes are stored for {month}."
    )
    return HTTPException(status.HTTP_404_NOT_FOUND, detail)


@router.get("/conviction", responses=problems(404))
def fund_conviction(
    db: Db, book_visible: BookVisible, month: MonthText | None = None
) -> FundConvictionOut:
    """The stocks India's fund managers kept buying: schemes that held a stock and raised its
    share, ranked by the points they added. The newest stored month unless `month` names
    another. Which of them he holds is left out while the portfolio is locked.
    """
    asked = None if month is None else date.fromisoformat(f"{month}-01")
    found = read.fund_conviction(db, asked)
    if found is None:
        raise _no_change_month(month)
    return FundConvictionOut(
        month=_change_month_out(found.month),
        stocks=[
            _conviction_row(
                listed, listed.conviction.stock.isin in found.held if book_visible else None
            )
            for listed in found.stocks
        ],
        rule=list(conviction.RULE),
    )


@router.get("/conviction/{isin}", responses=problems(404))
def conviction_stock(
    db: Db,
    isin: Annotated[str, Path(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")],
    month: MonthText | None = None,
) -> ConvictionStockOut:
    """What every compared scheme did with one stock in the month: before, after, the points
    gained and the share change.
    """
    stored = read.change_month(db, None if month is None else date.fromisoformat(f"{month}-01"))
    if stored is None:
        raise _no_change_month(month)
    found = read.conviction_stock(db, stored, isin)
    if found is None:
        detail = f"No compared fund scheme held {isin} in {stored.month:%Y-%m} or the month before."
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail)
    return ConvictionStockOut(
        month=_change_month_out(found.month),
        isin=found.stock.isin,
        name=found.stock.name,
        industry=found.stock.industry,
        schemes=[
            ConvictionSchemeOut(
                scheme=line.change.scheme,
                amc=line.change.amc,
                category=line.change.category,
                diversified=line.change.diversified,
                status=line.change.status,
                conviction=line.buy is not None,
                previous_weight_pct=_text(line.change.previous_weight_pct),
                weight_pct=_text(line.change.weight_pct),
                weight_change_pct=_text(line.change.weight_change_pct),
                shares_change_pct=_text(line.change.shares_change_pct),
                streak=None if line.buy is None else _streak(line.buy.streak),
            )
            for line in found.schemes
        ],
    )
