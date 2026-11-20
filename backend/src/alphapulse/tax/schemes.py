"""The tax class of each AMFI scheme, worked out from its SEBI category and never from its name,
with Kushagra's override.

AMFI's file states a category such as `Equity Scheme - Large Cap Fund`: a group, a hyphen, a
sub-category. Equity schemes, ELSS, arbitrage funds and equity index funds and ETFs are
equity-oriented; debt schemes, gilt funds and debt index funds and ETFs are specified debt
funds. Hybrids, gold and silver, fund-of-funds, overseas funds, solution-oriented and life-cycle
funds, other ETFs and AMFI's older unsplit categories (`Income`, `Growth`, `Other Scheme -
Index Funds`) need review, because the category does not settle their equity share.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.lots.periods import ELSS_LOCK_MONTHS
from alphapulse.models import AuditLog, Scheme, SchemeTaxClassification
from alphapulse.models.enums import SchemeTaxClass

EQUITY = SchemeTaxClass.EQUITY_ORIENTED_FUND
DEBT = SchemeTaxClass.SPECIFIED_DEBT_FUND
REVIEW = SchemeTaxClass.NEEDS_REVIEW

EQUITY_GROUPS = frozenset({"Equity Scheme", "Equity Schemes"})
DEBT_GROUPS = frozenset({"Debt Scheme", "Income/Debt Oriented Schemes"})
HYBRID_GROUPS = frozenset({"Hybrid Scheme", "Hybrid Schemes"})
EXACT = {
    "ELSS": (EQUITY, "ELSS is an equity scheme."),
    "Gilt": (DEBT, "A gilt fund is a debt scheme."),
    "Index Funds - Equity Funds": (EQUITY, "An index fund tracking equity."),
    "Exchange Traded Funds (ETFs) - Equity ETF": (EQUITY, "An ETF tracking equity."),
    "Index Funds - Debt Funds": (DEBT, "An index fund tracking debt."),
    "Exchange Traded Funds (ETFs) - Debt ETF": (DEBT, "An ETF tracking debt."),
}
REVIEW_REASONS = (
    ("Gold", "Gold: the plan leaves gold to review."),
    ("Silver", "Silver: the plan leaves silver with gold, to review."),
    ("overseas", "Invests overseas, so not in domestic equity: to review."),
    ("Overseas", "Invests overseas, so not in domestic equity: to review."),
    ("Fund of Funds", "A fund of funds: its class depends on the funds it holds."),
    ("FoF", "A fund of funds: its class depends on the funds it holds."),
    ("Hybrid", "A hybrid: its class depends on its equity share."),
    ("Solution Oriented", "Solution-oriented: may hold equity, debt or both."),
    ("Children", "Solution-oriented: may hold equity, debt or both."),
    ("Life Cycle", "A life-cycle fund: its mix of equity and debt changes over time."),
    ("Other ETF", "Another kind of ETF: the category does not say what it tracks."),
    ("Index Funds", "An index fund of AMFI's older category: may track equity or debt."),
)


@dataclass(frozen=True)
class Classification:
    tax_class: SchemeTaxClass
    reason: str
    lock_in_months: int | None


def classify(category: str | None) -> Classification:
    """The tax class a SEBI category gives. Never reads the scheme's name."""
    text = (category or "").strip()
    if not text:
        return Classification(REVIEW, "AMFI gives no category.", None)
    group, _, sub = (part.strip() for part in text.partition(" - "))
    lock_in = ELSS_LOCK_MONTHS if "ELSS" in text else None
    if text in EXACT:
        tax_class, reason = EXACT[text]
        return Classification(tax_class, reason, lock_in)
    if group in EQUITY_GROUPS:
        return Classification(EQUITY, "An equity scheme.", lock_in)
    if group in DEBT_GROUPS:
        return Classification(DEBT, "A debt scheme.", None)
    if group in HYBRID_GROUPS and sub.startswith("Arbitrage"):
        return Classification(EQUITY, "An arbitrage fund.", None)
    for marker, reason in REVIEW_REASONS:
        if marker in text:
            return Classification(REVIEW, reason, None)
    if text in ("Income", "Growth"):
        return Classification(
            REVIEW, "AMFI's older category, which mixes equity, debt and hybrid schemes.", None
        )
    return Classification(REVIEW, "The category is not one the mapping knows.", None)


def classify_schemes(session: Session, *, now: datetime) -> int:
    """Store each scheme's class from its current category, in the caller's transaction, and
    return the rows changed. A scheme whose category gives the same class again is unchanged.
    An override stays as Kushagra set it.
    """
    stored = {
        row.scheme_id: (row.derived_class, row.basis, row.derived_reason, row.lock_in_months)
        for row in session.scalars(select(SchemeTaxClassification))
    }
    rows = []
    for scheme_id, category in session.execute(select(Scheme.id, Scheme.category)):
        found = classify(category)
        basis = (category or "").strip()
        values = (found.tax_class, basis, found.reason, found.lock_in_months)
        if stored.get(scheme_id) == values:
            continue
        rows.append(
            {
                "scheme_id": scheme_id,
                "derived_class": found.tax_class,
                "basis": basis,
                "derived_reason": found.reason,
                "lock_in_months": found.lock_in_months,
                "classified_at": now,
            }
        )
    for start in range(0, len(rows), 1000):
        statement = insert(SchemeTaxClassification).values(rows[start : start + 1000])
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[SchemeTaxClassification.scheme_id],
                set_={
                    name: statement.excluded[name]
                    for name in ("derived_class", "basis", "derived_reason", "lock_in_months")
                }
                | {"classified_at": statement.excluded.classified_at},
            )
        )
    return len(rows)


class SchemeNotFoundError(LookupError):
    pass


class SchemeNotClassifiedError(LookupError):
    pass


class InvalidOverrideError(ValueError):
    pass


@dataclass(frozen=True)
class SchemeClass:
    amfi_code: int
    name: str
    amc: str
    plan: str | None
    option: str | None
    basis: str
    derived_class: SchemeTaxClass
    derived_reason: str
    lock_in_months: int | None
    override_class: SchemeTaxClass | None
    override_reason: str | None
    overridden_at: datetime | None

    @property
    def tax_class(self) -> SchemeTaxClass:
        return self.override_class or self.derived_class


def class_counts(session: Session) -> tuple[Counter[SchemeTaxClass], int]:
    """Schemes per effective class, and how many schemes have no class stored yet."""
    effective = func.coalesce(
        SchemeTaxClassification.override_class, SchemeTaxClassification.derived_class
    )
    counts: Counter[SchemeTaxClass] = Counter()
    for tax_class, count in session.execute(select(effective, func.count()).group_by(effective)):
        counts[SchemeTaxClass(tax_class)] = count
    unclassified = session.scalar(
        select(func.count())
        .select_from(Scheme)
        .outerjoin(SchemeTaxClassification, SchemeTaxClassification.scheme_id == Scheme.id)
        .where(SchemeTaxClassification.scheme_id.is_(None))
    )
    return counts, unclassified or 0


def _of(scheme: Scheme, row: SchemeTaxClassification) -> SchemeClass:
    return SchemeClass(
        amfi_code=scheme.amfi_code,
        name=scheme.name,
        amc=scheme.amc,
        plan=scheme.plan.value if scheme.plan else None,
        option=scheme.option,
        basis=row.basis,
        derived_class=row.derived_class,
        derived_reason=row.derived_reason,
        lock_in_months=row.lock_in_months,
        override_class=row.override_class,
        override_reason=row.override_reason,
        overridden_at=row.overridden_at,
    )


def list_schemes(
    session: Session,
    *,
    tax_class: SchemeTaxClass | None,
    overridden: bool | None,
    after_code: int | None,
    limit: int,
) -> list[SchemeClass]:
    """Classified schemes by AMFI code, filtered by effective class, at most `limit`."""
    statement = select(Scheme, SchemeTaxClassification).join(
        SchemeTaxClassification, SchemeTaxClassification.scheme_id == Scheme.id
    )
    if tax_class is not None:
        statement = statement.where(
            or_(
                SchemeTaxClassification.override_class == tax_class,
                (SchemeTaxClassification.override_class.is_(None))
                & (SchemeTaxClassification.derived_class == tax_class),
            )
        )
    if overridden is not None:
        statement = statement.where(
            SchemeTaxClassification.override_class.is_not(None)
            if overridden
            else SchemeTaxClassification.override_class.is_(None)
        )
    if after_code is not None:
        statement = statement.where(Scheme.amfi_code > after_code)
    rows = session.execute(statement.order_by(Scheme.amfi_code).limit(limit))
    return [_of(scheme, row) for scheme, row in rows]


def _classified(session: Session, amfi_code: int) -> tuple[Scheme, SchemeTaxClassification]:
    scheme = session.scalar(select(Scheme).where(Scheme.amfi_code == amfi_code))
    if scheme is None:
        raise SchemeNotFoundError(f"no scheme with AMFI code {amfi_code}")
    row = session.get(SchemeTaxClassification, scheme.id, with_for_update=True)
    if row is None:
        raise SchemeNotClassifiedError(
            f"scheme {amfi_code} has no tax class yet; the next amfi_nav run classifies it"
        )
    return scheme, row


def scheme_class(session: Session, amfi_code: int) -> SchemeClass:
    return _of(*_classified(session, amfi_code))


def _audit_state(row: SchemeTaxClassification) -> dict[str, object]:
    return {
        "derived_class": row.derived_class.value,
        "basis": row.basis,
        "override_class": row.override_class.value if row.override_class else None,
        "override_reason": row.override_reason,
    }


def set_override(
    session: Session,
    amfi_code: int,
    tax_class: SchemeTaxClass,
    reason: str,
    *,
    now: datetime,
) -> SchemeClass:
    """Override a scheme's class with a reason, audited. The same class and reason again
    change nothing.
    """
    reason = reason.strip()
    if tax_class is REVIEW:
        raise InvalidOverrideError("an override sets a class; needs_review is not one")
    if not reason:
        raise InvalidOverrideError("an override needs a reason")
    if len(reason) > 500:
        raise InvalidOverrideError("the reason must be at most 500 characters")
    scheme, row = _classified(session, amfi_code)
    if row.override_class is tax_class and row.override_reason == reason:
        return _of(scheme, row)
    before = _audit_state(row)
    row.override_class = tax_class
    row.override_reason = reason
    row.overridden_at = now
    _audit(session, now, "set_scheme_tax_class", amfi_code, before, _audit_state(row))
    session.flush()
    return _of(scheme, row)


def clear_override(session: Session, amfi_code: int, *, now: datetime) -> SchemeClass:
    """Remove a scheme's override, audited, so its category decides again."""
    scheme, row = _classified(session, amfi_code)
    if row.override_class is None:
        return _of(scheme, row)
    before = _audit_state(row)
    row.override_class = None
    row.override_reason = None
    row.overridden_at = None
    _audit(session, now, "clear_scheme_tax_class", amfi_code, before, _audit_state(row))
    session.flush()
    return _of(scheme, row)


def _audit(
    session: Session,
    now: datetime,
    action: str,
    amfi_code: int,
    before: dict[str, object],
    after: dict[str, object],
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="scheme_tax_class",
            entity_id=str(amfi_code),
            before=before,
            after=after,
        )
    )
