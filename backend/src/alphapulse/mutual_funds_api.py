"""What the Mutual funds screen reads: the fund rule's shortlists for each goal, which name no
holding; and, behind the portfolio lock, his goals and a verdict on each fund he holds, with the
tax and exit load of acting now or waiting. Money, returns and TERs are strings. Nothing here
places an order.
"""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from alphapulse.cas.status import CasState
from alphapulse.funds.advice import read, rule
from alphapulse.funds.advice.rule import (
    BUCKET_ROLES,
    Fund,
    FundReason,
    FundVerdict,
    Listed,
    Part,
    Ranking,
    RoleList,
    TrackedIndex,
    WaitFor,
    WhenKind,
    Why,
)
from alphapulse.funds.categories import LABELS, SebiCategory
from alphapulse.http_body import problems
from alphapulse.models.enums import FundBucket, SchemePlan
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/mutual-funds", tags=["mutual funds"])
# His goals and holdings, which api.py puts behind the portfolio lock.
advice_router = APIRouter(prefix="/api/mutual-funds", tags=["mutual funds"])

PCT = Decimal("0.01")
MONEY = Decimal("0.01")
DecimalText = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=20, pattern=r"^\d+(\.\d+)?$")
]


def _pct(ratio: Decimal | None) -> str | None:
    """A return as a fraction, as percent to 2 places."""
    return None if ratio is None else str((ratio * 100).quantize(PCT))


def _ter(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(MONEY))


def _exact(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def _years(value: Decimal | None) -> str | None:
    return None if value is None else _exact(rule.shown_years(value))


class MfRuleOut(BaseModel):
    safe_months: int
    index_months: int
    active_months: int
    show: int
    index_ter_gap_pct: str
    equity_floor_years: str
    flat_months: int
    min_quartile_peers: int


class MfFundOut(BaseModel):
    amfi_code: int
    name: str
    amc: str
    category: SebiCategory | None
    category_label: str | None
    index: TrackedIndex | None


class MfListedOut(MfFundOut):
    ter_pct: str = Field(description="The direct plan's TER for the TER month, percent a year.")
    return_1y_pct: str | None
    cagr_3y_pct: str | None
    cagr_5y_pct: str | None
    worst_12_months_pct: str | None = Field(
        description="The lowest 12-month return over its unbroken run of month ends."
    )
    whole_months: int


class MfLeftOutOut(BaseModel):
    why: Why
    count: int
    withheld: bool = Field(description="Missing data, rather than a failed test.")


class MfRoleOut(BaseModel):
    key: str
    ranking: Ranking
    categories: list[SebiCategory]
    index: TrackedIndex | None
    months: int
    no_losing_month: bool
    ter_at_or_below_median: bool
    needs_equity_class: bool
    optional: bool
    candidates: int = Field(description="Live direct growth plans in its categories or index.")
    passed: int
    median_ter_pct: str | None
    funds: list[MfListedOut] = Field(description="The first `show` that passed, in order.")
    awaiting_tax_class: list[MfListedOut] = Field(
        description="The first `show` that pass every test but wait for his tax class."
    )
    left_out: list[MfLeftOutOut]


class MfPartOut(BaseModel):
    part: Part
    roles: list[MfRoleOut]


class MfBucketOut(BaseModel):
    bucket: FundBucket
    default_horizon_years: str | None
    horizon_from: str | None
    horizon_below: str | None
    horizon_most: str | None = Field(description="The highest horizon, for a goal with no bound.")
    parts: list[MfPartOut]


class MfShortlistsOut(BaseModel):
    as_of: date = Field(description="The month end the NAV figures are measured to.")
    ter_month: date | None = Field(description="The month of AMFI's TER every fund is shown at.")
    rule: MfRuleOut
    buckets: list[MfBucketOut]


def _fund(fund: Fund) -> MfFundOut:
    return MfFundOut(
        amfi_code=fund.amfi_code,
        name=fund.name,
        amc=fund.amc,
        category=fund.category,
        category_label=LABELS[fund.category] if fund.category is not None else None,
        index=fund.index,
    )


def _listed(row: Listed) -> MfListedOut:
    return MfListedOut(
        **_fund(row.fund).model_dump(),
        ter_pct=_ter(row.ter_pct) or "0",
        return_1y_pct=_pct(row.return_1y),
        cagr_3y_pct=_pct(row.cagr_3y),
        cagr_5y_pct=_pct(row.cagr_5y),
        worst_12_months_pct=_pct(row.worst_12_months),
        whole_months=row.whole_months,
    )


def _role(found: RoleList) -> MfRoleOut:
    role = found.role
    return MfRoleOut(
        key=role.key,
        ranking=role.ranking,
        categories=sorted(role.categories),
        index=role.index,
        months=role.months,
        no_losing_month=role.no_losing_month,
        ter_at_or_below_median=role.ter_at_or_below_median,
        needs_equity_class=role.needs_equity_class,
        optional=role.optional,
        candidates=found.candidates,
        passed=len(found.passed),
        median_ter_pct=_ter(found.median_ter_pct),
        funds=[_listed(row) for row in found.shown],
        awaiting_tax_class=[_listed(row) for row in found.awaiting_tax_class[: rule.SHOW]],
        left_out=[
            MfLeftOutOut(why=why, count=found.left_out[why], withheld=why in rule.WITHHELD)
            for why in Why
            if found.left_out.get(why)
        ],
    )


def _rule_out() -> MfRuleOut:
    return MfRuleOut(
        safe_months=rule.SAFE_MONTHS,
        index_months=rule.INDEX_MONTHS,
        active_months=rule.ACTIVE_MONTHS,
        show=rule.SHOW,
        index_ter_gap_pct=_exact(rule.INDEX_TER_GAP_PCT) or "0",
        equity_floor_years=_exact(rule.EQUITY_FLOOR_YEARS) or "0",
        flat_months=rule.FLAT_MONTHS,
        min_quartile_peers=rule.MIN_QUARTILE_PEERS,
    )


def _buckets(lists: Mapping[str, RoleList]) -> list[MfBucketOut]:
    found = []
    for bucket, parts in BUCKET_ROLES.items():
        span = rule.HORIZON_RANGE.get(bucket)
        found.append(
            MfBucketOut(
                bucket=bucket,
                default_horizon_years=_exact(rule.DEFAULT_HORIZON_YEARS[bucket]),
                horizon_from=_exact(span[0]) if span else None,
                horizon_below=_exact(span[1]) if span else None,
                horizon_most=_exact(rule.MAX_HORIZON_YEARS) if span and span[1] is None else None,
                parts=[
                    MfPartOut(part=part, roles=[_role(lists[key]) for key in keys])
                    for part, keys in parts
                ],
            )
        )
    return found


@router.get("/shortlists")
def get_shortlists(db: Db, now: Now) -> MfShortlistsOut:
    """The fund rule's shortlist for each goal, worked out from the stored NAVs and TERs when
    read. It names no holding.
    """
    found = read.shortlists(db, now)
    return MfShortlistsOut(
        as_of=found.as_of,
        ter_month=found.ter_month,
        rule=_rule_out(),
        buckets=_buckets(found.lists),
    )


class MfGoalOut(BaseModel):
    bucket: FundBucket
    horizon_years: str | None = Field(description="None for the emergency goal.")
    horizon_assumed: bool = Field(description="The rule's default, since none is set.")
    horizon_set_on: date | None = Field(description="The day he set it; it counts down from then.")
    years_left: str | None = Field(description="The horizon less the years since it was set.")
    amount: str | None
    equity_band_low_pct: str | None = Field(
        description="The medium goal's equity share by years left: judgment."
    )
    equity_band_high_pct: str | None
    updated_at: IstDatetime | None


class MfGoalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    horizon_years: DecimalText | None = Field(default=None, description="Years, one place.")
    amount: DecimalText | None = Field(default=None, description="Rupees, two places.")


class MfBucketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bucket: FundBucket | None = Field(description="None goes back to the assumed goal.")


class MfCostOut(BaseModel):
    on: date
    units: str = Field(description="The units the figures sell.")
    locked_units: str = Field(description="Locked ELSS units left out of the sale.")
    tax: str | None = Field(description="What the sale adds to the year's tax, after set-off.")
    tax_gap: str | None = Field(description="Why the tax is not worked out.")
    load: str | None
    load_gap: str | None = Field(description="Why the exit load is not known.")
    profile_note: str | None = Field(description="Why the tax profile's figures are left out.")


class MfWhenOut(BaseModel):
    kind: WhenKind
    on: date | None = Field(
        description="The day the last units are sold, or for locked units the first day any can go."
    )
    wait_for: list[WaitFor] = Field(
        description="What makes the plan cost less than selling every unit today."
    )
    cost_of_staying: str | None = Field(
        description="The TER gap over the years left on today's value, against the tax now."
    )
    saving: str | None = Field(description="What the plan saves against selling all today.")


class MfLockOut(BaseModel):
    until: date
    units: str


class MfCasOut(BaseModel):
    state: CasState = Field(
        description="Reconciled, or why the latest CAS import left its units unconfirmed."
    )
    statement_date: date = Field(description="The last day of the latest imported statement.")
    reasons: list[str] = Field(description="Why the import blocked it, as the import said.")


class MfHoldingOut(BaseModel):
    account_id: int
    folio: str
    amc: str
    fund: MfFundOut
    plan: SchemePlan | None
    option: str | None
    ter_pct: str | None
    units: str
    nav: str | None
    nav_date: date | None
    value: str | None
    bucket: FundBucket
    bucket_assumed: bool = Field(description="Assumed from its category until he picks one.")
    years_left: str | None
    verdict: FundVerdict
    reason: FundReason
    also: list[FundReason] = Field(description="What else the verdict could not judge or says.")
    peer: MfFundOut | None = Field(
        description="The direct plan, the cheaper same-index fund or the fund it duplicates."
    )
    peer_ter_pct: str | None
    ter_gap_pct: str | None
    figures: dict[str, str] = Field(description="Returns as percent, counts as numbers.")
    when: MfWhenOut
    now: MfCostOut | None = Field(description="Selling every unit free to sell today.")
    legs: list[MfCostOut] = Field(
        description="The sales `when` plans, in date order, the oldest units first."
    )
    locks: list[MfLockOut] = Field(description="Locked ELSS units by the day they unlock.")
    gaps: list[str]
    cas: MfCasOut | None = Field(
        description="What the latest CAS import says of it; null when no statement touched it."
    )


class MfAdviceOut(BaseModel):
    today: date
    as_of: date
    ter_month: date | None
    goals: list[MfGoalOut]
    holdings: list[MfHoldingOut]
    cas_statement_date: date | None = Field(
        description="The last day of the latest imported CAS; null before the first import."
    )
    cas_sales_may_be_missing: bool = Field(
        description="The latest CAS blocked a scheme and reaches into this financial year, so "
        "its sales this year may be missing from the tax figures."
    )


def _goal(goal: read.Goal) -> MfGoalOut:
    band = goal.equity_band
    return MfGoalOut(
        bucket=goal.bucket,
        horizon_years=_exact(goal.horizon_years),
        horizon_assumed=goal.horizon_assumed,
        horizon_set_on=goal.horizon_set_on,
        years_left=_years(goal.years_left),
        amount=_money(goal.amount),
        equity_band_low_pct=_exact(band[0]) if band else None,
        equity_band_high_pct=_exact(band[1]) if band else None,
        updated_at=goal.updated_at,
    )


def _cost(cost: read.Cost | None) -> MfCostOut | None:
    if cost is None:
        return None
    return MfCostOut(
        on=cost.on,
        units=_exact(cost.units) or "0",
        locked_units=_exact(cost.locked_units) or "0",
        tax=_money(cost.tax),
        tax_gap=cost.tax_gap,
        load=_money(cost.load),
        load_gap=cost.load_gap,
        profile_note=cost.profile_note,
    )


_RETURN_FIGURES = frozenset({"cut_1y", "cut_3y", "return_1y", "return_3y", "peer_return_1y"})


def _figures(figures: Mapping[str, Decimal]) -> dict[str, str]:
    return {
        key: (_pct(value) if key in _RETURN_FIGURES else _exact(value)) or "0"
        for key, value in figures.items()
    }


def _holding(row: read.HeldAdvice) -> MfHoldingOut:
    judged = row.judged
    timing = row.when
    return MfHoldingOut(
        account_id=row.account.id,
        folio=row.account.number,
        amc=row.account.institution,
        fund=_fund(row.fund),
        plan=row.scheme.plan,
        option=row.scheme.option,
        ter_pct=_ter(row.fund.ter_pct),
        units=_exact(row.units) or "0",
        nav=_exact(row.nav),
        nav_date=row.nav_date,
        value=_money(row.value),
        bucket=row.bucket,
        bucket_assumed=row.bucket_assumed,
        years_left=_years(row.years_left),
        verdict=judged.verdict,
        reason=judged.reason,
        also=list(judged.also),
        peer=_fund(judged.peer) if judged.peer is not None else None,
        peer_ter_pct=_ter(judged.peer.ter_pct) if judged.peer is not None else None,
        ter_gap_pct=_ter(judged.ter_gap_pct),
        figures=_figures(judged.figures),
        when=MfWhenOut(
            kind=timing.kind,
            on=timing.on,
            wait_for=list(timing.wait_for),
            cost_of_staying=_money(timing.cost_of_staying),
            saving=_money(timing.saving),
        ),
        now=_cost(row.now),
        legs=[cost for leg in row.legs if (cost := _cost(leg)) is not None],
        locks=[MfLockOut(until=lock.until, units=_exact(lock.units) or "0") for lock in row.locks],
        gaps=list(row.gaps),
        cas=MfCasOut(
            state=row.cas.state,
            statement_date=row.cas.statement_date,
            reasons=list(row.cas.reasons),
        )
        if row.cas is not None
        else None,
    )


@advice_router.get("/advice")
def get_advice(db: Db, now: Now) -> MfAdviceOut:
    """His four goals and a verdict on each fund he holds in a folio, with its reason, when to
    act and the tax and exit load of acting now or waiting. Worked out when read, from one
    snapshot, so an import committed meanwhile cannot mix the statement it checks against with
    the lots it sizes.
    """
    db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    found = read.advice(db, now)
    return MfAdviceOut(
        today=found.today,
        as_of=found.as_of,
        ter_month=found.ter_month,
        goals=[_goal(found.goals[bucket]) for bucket in FundBucket],
        holdings=[_holding(row) for row in found.holdings],
        cas_statement_date=found.cas_statement_date,
        cas_sales_may_be_missing=found.cas_sales_may_be_missing,
    )


def _decimal(text: str | None, places: int, what: str) -> Decimal | None:
    if text is None:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{what} is not a number."
        ) from None
    if value != round(value, places):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{what} has at most {places} decimal places.",
        )
    return value


@advice_router.put("/goals/{bucket}", responses=problems(422))
def put_goal(bucket: FundBucket, body: MfGoalIn, db: Db, now: Now) -> MfGoalOut:
    """Set a goal's horizon and amount. An empty field takes the default again. A changed
    horizon counts down from today.
    """
    try:
        goal = read.set_goal(
            db,
            bucket,
            horizon_years=_decimal(body.horizon_years, 1, "The horizon"),
            amount=_decimal(body.amount, 2, "The amount"),
            now=now,
        )
    except read.GoalRefusedError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _goal(goal)


@advice_router.put(
    "/holdings/{account_id}/{amfi_code}/bucket",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=problems(404),
)
def put_bucket(account_id: int, amfi_code: int, body: MfBucketIn, db: Db, now: Now) -> Response:
    """Pick the goal a held fund serves, or None to go back to the one assumed from its
    category.
    """
    try:
        read.set_bucket(db, account_id, amfi_code, body.bucket, now=now)
    except read.HoldingNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
