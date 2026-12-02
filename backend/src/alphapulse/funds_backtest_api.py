"""Historical fund selections, independent of the user's holdings and trading rules."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, DecimalException

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.market_calendar import Calendar
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import (
    FiledAction,
    FundChangeMonth,
    FundChangeStock,
    FundMonth,
    FundSchemeChange,
    FundStock,
    IndexBar,
    Instrument,
    ListedActionSnapshot,
    PriceBar,
)
from alphapulse.models.enums import ListedAction, SchemeChangeStatus, Timeframe
from alphapulse.picks import conviction, method, read
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/backtesting", tags=["backtesting"])


class FundSelectionResult(BaseModel):
    names: int = Field(description="All selected stocks, including those without prices.")
    priced: int = Field(description="Selected stocks with both exact-date closes and no action.")
    return_pct: Decimal | None
    reason: str | None
    imported_at: IstDatetime | None
    schemes_read: int | None
    schemes_expected: int | None


class FundBacktestMonth(BaseModel):
    month: str
    start: date | None
    end: date | None
    nifty_pct: Decimal | None
    window_reason: str | None
    picks: FundSelectionResult
    conviction: FundSelectionResult


class FundsBacktestOut(BaseModel):
    months: list[FundBacktestMonth]
    caveats: list[str]


@dataclass(frozen=True)
class Selection:
    weights: Mapping[str, Decimal]
    imported_at: datetime | None
    read: int | None
    expected: int | None
    reason: str | None = None


def _plus_months(month: date, count: int) -> date:
    year, zero_month = divmod(month.year * 12 + month.month - 1 + count, 12)
    return date(year, zero_month + 1, 1)


def _picks(session: Session, months: Mapping[date, FundMonth]) -> dict[date, Selection]:
    stocks: dict[date, list[method.Stock]] = defaultdict(list)
    for row in session.scalars(select(FundStock).where(FundStock.month.in_(months))):
        stocks[row.month].append(read.consensus_stock(row))
    found = {}
    for day, source in months.items():
        month = read.disclosure_month(source)
        reason = None
        weights = {}
        if not month.usable:
            reason = f"Fund coverage is below the {method.MIN_COVERAGE_PCT}% floor."
        else:
            try:
                selected = method.consensus(month, stocks[day]).picks
                weights = {p.ranked.stock.isin: p.target_weight_pct / 100 for p in selected}
            except (ValueError, DecimalException):
                reason = "The stored list cannot satisfy the Fund picks weight cap."
        found[day] = Selection(
            weights,
            source.imported_at,
            source.schemes_read,
            source.schemes_expected,
            reason,
        )
    return found


def _conviction(
    session: Session,
    months: Mapping[date, FundChangeMonth],
) -> dict[date, Selection]:
    stocks: dict[date, dict[str, conviction.Stock]] = defaultdict(dict)
    for row in session.scalars(select(FundChangeStock).where(FundChangeStock.month.in_(months))):
        stocks[row.month][row.isin] = read.change_stock(row)
    changes: dict[date, list[conviction.SchemeChange]] = defaultdict(list)
    for change in session.scalars(
        select(FundSchemeChange).where(
            FundSchemeChange.month.in_(months),
            FundSchemeChange.status == SchemeChangeStatus.INCREASED,
            FundSchemeChange.weight_pct > FundSchemeChange.previous_weight_pct,
        )
    ):
        changes[change.month].append(read.scheme_change(change))
    found = {}
    for day, source in months.items():
        tallies = {isin: conviction.Tally(0, 0, 0) for isin in stocks[day]}
        selected = conviction.conviction_list(stocks[day], changes[day], tallies)
        weights = {s.stock.isin: Decimal(1) / len(selected) for s in selected}
        reason = None
        if source.previous_month != _plus_months(day, -1):
            reason = "The change file does not compare consecutive months."
        found[day] = Selection(
            weights,
            source.imported_at,
            source.schemes_compared,
            source.schemes_expected,
            reason,
        )
    return found


def _first_session(
    month: date,
    days: Sequence[date],
    calendar: Calendar,
) -> date | None:
    if month.year in calendar.loaded_years:
        expected = calendar.next_trading_day(month - timedelta(days=1))
        return expected if expected in days else None
    # Without a holiday list, another stored index can prove an earlier session was missed.
    found = next((day for day in days if month <= day < _plus_months(month, 1)), None)
    return found if found is not None and (found - month).days < 7 else None


def _result(
    selected: Selection | None,
    start: date | None,
    end: date | None,
    instruments: Mapping[str, int],
    prices: Mapping[tuple[int, date], Decimal],
    actions: Mapping[int, set[date]],
    window_reason: str | None,
) -> FundSelectionResult:
    if selected is None:
        return FundSelectionResult(
            names=0,
            priced=0,
            return_pct=None,
            reason="No source file is stored for this month.",
            imported_at=None,
            schemes_read=None,
            schemes_expected=None,
        )
    returns: dict[str, Decimal] = {}
    action_count = 0
    if start is not None and end is not None:
        for isin in selected.weights:
            instrument = instruments.get(isin)
            if instrument is None:
                continue
            if any(start < day <= end for day in actions.get(instrument, ())):
                action_count += 1
                continue
            first, last = prices.get((instrument, start)), prices.get((instrument, end))
            if first is not None and last is not None and first > 0 and last > 0:
                returns[isin] = last / first - 1
    reason = selected.reason or window_reason
    if reason is None:
        if not selected.weights:
            reason = "No stocks qualify in this source month."
        elif action_count:
            reason = f"{action_count} selected stocks have a corporate action in the window."
        elif len(returns) != len(selected.weights):
            reason = "Some selected stocks lack both exact-date closes. No stocks are dropped."
    value = None
    if reason is None:
        value = sum((returns[i] * w * 100 for i, w in selected.weights.items()), Decimal(0))
        value = value.quantize(Decimal("0.01"))
    return FundSelectionResult(
        names=len(selected.weights),
        priced=len(returns),
        return_pct=value,
        reason=reason,
        imported_at=selected.imported_at,
        schemes_read=selected.read,
        schemes_expected=selected.expected,
    )


@router.get("/funds")
def historical_fund_selections(db: Db, now: Now) -> FundsBacktestOut:
    """Two independent one-month selection tests from stored disclosure months."""
    # A corrected import replaces a month and all its rows in one transaction.
    db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    funds = {row.month: row for row in db.scalars(select(FundMonth))}
    changes = {row.month: row for row in db.scalars(select(FundChangeMonth))}
    months = sorted(funds.keys() | changes.keys())
    caveats = [
        "Each disclosure month M is assumed available by the first session in M+2. The test "
        "buys at that close and ends at the first session in M+3. Actual import times are shown "
        "separately and may be later. This is an assumed-availability study, not a live record.",
        "Source months use the latest corrected files stored today. Original publication "
        "versions and their availability are not reconstructed.",
        "Fund picks uses the canonical capped weights and coverage floor. Bought more is an "
        "experimental equal-weight cohort from the canonical conviction list, not a trading rule.",
        "These are independent one-month selection tests. They do not replay Fund picks' "
        "hold, exit or rebalance actions, and must not be compounded into a strategy record.",
        "Stock closes and the Nifty 50 price index exclude dividends, costs and taxes. "
        "Missing prices or known non-dividend corporate actions withhold the whole cohort. "
        "There is no stale-price fill or reweighting of survivors. Demerger adjustments and "
        "unrecorded actions may be missing.",
        "A loaded exchange calendar determines the first session. Otherwise the first "
        "observed index session within the first seven days is used; missing earlier sessions "
        "cannot be ruled out without the calendar.",
    ]
    if not months:
        return FundsBacktestOut(months=[], caveats=caveats)
    picks, bought = _picks(db, funds), _conviction(db, changes)
    today = now.astimezone(IST).date()
    first, last = _plus_months(months[0], 2), _plus_months(months[-1], 4)
    calendar = load_calendar(db)
    observed = list(
        db.scalars(
            select(IndexBar.day)
            .where(IndexBar.day >= first, IndexBar.day < last, IndexBar.day < today)
            .distinct()
            .order_by(IndexBar.day)
        )
    )
    nifty = dict(
        db.execute(
            select(IndexBar.day, IndexBar.close).where(
                IndexBar.index_code == "NIFTY 50",
                IndexBar.day >= first,
                IndexBar.day < last,
                IndexBar.day < today,
            )
        ).all()
    )
    windows = {
        m: (
            _first_session(_plus_months(m, 2), observed, calendar),
            _first_session(_plus_months(m, 3), observed, calendar),
        )
        for m in months
    }
    isins = {isin for s in (*picks.values(), *bought.values()) for isin in s.weights}
    instruments = dict(
        db.execute(
            select(Instrument.isin, Instrument.id).where(
                Instrument.isin.in_(isins),
            )
        ).all()
    )
    ids = set(instruments.values())
    days = {day for pair in windows.values() for day in pair if day is not None}
    stamps = [datetime.combine(day, time(), IST) for day in days]
    prices = {
        (instrument, at.astimezone(IST).date()): close
        for instrument, at, close in db.execute(
            select(PriceBar.instrument_id, PriceBar.starts_at, PriceBar.close).where(
                PriceBar.instrument_id.in_(ids),
                PriceBar.timeframe == Timeframe.DAY,
                PriceBar.starts_at.in_(stamps),
            )
        )
    }
    actions: dict[int, set[date]] = defaultdict(set)
    for model in (ListedActionSnapshot, FiledAction):
        for instrument, day in db.execute(
            select(model.instrument_id, model.ex_date).where(
                model.instrument_id.in_(ids),
                model.ex_date >= first,
                model.ex_date < last,
                model.kind != ListedAction.DIVIDEND,
            )
        ):
            actions[instrument].add(day)
    out = []
    for month, (start, end) in windows.items():
        reason = None
        benchmark = None
        if start is None or end is None or start not in nifty or end not in nifty:
            reason = "The first-session Nifty 50 closes for the full window are not on file yet."
        elif nifty[start] <= 0 or nifty[end] <= 0:
            reason = "The first-session Nifty 50 closes are not positive."
        else:
            benchmark = ((nifty[end] / nifty[start] - 1) * 100).quantize(Decimal("0.01"))
        out.append(
            FundBacktestMonth(
                month=month.strftime("%Y-%m"),
                start=start,
                end=end,
                nifty_pct=benchmark,
                window_reason=reason,
                picks=_result(picks.get(month), start, end, instruments, prices, actions, reason),
                conviction=_result(
                    bought.get(month), start, end, instruments, prices, actions, reason
                ),
            )
        )
    return FundsBacktestOut(months=out, caveats=caveats)
