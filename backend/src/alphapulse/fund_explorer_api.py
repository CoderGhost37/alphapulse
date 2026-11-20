"""The fund explorer over HTTP: live schemes filtered and sorted by TER, 3-year rolling return
or consistency, and one scheme's NAV series, TER history and rolling returns with every
window's working. Percents and returns leave as decimal strings in percent units.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, PlainSerializer
from sqlalchemy import select

from alphapulse.fund_api import ArtifactRef, NavValue, SchemeOut, one_scheme, scheme_search
from alphapulse.funds import explorer
from alphapulse.funds.explorer import FundQuery, FundSort, TerBasis
from alphapulse.funds.rolling import (
    HORIZONS,
    LOOKBACK_YEARS,
    MAX_GAP,
    MIN_PEERS,
    MIN_WINDOWS,
    pays_out,
)
from alphapulse.models import FundMetricSnapshot, Scheme
from alphapulse.models.enums import SchemePlan, SchemeTaxClass
from alphapulse.system_api import Db, IstDatetime

router = APIRouter(prefix="/api/funds", tags=["funds"])

# Exact, without trailing zeros: 1.29, 12.3456789012.
Percent = Annotated[
    Decimal, PlainSerializer(lambda value: f"{value.normalize():f}", return_type=str)
]


class CategoryOut(BaseModel):
    key: str = Field(description="Pass as `category`. AMFI's spellings of one category share it.")
    label: str = Field(description="The spelling most live schemes in it carry.")
    count: int


class FundOut(BaseModel):
    amfi_code: int
    name: str
    amc: str
    category: str | None
    plan: SchemePlan | None
    option: str | None
    pays_out: bool = Field(
        description="An IDCW, dividend or bonus option: its NAV drops at each payout, so a NAV "
        "return leaves the payouts out and it never sets a category median."
    )
    tax_class: SchemeTaxClass | None
    nav: NavValue
    nav_date: date
    ter_percent: Percent | None = Field(description="This scheme's total TER, percent a year.")
    ter_date: date | None = Field(description="The TER date in AMFI's file it was read from.")
    median_3y_percent: Percent | None = Field(
        description="Median 3-year rolling CAGR, percent a year, over month-end windows."
    )
    windows_3y: int | None
    beats_3y: int | None
    benchmarked_3y: int | None
    consistency_3y_percent: Percent | None = Field(
        description="Share of 3-year windows that beat the category median, percent."
    )


class FundListOut(BaseModel):
    newest_nav_date: date | None
    live_from: date | None = Field(
        description="Schemes with no NAV since this date have stopped and are not listed."
    )
    total: int
    offset: int
    limit: int
    funds: list[FundOut]
    categories: list[CategoryOut] = Field(description="Every peer category with live schemes.")


@router.get("")
def list_funds(
    db: Db,
    category: Annotated[str | None, Query(description="A category key from `categories`.")] = None,
    tax_class: SchemeTaxClass | None = None,
    q: Annotated[
        str | None,
        Query(min_length=2, description="An AMFI scheme code, an ISIN, or words of a name."),
    ] = None,
    sort: FundSort = FundSort.NAME,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> FundListOut:
    """Live schemes. TER sorts lowest first; the 3-year median and consistency highest first.
    A scheme without the sorted figure comes last.
    """
    page = explorer.list_funds(
        db,
        FundQuery(
            category=category,
            tax_class=tax_class,
            search=scheme_search(q) if q else None,
            sort=sort,
            offset=offset,
            limit=limit,
        ),
    )
    return FundListOut(
        newest_nav_date=page.newest_nav_date,
        live_from=page.live_from,
        total=page.total,
        offset=offset,
        limit=limit,
        funds=[
            FundOut(
                amfi_code=row.scheme.amfi_code,
                name=row.scheme.name,
                amc=row.scheme.amc,
                category=row.scheme.category,
                plan=row.scheme.plan,
                option=row.scheme.option,
                pays_out=pays_out(row.scheme.option),
                tax_class=row.tax_class,
                nav=row.nav,
                nav_date=row.nav_date,
                ter_percent=row.ter,
                ter_date=row.ter_date if row.ter is not None else None,
                median_3y_percent=explorer.percent(row.median_3y),
                windows_3y=row.windows_3y,
                beats_3y=row.beats_3y,
                benchmarked_3y=row.benchmarked_3y,
                consistency_3y_percent=explorer.share_percent(
                    row.beats_3y or 0, row.benchmarked_3y or 0
                ),
            )
            for row in page.rows
        ],
        categories=[
            CategoryOut(key=item.key, label=item.label, count=item.count)
            for item in page.categories
        ],
    )


class TaxClassOut(BaseModel):
    tax_class: SchemeTaxClass
    derived_class: SchemeTaxClass
    overridden: bool


class NavPointOut(BaseModel):
    nav_date: date
    nav: NavValue


class TerComponentOut(BaseModel):
    plan: str
    label: str = Field(description="AMFI's column header, less the plan.")
    value_percent: Percent


class TerMonthOut(BaseModel):
    month: date
    ter_date: date = Field(description="The latest TER date AMFI published in the month.")
    nsdl_code: str
    ter_percent: Percent | None = Field(description="This scheme's total TER.")
    regular_base_percent: Percent
    regular_total_percent: Percent
    direct_base_percent: Percent
    direct_total_percent: Percent
    components: list[TerComponentOut]
    artifact: ArtifactRef


class TerLineOut(BaseModel):
    nsdl_code: str
    name: str
    category: str


class TerOut(BaseModel):
    basis: TerBasis | None = Field(
        description="Which plan's columns are this scheme's. Null when it has no plan and AMFI "
        "filed both."
    )
    lines: list[TerLineOut] = Field(description="AMFI's TER lines matched to this scheme.")
    months: list[TerMonthOut] = Field(description="Newest first.")


class RollingWindowOut(BaseModel):
    month_end: date
    start: date
    start_nav: NavValue
    end: date
    end_nav: NavValue
    cagr_percent: Percent
    category_median_percent: Percent | None
    beat: bool | None


class PointReturnOut(BaseModel):
    start: date
    start_nav: NavValue
    end: date
    end_nav: NavValue
    cagr_percent: Percent


class RollingHorizonOut(BaseModel):
    years: int
    window_count: int
    median_percent: Percent | None = Field(
        description=f"Null with fewer than {MIN_WINDOWS} windows."
    )
    p10_percent: Percent | None
    p90_percent: Percent | None
    benchmarked: int
    beats: int
    consistency_percent: Percent | None
    peers: int = Field(description="Schemes that set this horizon's category medians.")
    point: PointReturnOut | None = Field(description="Ending at the latest NAV.")
    windows: list[RollingWindowOut] = Field(description="Oldest first.")


class RollingOut(BaseModel):
    as_of: date
    computed_at: IstDatetime
    lookback_years: int
    min_windows: int
    min_peers: int
    max_gap_days: int
    horizons: list[RollingHorizonOut]


class FundDetailOut(BaseModel):
    scheme: SchemeOut
    category_key: str | None
    tax_class: TaxClassOut | None
    pays_out: bool
    live: bool
    latest_nav_date: date | None
    newest_nav_date: date | None
    navs: list[NavPointOut] = Field(description="Every stored NAV, oldest first.")
    ter: TerOut
    rolling: RollingOut | None
    rolling_reason: str | None = Field(description="Why there are no rolling returns.")


def _horizon(row: FundMetricSnapshot, navs: dict[date, Decimal], peers: int) -> RollingHorizonOut:
    windows = []
    for entry in row.windows:
        start, end = date.fromisoformat(entry["start"]), date.fromisoformat(entry["end"])
        cagr = Decimal(entry["cagr"])
        median = Decimal(entry["median"]) if entry["median"] is not None else None
        windows.append(
            RollingWindowOut(
                month_end=date.fromisoformat(entry["month_end"]),
                start=start,
                start_nav=navs[start],
                end=end,
                end_nav=navs[end],
                cagr_percent=cagr.scaleb(2),
                category_median_percent=median.scaleb(2) if median is not None else None,
                beat=cagr > median if median is not None else None,
            )
        )
    point = None
    if row.point_start is not None and row.point_return is not None:
        point = PointReturnOut(
            start=row.point_start,
            start_nav=navs[row.point_start],
            end=row.as_of,
            end_nav=navs[row.as_of],
            cagr_percent=row.point_return.scaleb(2),
        )
    return RollingHorizonOut(
        years=row.horizon_years,
        window_count=row.window_count,
        median_percent=explorer.percent(row.median),
        p10_percent=explorer.percent(row.p10),
        p90_percent=explorer.percent(row.p90),
        benchmarked=row.benchmarked,
        beats=row.beats,
        consistency_percent=explorer.share_percent(row.beats, row.benchmarked),
        peers=peers,
        point=point,
        windows=windows,
    )


def _rolling_reason(state: explorer.SchemeState, rows: list[FundMetricSnapshot]) -> str | None:
    if rows:
        return None
    if state.latest_nav_date is None:
        return "AMFI has never sent a NAV for this scheme."
    if not state.live:
        return (
            f"Its NAV stopped on {state.latest_nav_date.isoformat()}: no NAV in the "
            "30 days before the newest stored NAV, so it is skipped as merged or closed."
        )
    return "Not worked out yet: the fund_metrics job runs after the NAV job."


@router.get("/{amfi_code}")
def get_fund(amfi_code: int, db: Db) -> FundDetailOut:
    scheme_out = one_scheme(db, amfi_code)
    scheme = db.scalars(select(Scheme).where(Scheme.amfi_code == amfi_code)).one()
    state = explorer.scheme_state(db, scheme)
    points = explorer.nav_points(db, scheme.id)
    navs = dict(points)
    lines, months = explorer.ter_history(db, scheme.id)
    rows = explorer.snapshots(db, scheme.id)
    rolling = None
    if rows:
        rolling = RollingOut(
            as_of=rows[0].as_of,
            computed_at=explorer.computed_at(rows) or rows[0].computed_at,
            lookback_years=LOOKBACK_YEARS,
            min_windows=MIN_WINDOWS,
            min_peers=MIN_PEERS,
            max_gap_days=MAX_GAP.days,
            horizons=[
                _horizon(row, navs, explorer.peers(db, scheme, row.horizon_years))
                for row in rows
                if row.horizon_years in HORIZONS
            ],
        )
    basis = (
        explorer.ter_basis(scheme.plan, months[0].regular_total, months[0].direct_total)
        if months
        else None
    )
    return FundDetailOut(
        scheme=scheme_out,
        category_key=state.peer_category,
        tax_class=TaxClassOut(
            tax_class=state.tax_class,
            derived_class=state.derived_class,
            overridden=state.overridden,
        )
        if state.tax_class is not None and state.derived_class is not None
        else None,
        pays_out=state.pays_out,
        live=state.live,
        latest_nav_date=state.latest_nav_date,
        newest_nav_date=state.newest_nav_date,
        navs=[NavPointOut(nav_date=day, nav=nav) for day, nav in points],
        ter=TerOut(
            basis=basis,
            lines=[
                TerLineOut(nsdl_code=line.nsdl_code, name=line.name, category=line.category)
                for line in lines
            ],
            months=[
                TerMonthOut(
                    month=month.month,
                    ter_date=month.ter_date,
                    nsdl_code=month.nsdl_code,
                    ter_percent=explorer.scheme_ter(
                        scheme.plan, month.regular_total, month.direct_total
                    ),
                    regular_base_percent=month.regular_base,
                    regular_total_percent=month.regular_total,
                    direct_base_percent=month.direct_base,
                    direct_total_percent=month.direct_total,
                    components=[
                        TerComponentOut(
                            plan=part["plan"],
                            label=part["label"],
                            value_percent=Decimal(part["value"]),
                        )
                        for part in month.components
                    ],
                    artifact=ArtifactRef.of(month.artifact),
                )
                for month in months
            ],
        ),
        rolling=rolling,
        rolling_reason=_rolling_reason(state, rows),
    )
