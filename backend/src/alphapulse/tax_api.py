"""Tax rules, the tax profile and scheme tax classes, as Settings shows them."""

from dataclasses import asdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, PlainSerializer

from alphapulse.http_body import problems
from alphapulse.models.enums import (
    SchemeTaxClass,
    TaxAssetClass,
    TaxRateKind,
    TaxRegime,
    TaxResidency,
    TaxRuleStatus,
    TaxTerm,
)
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.tax import profile as tax_profile
from alphapulse.tax import rules as tax_rules
from alphapulse.tax import schemes as tax_schemes
from alphapulse.tax.profile import InvalidProfileError, TaxProfile
from alphapulse.tax.schemes import (
    InvalidOverrideError,
    SchemeClass,
    SchemeNotClassifiedError,
    SchemeNotFoundError,
)

router = APIRouter(prefix="/api/tax", tags=["tax"])
# His slab rate, realised gains and carried losses, which api.py puts behind the portfolio lock.
profile_router = APIRouter(prefix="/api/tax", tags=["tax"])

_CENT = Decimal("0.01")
# A percent or an amount as written, without trailing zeros: 12.5, 125000.
Exact = Annotated[Decimal, PlainSerializer(lambda value: f"{value.normalize():f}", return_type=str)]
Rupees = Annotated[
    Decimal, PlainSerializer(lambda value: f"{value.quantize(_CENT):f}", return_type=str)
]


class SourceOut(BaseModel):
    url: str
    passage: str = Field(description="Verbatim from the page; text in square brackets is ours.")


class TaxRuleOut(BaseModel):
    code: str
    asset_class: TaxAssetClass
    term: TaxTerm | None = Field(description="Null on a rule under review that is not settled.")
    long_term_after_months: int | None = Field(
        description="Held for more than this many calendar months is long-term; null is never."
    )
    rate_kind: TaxRateKind | None
    rate_percent: Exact | None
    indexation: bool
    exemption: Rupees | None = Field(description="Rupees a financial year, across the section.")
    transfer_from: date | None = Field(description="Transfers on or after this date.")
    transfer_before: date | None = Field(description="Transfers before this date.")
    acquired_from: date | None
    acquired_before: date | None
    section: str
    note: str | None
    sources: list[SourceOut]
    status: TaxRuleStatus
    verified_on: date | None
    review_reason: str | None
    recheck_due_since: date | None = Field(
        description="The yearly re-check fell due on this date and has not been done."
    )

    @classmethod
    def of(cls, rule: tax_rules.Rule) -> Self:
        return cls(
            code=rule.code,
            asset_class=rule.asset_class,
            term=rule.term,
            long_term_after_months=rule.long_term_after_months,
            rate_kind=rule.rate_kind,
            rate_percent=rule.rate_percent,
            indexation=rule.indexation,
            exemption=rule.exemption,
            transfer_from=rule.transfer_from,
            transfer_before=rule.transfer_before,
            acquired_from=rule.acquired_from,
            acquired_before=rule.acquired_before,
            section=rule.section,
            note=rule.note,
            sources=[SourceOut(url=item.url, passage=item.passage) for item in rule.sources],
            status=rule.status,
            verified_on=rule.verified_on,
            review_reason=rule.review_reason,
            recheck_due_since=rule.recheck_due_since,
        )


class TaxRulesOut(BaseModel):
    rules: list[TaxRuleOut] = Field(description="By asset class, then code.")
    seeded: int = Field(description="How many rules the code seeds; rules is empty until seeded.")


class TaxProfileFields(BaseModel):
    residency: TaxResidency
    regime: TaxRegime
    financial_year: int = Field(
        description="The first year of the financial year: 2026 is FY 2026-27."
    )


class TaxProfileIn(TaxProfileFields):
    slab_percent: str = Field(description="Percent, 0 to 100, at most 2 decimal places.")
    surcharge_percent: str
    cess_percent: str
    realised_stcg_equity: str = Field(
        description="Rupees, at most 2 decimal places. A net loss is negative."
    )
    realised_ltcg_equity: str
    realised_stcg_slab: str
    realised_ltcg_other: str
    short_term_loss_carried: str = Field(description="Rupees, not negative.")
    long_term_loss_carried: str


class TaxProfileOut(TaxProfileFields):
    slab_percent: Exact
    surcharge_percent: Exact
    cess_percent: Exact
    realised_stcg_equity: Rupees = Field(description="Short-term gains taxed at the 111A rate.")
    realised_ltcg_equity: Rupees = Field(description="Long-term gains under 112A.")
    realised_stcg_slab: Rupees = Field(description="Short-term gains taxed at slab rates.")
    realised_ltcg_other: Rupees = Field(description="Long-term gains under 112.")
    short_term_loss_carried: Rupees
    long_term_loss_carried: Rupees
    updated_at: IstDatetime


def _profile_out(db: Db) -> TaxProfileOut:
    profile, updated_at = tax_profile.tax_profile(db)
    return TaxProfileOut(**asdict(profile), updated_at=updated_at)


class SchemeClassOut(BaseModel):
    amfi_code: int
    name: str
    amc: str
    plan: str | None
    option: str | None
    basis: str = Field(description="The SEBI category text the class was worked out from.")
    derived_class: SchemeTaxClass
    derived_reason: str
    lock_in_months: int | None = Field(
        description="ELSS: months after allotment before redemption."
    )
    override_class: SchemeTaxClass | None
    override_reason: str | None
    overridden_at: IstDatetime | None
    tax_class: SchemeTaxClass = Field(description="The override when set, else the derived class.")

    @classmethod
    def of(cls, scheme: SchemeClass) -> Self:
        return cls(
            amfi_code=scheme.amfi_code,
            name=scheme.name,
            amc=scheme.amc,
            plan=scheme.plan,
            option=scheme.option,
            basis=scheme.basis,
            derived_class=scheme.derived_class,
            derived_reason=scheme.derived_reason,
            lock_in_months=scheme.lock_in_months,
            override_class=scheme.override_class,
            override_reason=scheme.override_reason,
            overridden_at=scheme.overridden_at,
            tax_class=scheme.tax_class,
        )


class ClassCountOut(BaseModel):
    tax_class: SchemeTaxClass
    count: int


class SchemeClassPage(BaseModel):
    counts: list[ClassCountOut] = Field(description="Every class, in order, by effective class.")
    unclassified: int = Field(description="Schemes the next amfi_nav run will classify.")
    schemes: list[SchemeClassOut]
    next_after: int | None = Field(description="Pass as `after` for the next page.")


class SchemeOverrideIn(BaseModel):
    tax_class: Literal[
        SchemeTaxClass.EQUITY_ORIENTED_FUND,
        SchemeTaxClass.SPECIFIED_DEBT_FUND,
        SchemeTaxClass.OTHER_FUND_LISTED,
        SchemeTaxClass.OTHER_FUND_UNLISTED,
        SchemeTaxClass.GOLD_SILVER_ETF,
    ]
    reason: str = Field(description="Why, in at most 500 characters.")


@router.get("/rules")
def list_tax_rules(db: Db) -> TaxRulesOut:
    """Every capital-gains rule with its section, rate, holding period, dates and source."""
    return TaxRulesOut(
        rules=[TaxRuleOut.of(rule) for rule in tax_rules.stored_rules(db)],
        seeded=len(tax_rules.SEEDED_RULES),
    )


@profile_router.get("/profile")
def get_tax_profile(db: Db) -> TaxProfileOut:
    return _profile_out(db)


@profile_router.put("/profile", responses=problems(422))
def set_tax_profile(body: TaxProfileIn, db: Db, now: Now) -> TaxProfileOut:
    """Replace the tax profile, audited. The same values again change nothing."""
    try:
        profile = TaxProfile.parse(body.model_dump())
    except InvalidProfileError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    tax_profile.set_tax_profile(db, profile, now=now)
    db.commit()
    return _profile_out(db)


@router.get("/schemes")
def list_scheme_classes(
    db: Db,
    tax_class: Annotated[
        SchemeTaxClass | None, Query(alias="class", description="Only this effective class.")
    ] = None,
    overridden: Annotated[bool | None, Query(description="Only overridden, or only not.")] = None,
    after: Annotated[int | None, Query(description="Only AMFI codes above this.")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> SchemeClassPage:
    """Schemes with their tax class by AMFI code, and the count in each class."""
    counts, unclassified = tax_schemes.class_counts(db)
    page = tax_schemes.list_schemes(
        db, tax_class=tax_class, overridden=overridden, after_code=after, limit=limit + 1
    )
    return SchemeClassPage(
        counts=[ClassCountOut(tax_class=klass, count=counts[klass]) for klass in SchemeTaxClass],
        unclassified=unclassified,
        schemes=[SchemeClassOut.of(scheme) for scheme in page[:limit]],
        next_after=page[limit - 1].amfi_code if len(page) > limit else None,
    )


def _refuse(error: Exception) -> HTTPException:
    if isinstance(error, SchemeNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(error))
    if isinstance(error, SchemeNotClassifiedError):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error))


@router.put("/schemes/{amfi_code}/class", responses=problems(404, 409, 422))
def override_scheme_class(
    amfi_code: int, body: SchemeOverrideIn, db: Db, now: Now
) -> SchemeClassOut:
    """Set a scheme's tax class by hand with a reason, audited. The same class and reason again
    change nothing.
    """
    try:
        scheme = tax_schemes.set_override(db, amfi_code, body.tax_class, body.reason, now=now)
    except (SchemeNotFoundError, SchemeNotClassifiedError, InvalidOverrideError) as error:
        raise _refuse(error) from None
    db.commit()
    return SchemeClassOut.of(scheme)


@router.delete("/schemes/{amfi_code}/class", responses=problems(404, 409))
def clear_scheme_class(amfi_code: int, db: Db, now: Now) -> SchemeClassOut:
    """Remove a scheme's override, audited, so its category decides its class again."""
    try:
        scheme = tax_schemes.clear_override(db, amfi_code, now=now)
    except (SchemeNotFoundError, SchemeNotClassifiedError) as error:
        raise _refuse(error) from None
    db.commit()
    return SchemeClassOut.of(scheme)
