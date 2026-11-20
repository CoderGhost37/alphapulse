"""What the Backtest card on Research → Sectors reads: the latest stored backtest of the
sector model, as it was taken.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, Field, PlainSerializer
from sqlalchemy import select

from alphapulse.models import SectorBacktest, SectorBacktestMonth
from alphapulse.models.enums import Factor
from alphapulse.scoring.factors import BY_FACTOR
from alphapulse.system_api import Db, IstDatetime
from alphapulse.universe.sectors import SECTORS

router = APIRouter(prefix="/api/sectors", tags=["sectors"])

# A percent or percentage points, sent as text, never a float.
Exact = Annotated[Decimal, PlainSerializer(lambda value: f"{value:f}", return_type=str)]
_SECTOR_NAMES = {sector.code: sector.name for sector in SECTORS}


class SectorRef(BaseModel):
    code: str
    name: str


class FactorRef(BaseModel):
    factor: Factor
    name: str
    weight: Exact = Field(description="The weight the backtest used, 0 to 10.")


class StoredWindow(BaseModel):
    end: date
    sectors: int
    third: int
    top: list[str]
    bottom: list[str]
    top_return: Decimal | None
    bottom_return: Decimal | None
    spread: Decimal | None
    nifty_return: Decimal | None
    top_less_nifty: Decimal | None


class StoredStats(BaseModel):
    months: int
    hits: int
    hit_rate: Decimal | None
    mean_spread: Decimal | None
    median_spread: Decimal | None
    mean_top_less_nifty: Decimal | None


class StoredHorizon(BaseModel):
    overall: StoredStats
    by_year: dict[int, StoredStats]


class StoredSettings(BaseModel):
    method: str
    scoring_method: str
    weights: dict[Factor, Decimal]
    factors_read: list[Factor]
    factors_unweighed: list[Factor]
    reader_methods: list[str]
    horizons: list[int]
    thirds: str
    first_month: date | None
    last_month: date | None
    cap_list_period_end: date | None
    members: int
    members_with_units: int


class StatsOut(BaseModel):
    months: int = Field(description="Months tested: a composite and a return for 5 sectors.")
    hits: int = Field(description="Months whose top third beat its bottom third.")
    hit_rate: Exact | None = Field(description="Hits over months tested, percent, 2 places.")
    mean_spread: Exact | None = Field(
        description="Mean of top-third return less bottom-third return, percentage points."
    )
    median_spread: Exact | None
    mean_top_less_nifty: Exact | None = Field(
        description="Mean of top-third return less the Nifty 500's, percentage points."
    )


class YearOut(StatsOut):
    year: int = Field(description="The year the windows start in.")


class HorizonOut(BaseModel):
    months: int = Field(description="The window's length in months.")
    overall: StatsOut
    by_year: list[YearOut]


class WindowOut(BaseModel):
    months: int = Field(description="The window's length in months.")
    end: date = Field(description="The Nifty 500 session the window ends at.")
    sectors: int = Field(description="Sectors with a composite and a return over the window.")
    third: int = Field(description="Sectors in each third; 0 when the month is not tested.")
    top: list[SectorRef]
    bottom: list[SectorRef]
    top_return: Exact | None = Field(description="The top third's mean return, percent.")
    bottom_return: Exact | None
    spread: Exact | None = Field(description="Top less bottom, percentage points.")
    nifty_return: Exact | None
    top_less_nifty: Exact | None
    cumulative_spread: Exact | None = Field(
        description="The sum of this window's spread and every earlier tested one's, "
        "percentage points. Windows overlap, so it is no return. None when not tested."
    )


class MonthOut(BaseModel):
    month_end: date = Field(description="The month's last Nifty 500 session.")
    factors: list[Factor] = Field(description="The factors the month's composites weighed.")
    windows: list[WindowOut]


class BacktestOut(BaseModel):
    id: int
    taken_at: IstDatetime
    by_schedule: bool
    method: str
    scoring_method: str
    factors: list[FactorRef] = Field(description="The factors read, each weighted above 0.")
    unweighed: list[FactorRef] = Field(description="Factors 3 to 6 weighted 0, so not read.")
    reader_methods: list[str]
    thirds: str
    first_month: date | None
    last_month: date | None
    cap_list_period_end: date | None = Field(description="The AMFI list every month's units use.")
    members: int = Field(description="Today's Nifty 500 members, read for every month.")
    members_with_units: int
    summary: list[HorizonOut]
    months: list[MonthOut]


class BacktestLatest(BaseModel):
    backtest: BacktestOut | None = Field(description="None until a backtest is taken.")


def _sectors(codes: list[str]) -> list[SectorRef]:
    return [SectorRef(code=code, name=_SECTOR_NAMES[code]) for code in codes]


def _factor(factor: Factor, settings: StoredSettings) -> FactorRef:
    return FactorRef(factor=factor, name=BY_FACTOR[factor].name, weight=settings.weights[factor])


@router.get("/backtest")
def get_latest_backtest(db: Db) -> BacktestLatest:
    """The latest backtest of the sector model, with every month it tested."""
    run = db.scalars(
        select(SectorBacktest)
        .order_by(SectorBacktest.taken_at.desc(), SectorBacktest.id.desc())
        .limit(1)
    ).first()
    if run is None:
        return BacktestLatest(backtest=None)
    settings = StoredSettings.model_validate(run.settings)
    rows = db.scalars(
        select(SectorBacktestMonth)
        .where(SectorBacktestMonth.run_id == run.id)
        .order_by(SectorBacktestMonth.month_end)
    ).all()
    running: dict[int, Decimal] = {}
    months = []
    for row in rows:
        windows = []
        for key, raw in sorted(row.windows.items(), key=lambda item: int(item[0])):
            horizon = int(key)
            stored = StoredWindow.model_validate(raw)
            cumulative = None
            if stored.spread is not None:
                cumulative = running.get(horizon, Decimal(0)) + stored.spread
                running[horizon] = cumulative
            windows.append(
                WindowOut(
                    months=horizon,
                    end=stored.end,
                    sectors=stored.sectors,
                    third=stored.third,
                    top=_sectors(stored.top),
                    bottom=_sectors(stored.bottom),
                    top_return=stored.top_return,
                    bottom_return=stored.bottom_return,
                    spread=stored.spread,
                    nifty_return=stored.nifty_return,
                    top_less_nifty=stored.top_less_nifty,
                    cumulative_spread=cumulative,
                )
            )
        months.append(
            MonthOut(
                month_end=row.month_end,
                factors=[Factor(factor) for factor in row.factors],
                windows=windows,
            )
        )
    summary = []
    for key, raw in sorted(run.summary.items(), key=lambda item: int(item[0])):
        stored_horizon = StoredHorizon.model_validate(raw)
        summary.append(
            HorizonOut(
                months=int(key),
                overall=StatsOut(**stored_horizon.overall.model_dump()),
                by_year=[
                    YearOut(year=year, **found.model_dump())
                    for year, found in sorted(stored_horizon.by_year.items())
                ],
            )
        )
    return BacktestLatest(
        backtest=BacktestOut(
            id=run.id,
            taken_at=run.taken_at,
            by_schedule=run.job_run_id is not None,
            method=settings.method,
            scoring_method=settings.scoring_method,
            factors=[_factor(factor, settings) for factor in settings.factors_read],
            unweighed=[_factor(factor, settings) for factor in settings.factors_unweighed],
            reader_methods=settings.reader_methods,
            thirds=settings.thirds,
            first_month=settings.first_month,
            last_month=settings.last_month,
            cap_list_period_end=settings.cap_list_period_end,
            members=settings.members,
            members_with_units=settings.members_with_units,
            summary=summary,
            months=months,
        )
    )
