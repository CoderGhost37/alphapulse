"""What the Today and Fund picks screens read: the list India's fund managers hold most, and what
to do about each stock he holds or lacks. Money, prices and weights are strings. Nothing here
places an order: Kushagra places every order himself.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, status
from pydantic import BaseModel, Field

from alphapulse.auth_api import BookVisible
from alphapulse.http_body import problems
from alphapulse.models.enums import NewsSource, SchemeChangeStatus, SectorStage
from alphapulse.picks import conviction, method, read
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
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/picks", tags=["picks"])
# What the list means for his own holdings, which api.py puts behind the portfolio lock.
today_router = APIRouter(prefix="/api/picks", tags=["picks"])

MONEY = Decimal("0.0001")
MonthText = Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")]


def _money(value: Decimal) -> str:
    return str(value.quantize(MONEY))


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


class _ActionOut(BaseModel):
    isin: str
    name: str
    symbol: str | None
    price: PicksPriceOut | None
    news: list[PicksNewsOut] = Field(description="Up to 3 items from the last 14 days.")
    sector: PicksSectorOut | None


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
    stock_value: str = Field(description="His priced stocks at the last close.")
    budget: str = Field(description="What the list's weights are shares of: less kept stocks.")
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


class PicksTodayOut(BaseModel):
    status: Literal["ready", "no_fund_data"]
    as_of: IstDatetime
    month: PicksMonthOut | None
    portfolio: PicksPortfolioOut | None
    counts: PicksCountsOut
    actions: list[PicksActionOut] = Field(
        description="Sell, trim, buy, add, hold, keep; largest amount first within each."
    )
    method: list[str] = Field(description="How the list and the actions are worked out.")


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


def _about(
    context: read.Context, isin: str, name: str, symbol: str | None, instrument_id: int | None
) -> dict[str, object]:
    sector = None if instrument_id is None else context.sectors.get(instrument_id)
    news = () if instrument_id is None else context.news.get(instrument_id, ())
    return {
        "isin": isin,
        "name": name,
        "symbol": symbol,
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


def _of_pick(context: read.Context, pick: Pick) -> dict[str, object]:
    stock = pick.ranked.stock
    return {
        **_about(context, stock.isin, stock.name, stock.symbol, stock.instrument_id),
        "standing": _standing(pick.ranked),
        "target_weight_pct": str(pick.target_weight_pct),
        "uncapped_weight_pct": str(pick.uncapped_weight_pct),
    }


def _of_held(context: read.Context, held: Held) -> dict[str, object]:
    return {
        **_about(context, held.isin, held.name, held.symbol, held.instrument_id),
        "held": _held(held),
    }


def _action(context: read.Context, action: Action) -> PicksActionOut:
    match action:
        case Buy(pick=pick, target_value=target, sizing=sizing):
            return PicksBuyOut.model_validate(
                {
                    **_of_pick(context, pick),
                    "action": "buy",
                    "target_value": None if target is None else _money(target),
                    "sizing": _sizing(sizing),
                }
            )
        case Add() | Trim():
            out = PicksAddOut if isinstance(action, Add) else PicksTrimOut
            return out.model_validate(
                {
                    **_of_pick(context, action.pick),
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
                    **_of_pick(context, pick),
                    "held": _held(held),
                    "action": "hold",
                    "current_weight_pct": None if current is None else str(current),
                    "why": why,
                }
            )
        case Keep(standing=standing, held=held):
            return PicksKeepOut.model_validate(
                {
                    **_of_held(context, held),
                    "action": "keep",
                    "standing": _standing(standing),
                    "exit_rank": method.EXIT_RANK,
                }
            )
        case Sell(standing=standing, held=held, current_weight_pct=current):
            return PicksSellOut.model_validate(
                {
                    **_of_held(context, held),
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


@today_router.get("/today")
def picks_today(db: Db, now: Now) -> PicksTodayOut:
    """What to do today to match the current fund picks: one action for each pick and for each
    stock in Groww's latest holdings, with the reasons.
    """
    found = read.today(db, now)
    if found is None:
        return PicksTodayOut(
            status="no_fund_data",
            as_of=now,
            month=None,
            portfolio=None,
            counts=_counts([]),
            actions=[],
            method=list(method.METHOD),
        )
    actions = [_action(found.context, action) for action in found.advice.actions]
    budget = found.advice.budget
    return PicksTodayOut(
        status="ready",
        as_of=now,
        month=_month_out(found.consensus.month),
        portfolio=PicksPortfolioOut(
            holdings_as_of=found.holdings_as_of,
            stock_value=_money(budget.stock_value),
            budget=_money(budget.budget),
            kept_value=_money(budget.kept_value),
            unpriced=[h.name for h in budget.unpriced],
            left_alone=list(found.left_alone),
        ),
        counts=_counts(actions),
        actions=actions,
        method=list(method.METHOD),
    )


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
