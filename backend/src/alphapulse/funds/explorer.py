"""What the fund explorer reads: live schemes with their TER, tax class and 3-year rolling
return, and one scheme's NAVs, TER history and rolling returns with every window's working.

A scheme is live when its latest NAV is no more than 30 days older than the newest NAV stored,
the rule the NAV job and the metrics job use for a scheme that stopped.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Numeric,
    Select,
    and_,
    case,
    cast,
    func,
    or_,
    select,
    true,
)
from sqlalchemy.orm import Session

from alphapulse.funds.categories import peer_category, raw_categories
from alphapulse.funds.metrics import stopped_before
from alphapulse.funds.rolling import pays_out
from alphapulse.models import (
    AmfiTer,
    AmfiTerLine,
    AmfiTerLink,
    FundMetricSnapshot,
    NavSnapshot,
    RawArtifact,
    Scheme,
    SchemeTaxClassification,
)
from alphapulse.models.enums import SchemePlan, SchemeTaxClass

_HUNDRED = Decimal(100)
_SHARE_PLACES = Decimal("0.0001")


class FundSort(StrEnum):
    NAME = "name"
    TER = "ter"
    MEDIAN_3Y = "median_3y"
    CONSISTENCY = "consistency"


class TerBasis(StrEnum):
    """Which of AMFI's two TER columns is a scheme's own."""

    DIRECT = "direct"
    REGULAR = "regular"
    # A single-plan scheme, such as most ETFs, whose TER AMFI files in one plan's columns with
    # the other plan's zero. NAVAll can still call it a direct or regular plan (360 ONE Gold
    # ETF is "direct" there, with its 0.47% in AMFI's Regular columns in Nov 2026).
    ONLY_PLAN_FILED = "only_plan_filed"


def _latest_nav_date() -> Any:
    return (
        select(NavSnapshot.nav_date)
        .where(NavSnapshot.scheme_id == Scheme.id)
        .order_by(NavSnapshot.nav_date.desc())
        .limit(1)
        .scalar_subquery()
    )


def newest_nav_date(session: Session) -> date | None:
    return session.scalar(select(func.max(_latest_nav_date())).select_from(Scheme))


def _scheme_ter(scheme: Any, regular: Any, direct: Any) -> Any:
    """`scheme_ter` in SQL, for sorting."""
    return case(
        (and_(scheme.plan == SchemePlan.DIRECT, or_(direct != 0, regular == 0)), direct),
        (and_(scheme.plan == SchemePlan.REGULAR, or_(regular != 0, direct == 0)), regular),
        (and_(regular == 0, direct != 0), direct),
        (and_(direct == 0, regular != 0), regular),
        else_=None,
    )


def ter_basis(plan: SchemePlan | None, regular: Decimal, direct: Decimal) -> TerBasis | None:
    """The scheme's own plan's column, unless that column is zero and the other is not: then
    AMFI filed a single-plan scheme in the other. None when a scheme with no plan has both or
    neither.
    """
    if plan is SchemePlan.DIRECT and (direct != 0 or regular == 0):
        return TerBasis.DIRECT
    if plan is SchemePlan.REGULAR and (regular != 0 or direct == 0):
        return TerBasis.REGULAR
    if (regular == 0) != (direct == 0):
        return TerBasis.ONLY_PLAN_FILED
    return None


def scheme_ter(plan: SchemePlan | None, regular: Decimal, direct: Decimal) -> Decimal | None:
    match ter_basis(plan, regular, direct):
        case TerBasis.DIRECT:
            return direct
        case TerBasis.REGULAR:
            return regular
        case TerBasis.ONLY_PLAN_FILED:
            return regular + direct
        case None:
            return None


def effective_class() -> Any:
    return func.coalesce(
        SchemeTaxClassification.override_class, SchemeTaxClassification.derived_class
    )


def share_percent(beats: int, benchmarked: int) -> Decimal | None:
    if not benchmarked:
        return None
    return (Decimal(beats) * _HUNDRED / Decimal(benchmarked)).quantize(_SHARE_PLACES)


def percent(ratio: Decimal | None) -> Decimal | None:
    """A stored fraction as percent units, exactly: 0.123 is 12.3."""
    return None if ratio is None else ratio.scaleb(2)


@dataclass(frozen=True)
class CategoryCount:
    key: str
    label: str
    count: int


@dataclass(frozen=True)
class FundRow:
    scheme: Scheme
    nav_date: date
    nav: Decimal
    tax_class: SchemeTaxClass | None
    ter_month: date | None
    ter_date: date | None
    ter: Decimal | None
    median_3y: Decimal | None
    windows_3y: int | None
    beats_3y: int | None
    benchmarked_3y: int | None


@dataclass(frozen=True)
class FundPage:
    newest_nav_date: date | None
    live_from: date | None
    total: int
    rows: list[FundRow]
    categories: list[CategoryCount]


@dataclass(frozen=True)
class FundQuery:
    category: str | None = None
    tax_class: SchemeTaxClass | None = None
    search: ColumnElement[bool] | None = None
    sort: FundSort = FundSort.NAME
    offset: int = 0
    limit: int = 50


def list_funds(session: Session, query: FundQuery) -> FundPage:
    newest = newest_nav_date(session)
    if newest is None:
        return FundPage(None, None, 0, [], [])
    live_from = stopped_before(newest)
    latest = _latest_nav_date().label("nav_date")
    live = select(Scheme.id, latest).subquery("live")

    ter = (
        select(AmfiTer.month, AmfiTer.ter_date, AmfiTer.regular_total, AmfiTer.direct_total)
        .join(AmfiTerLink, AmfiTerLink.line_id == AmfiTer.line_id)
        .where(AmfiTerLink.scheme_id == Scheme.id)
        .order_by(AmfiTer.month.desc(), AmfiTer.ter_date.desc(), AmfiTer.line_id.desc())
        .limit(1)
        .lateral("ter")
    )
    ter_value = _scheme_ter(Scheme, ter.c.regular_total, ter.c.direct_total).label("ter")
    metric = FundMetricSnapshot
    consistency = case(
        (metric.benchmarked > 0, cast(metric.beats, Numeric) / metric.benchmarked),
        else_=None,
    )
    tax_class = effective_class().label("tax_class")

    statement: Select[Any] = (
        select(
            Scheme,
            live.c.nav_date,
            NavSnapshot.nav,
            tax_class,
            ter.c.month,
            ter.c.ter_date,
            ter_value,
            metric.median,
            metric.window_count,
            metric.beats,
            metric.benchmarked,
        )
        .join(live, live.c.id == Scheme.id)
        .join(
            NavSnapshot,
            and_(NavSnapshot.scheme_id == Scheme.id, NavSnapshot.nav_date == live.c.nav_date),
        )
        .outerjoin(SchemeTaxClassification, SchemeTaxClassification.scheme_id == Scheme.id)
        .outerjoin(ter, true())
        .outerjoin(metric, and_(metric.scheme_id == Scheme.id, metric.horizon_years == 3))
        .where(live.c.nav_date >= live_from)
    )
    texts = raw_categories(session.scalars(select(Scheme.category).distinct()))
    if query.category is not None:
        statement = statement.where(Scheme.category.in_(texts.get(query.category, [])))
    if query.tax_class is not None:
        statement = statement.where(effective_class() == query.tax_class)
    if query.search is not None:
        statement = statement.where(query.search)

    total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    order: list[Any] = {
        FundSort.NAME: [],
        FundSort.TER: [ter_value.asc().nulls_last()],
        FundSort.MEDIAN_3Y: [metric.median.desc().nulls_last()],
        FundSort.CONSISTENCY: [consistency.desc().nulls_last(), metric.median.desc().nulls_last()],
    }[query.sort]
    rows = session.execute(
        statement.order_by(*order, Scheme.name, Scheme.amfi_code)
        .offset(query.offset)
        .limit(query.limit)
    ).all()

    counted = session.execute(
        select(Scheme.category, func.count())
        .join(live, live.c.id == Scheme.id)
        .where(live.c.nav_date >= live_from)
        .group_by(Scheme.category)
    ).all()
    return FundPage(
        newest_nav_date=newest,
        live_from=live_from,
        total=total,
        rows=[FundRow(*row) for row in rows],
        categories=_category_counts(counted),
    )


def _category_counts(counted: Sequence[Any]) -> list[CategoryCount]:
    totals: dict[str, int] = {}
    spellings: dict[str, dict[str, int]] = {}
    for category, count in counted:
        key = peer_category(category)
        if key is None:
            continue
        totals[key] = totals.get(key, 0) + count
        spellings.setdefault(key, {})[category] = count
    return [
        CategoryCount(
            key=key,
            label=min(spellings[key], key=lambda text: (-spellings[key][text], text)),
            count=totals[key],
        )
        for key in sorted(totals, key=lambda key: min(spellings[key]))
    ]


@dataclass(frozen=True)
class TerMonth:
    month: date
    ter_date: date
    nsdl_code: str
    regular_base: Decimal
    regular_total: Decimal
    direct_base: Decimal
    direct_total: Decimal
    components: list[dict[str, Any]]
    artifact: RawArtifact


@dataclass(frozen=True)
class TerLine:
    nsdl_code: str
    name: str
    category: str


def ter_history(session: Session, scheme_id: int) -> tuple[list[TerLine], list[TerMonth]]:
    lines = session.scalars(
        select(AmfiTerLine)
        .join(AmfiTerLink, AmfiTerLink.line_id == AmfiTerLine.id)
        .where(AmfiTerLink.scheme_id == scheme_id)
        .order_by(AmfiTerLine.id)
    ).all()
    rows = session.execute(
        select(AmfiTer, AmfiTerLine.nsdl_code, RawArtifact)
        .join(AmfiTerLine, AmfiTerLine.id == AmfiTer.line_id)
        .join(AmfiTerLink, AmfiTerLink.line_id == AmfiTer.line_id)
        .join(RawArtifact, RawArtifact.id == AmfiTer.raw_artifact_id)
        .where(AmfiTerLink.scheme_id == scheme_id)
        .order_by(AmfiTer.month.desc(), AmfiTer.ter_date.desc(), AmfiTer.line_id.desc())
    ).all()
    return (
        [TerLine(line.nsdl_code, line.name, line.category) for line in lines],
        [
            TerMonth(
                month=ter.month,
                ter_date=ter.ter_date,
                nsdl_code=code,
                regular_base=ter.regular_base,
                regular_total=ter.regular_total,
                direct_base=ter.direct_base,
                direct_total=ter.direct_total,
                components=ter.components,
                artifact=artifact,
            )
            for ter, code, artifact in rows
        ],
    )


@dataclass(frozen=True)
class SchemeState:
    tax_class: SchemeTaxClass | None
    derived_class: SchemeTaxClass | None
    overridden: bool
    latest_nav_date: date | None
    newest_nav_date: date | None
    live: bool
    pays_out: bool
    peer_category: str | None


def scheme_state(session: Session, scheme: Scheme) -> SchemeState:
    classification = session.get(SchemeTaxClassification, scheme.id)
    latest = session.scalar(
        select(func.max(NavSnapshot.nav_date)).where(NavSnapshot.scheme_id == scheme.id)
    )
    newest = newest_nav_date(session)
    return SchemeState(
        tax_class=(classification.override_class or classification.derived_class)
        if classification
        else None,
        derived_class=classification.derived_class if classification else None,
        overridden=bool(classification and classification.override_class),
        latest_nav_date=latest,
        newest_nav_date=newest,
        live=latest is not None and newest is not None and latest >= stopped_before(newest),
        pays_out=pays_out(scheme.option),
        peer_category=peer_category(scheme.category),
    )


def nav_points(session: Session, scheme_id: int) -> list[tuple[date, Decimal]]:
    return [
        (day, nav)
        for day, nav in session.execute(
            select(NavSnapshot.nav_date, NavSnapshot.nav)
            .where(NavSnapshot.scheme_id == scheme_id)
            .order_by(NavSnapshot.nav_date)
        )
    ]


def snapshots(session: Session, scheme_id: int) -> list[FundMetricSnapshot]:
    return list(
        session.scalars(
            select(FundMetricSnapshot)
            .where(FundMetricSnapshot.scheme_id == scheme_id)
            .order_by(FundMetricSnapshot.horizon_years)
        )
    )


def peers(session: Session, scheme: Scheme, horizon: int) -> int:
    """Schemes in the scheme's peer category and plan with windows that set the medians."""
    key = peer_category(scheme.category)
    if key is None:
        return 0
    texts = raw_categories(session.scalars(select(Scheme.category).distinct())).get(key, [])
    plan = Scheme.plan.is_(None) if scheme.plan is None else Scheme.plan == scheme.plan
    options = session.scalars(
        select(Scheme.option)
        .join(FundMetricSnapshot, FundMetricSnapshot.scheme_id == Scheme.id)
        .where(
            Scheme.category.in_(texts),
            plan,
            FundMetricSnapshot.horizon_years == horizon,
            FundMetricSnapshot.window_count > 0,
        )
    )
    return sum(1 for option in options if not pays_out(option))


def computed_at(rows: Sequence[FundMetricSnapshot]) -> datetime | None:
    return max((row.computed_at for row in rows), default=None)
