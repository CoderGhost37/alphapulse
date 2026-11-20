"""What the UI reads about mutual fund schemes and the AMFI feed: scheme search, NAVs traced to
the file they came from, each NAVAll fetch with its checks, and the history backfill windows.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, PlainSerializer
from sqlalchemy import ColumnElement, Select, and_, or_, select, true
from sqlalchemy.orm import aliased

from alphapulse.amfi.checks import CheckResult
from alphapulse.models import (
    AmfiHistoryWindow,
    AmfiNavFetch,
    JobRun,
    NavSnapshot,
    RawArtifact,
    Scheme,
)
from alphapulse.models.enums import HistoryWindowStatus, SchemePlan
from alphapulse.system_api import Db, IstDatetime

# A NAV leaves the API as a plain decimal string, never a float, without Postgres's padding.
NavValue = Annotated[
    Decimal, PlainSerializer(lambda value: format(value.normalize(), "f"), return_type=str)
]
_ISIN = re.compile(r"IN[A-Z0-9]{10}")
_CHECK_ORDER = ("row_count", "nav_moves", "freshness", "dormant")


class ArtifactRef(BaseModel):
    id: int
    name: str
    sha256: str
    fetched_at: IstDatetime

    @classmethod
    def of(cls, artifact: RawArtifact) -> Self:
        return cls(
            id=artifact.id,
            name=artifact.name,
            sha256=artifact.sha256,
            fetched_at=artifact.fetched_at,
        )


class LatestNav(BaseModel):
    nav: NavValue
    nav_date: date = Field(description="The date AMFI gives the NAV for: its as-of date.")
    source: Literal["amfi"] = "amfi"
    artifact: ArtifactRef | None = Field(description="The raw file this NAV was read from.")


class SchemeOut(BaseModel):
    amfi_code: int
    name: str
    amc: str
    category: str | None
    plan: SchemePlan | None
    option: str | None
    isin_payout_or_growth: str | None
    isin_reinvestment: str | None
    latest_nav: LatestNav | None


class NavPoint(BaseModel):
    nav_date: date
    nav: NavValue
    artifact_id: int | None


class NavSeries(BaseModel):
    scheme: SchemeOut
    points: list[NavPoint] = Field(description="Oldest first.")
    artifacts: list[ArtifactRef] = Field(description="Every raw file the points came from.")


class NavFetchOut(BaseModel):
    id: int
    job_run_id: int
    scheduled_for: IstDatetime | None = Field(description="The slot. Null for a manual run.")
    fetched_at: IstDatetime
    http_status: int = Field(description="200 for a new download, 304 when it was unchanged.")
    last_modified: IstDatetime | None = Field(description="AMFI's Last-Modified for the file.")
    etag: str | None
    artifact_id: int | None
    data_rows: int | None
    problems: dict[str, int] = Field(description="Parser problems by kind.")
    newest_nav_date: date | None
    business_date: date
    schemes_at_business_date: int = Field(
        description="Schemes with a NAV dated on or after the business date at this fetch. "
        "Compared across a night's slots, it shows when AMFI publishes."
    )
    dormant_schemes: int
    checks: list[CheckResult]


class NavFetchPage(BaseModel):
    fetches: list[NavFetchOut]
    next_before: int | None = Field(description="Pass as `before` to get the next older page.")


class HistoryWindowOut(BaseModel):
    id: int
    amc_id: int
    from_date: date
    to_date: date
    scheme_codes: list[int] = Field(description="Empty means every scheme of the AMC.")
    status: HistoryWindowStatus
    attempts: int
    artifact_id: int | None
    rows_changed: int | None
    disagreements: int | None
    finished_at: IstDatetime | None
    error: str | None


router = APIRouter(prefix="/api")


def _with_latest_nav() -> Select[Scheme, NavSnapshot, RawArtifact]:
    """Schemes with their latest NAV and its file. Both are null for a scheme with no NAV."""
    latest_date = (
        select(NavSnapshot.nav_date)
        .where(NavSnapshot.scheme_id == Scheme.id)
        .order_by(NavSnapshot.nav_date.desc())
        .limit(1)
        .scalar_subquery()
    )
    nav = aliased(NavSnapshot)
    return (
        select(Scheme, nav, RawArtifact)
        .select_from(Scheme)
        .outerjoin(nav, and_(nav.scheme_id == Scheme.id, nav.nav_date == latest_date))
        .outerjoin(RawArtifact, RawArtifact.id == nav.raw_artifact_id)
    )


def _scheme_out(scheme: Scheme, nav: NavSnapshot | None, artifact: RawArtifact | None) -> SchemeOut:
    return SchemeOut(
        amfi_code=scheme.amfi_code,
        name=scheme.name,
        amc=scheme.amc,
        category=scheme.category,
        plan=scheme.plan,
        option=scheme.option,
        isin_payout_or_growth=scheme.isin_payout_or_growth,
        isin_reinvestment=scheme.isin_reinvestment,
        latest_nav=LatestNav(
            nav=nav.nav,
            nav_date=nav.nav_date,
            artifact=ArtifactRef.of(artifact) if artifact else None,
        )
        if nav
        else None,
    )


def scheme_search(text: str) -> ColumnElement[bool]:
    """Schemes matching an AMFI scheme code, an ISIN, or every word of a name."""
    term = text.strip()
    if term.isdigit():
        return Scheme.amfi_code == int(term)
    if _ISIN.fullmatch(term.upper()):
        isin = term.upper()
        return or_(Scheme.isin_payout_or_growth == isin, Scheme.isin_reinvestment == isin)
    words = [re.sub(r"([\\%_])", r"\\\1", word) for word in term.split()]
    return and_(true(), *(Scheme.name.ilike(f"%{word}%") for word in words))


def one_scheme(db: Db, amfi_code: int) -> SchemeOut:
    found = db.execute(_with_latest_nav().where(Scheme.amfi_code == amfi_code)).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no scheme with AMFI code {amfi_code}")
    scheme, nav, artifact = found
    return _scheme_out(scheme, nav, artifact)


@router.get("/schemes", tags=["funds"])
def search_schemes(
    db: Db,
    q: Annotated[
        str, Query(min_length=2, description="An AMFI scheme code, an ISIN, or words of a name.")
    ],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SchemeOut]:
    statement = _with_latest_nav().where(scheme_search(q))
    rows = db.execute(statement.order_by(Scheme.name, Scheme.amfi_code).limit(limit)).all()
    return [_scheme_out(scheme, nav, artifact) for scheme, nav, artifact in rows]


@router.get("/schemes/{amfi_code}", tags=["funds"])
def get_scheme(amfi_code: int, db: Db) -> SchemeOut:
    return one_scheme(db, amfi_code)


@router.get("/schemes/{amfi_code}/navs", tags=["funds"])
def nav_series(
    amfi_code: int,
    db: Db,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
) -> NavSeries:
    scheme = one_scheme(db, amfi_code)
    statement = (
        select(NavSnapshot)
        .join(Scheme)
        .where(Scheme.amfi_code == amfi_code)
        .order_by(NavSnapshot.nav_date)
    )
    if from_date:
        statement = statement.where(NavSnapshot.nav_date >= from_date)
    if to_date:
        statement = statement.where(NavSnapshot.nav_date <= to_date)
    navs = list(db.scalars(statement))
    artifact_ids = {nav.raw_artifact_id for nav in navs if nav.raw_artifact_id is not None}
    artifacts = db.scalars(
        select(RawArtifact).where(RawArtifact.id.in_(artifact_ids)).order_by(RawArtifact.id)
    )
    return NavSeries(
        scheme=scheme,
        points=[
            NavPoint(nav_date=nav.nav_date, nav=nav.nav, artifact_id=nav.raw_artifact_id)
            for nav in navs
        ],
        artifacts=[ArtifactRef.of(artifact) for artifact in artifacts],
    )


@router.get("/amfi/fetches", tags=["amfi"])
def list_nav_fetches(
    db: Db,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[int | None, Query(description="Only fetches with a smaller id.")] = None,
) -> NavFetchPage:
    """Every amfi_nav fetch, newest first, with its checks and publish-time counts."""
    statement = select(AmfiNavFetch, JobRun.scheduled_for).join(JobRun)
    if before is not None:
        statement = statement.where(AmfiNavFetch.id < before)
    rows = db.execute(statement.order_by(AmfiNavFetch.id.desc()).limit(limit + 1)).all()
    page = rows[:limit]
    return NavFetchPage(
        fetches=[
            NavFetchOut(
                id=fetch.id,
                job_run_id=fetch.job_run_id,
                scheduled_for=scheduled_for,
                fetched_at=fetch.fetched_at,
                http_status=fetch.http_status,
                last_modified=fetch.last_modified,
                etag=fetch.etag,
                artifact_id=fetch.raw_artifact_id,
                data_rows=fetch.data_rows,
                problems=fetch.problems,
                newest_nav_date=fetch.newest_nav_date,
                business_date=fetch.business_date,
                schemes_at_business_date=fetch.schemes_at_business_date,
                dormant_schemes=fetch.dormant_schemes,
                checks=[
                    CheckResult.model_validate(fetch.checks[name])
                    for name in _CHECK_ORDER
                    if name in fetch.checks
                ],
            )
            for fetch, scheduled_for in page
        ],
        next_before=page[-1][0].id if len(rows) > limit else None,
    )


@router.get("/amfi/history-windows", tags=["amfi"])
def list_history_windows(db: Db) -> list[HistoryWindowOut]:
    windows = db.scalars(
        select(AmfiHistoryWindow).order_by(
            AmfiHistoryWindow.amc_id, AmfiHistoryWindow.from_date, AmfiHistoryWindow.id
        )
    )
    return [
        HistoryWindowOut(
            id=window.id,
            amc_id=window.amc_id,
            from_date=window.from_date,
            to_date=window.to_date,
            scheme_codes=window.scheme_codes,
            status=window.status,
            attempts=window.attempts,
            artifact_id=window.raw_artifact_id,
            rows_changed=window.rows_changed,
            disagreements=window.disagreements,
            finished_at=window.finished_at,
            error=window.error,
        )
        for window in windows
    ]
