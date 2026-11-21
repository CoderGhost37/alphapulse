"""The tax class of each AMFI scheme, worked out from its SEBI category and never from its name,
with Kushagra's override.

AMFI's NAV file states a category such as `Equity Scheme - Large Cap Fund`: a group, a hyphen,
a sub-category, from SEBI's categorisation (Master Circular for Mutual Funds, section 2.6). A
class derived from a category that settles it counts without an override: equity schemes and
ELSS, equity index funds and ETFs are equity-oriented (SEBI's equity categories hold at least
65% in equity), debt schemes, gilt funds and debt index funds and ETFs are specified debt funds,
and gold and silver ETFs are their own class. Hybrids (arbitrage funds too), fund-of-funds
(domestic and overseas, gold ones included), overseas ETFs, solution-oriented and life-cycle
funds, other ETFs and AMFI's older unsplit categories (`Income`, `Growth`, `Other Scheme - Index
Funds`) need review, because the category does not settle their share in domestic equity.

A few schemes sit in an equity category but invest abroad, so they are not equity-oriented.
The name is never read, so they are `DECIDED` by AMFI code: each gets an override once, with
the decision as its reason, audited, and Kushagra can change or clear it in Settings.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.lots.periods import ELSS_LOCK_MONTHS
from alphapulse.models import AuditLog, Scheme, SchemeTaxClassification
from alphapulse.models.enums import SchemeTaxClass

EQUITY = SchemeTaxClass.EQUITY_ORIENTED_FUND
DEBT = SchemeTaxClass.SPECIFIED_DEBT_FUND
GOLD_SILVER = SchemeTaxClass.GOLD_SILVER_ETF
LISTED = SchemeTaxClass.OTHER_FUND_LISTED
UNLISTED = SchemeTaxClass.OTHER_FUND_UNLISTED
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
    "Exchange Traded Funds (ETFs) - Gold ETF": (GOLD_SILVER, "A gold ETF."),
    "Other Scheme - Gold ETF": (GOLD_SILVER, "A gold ETF."),
    "Exchange Traded Funds (ETFs) - Silver ETF": (GOLD_SILVER, "A silver ETF."),
}
REVIEW_REASONS = (
    (
        "Gold",
        "A gold fund that is not an ETF: its units are unlisted, so set it to other fund, "
        "unlisted, once its holdings are known.",
    ),
    (
        "Silver",
        "A silver fund that is not an ETF: its units are unlisted, so set it to other fund, "
        "unlisted, once its holdings are known.",
    ),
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


DECIDED_ON = date(2026, 11, 21)
DECIDER = "coordinator"
DECIDE_ACTION = "decide_scheme_tax_class"
ABROAD = (
    "Decided on 21 Nov 2026 by the coordinator under Kushagra's delegation: the scheme invests "
    "abroad, so it is not equity-oriented, which needs at least 65% of its proceeds in equity "
    "shares of domestic listed companies (section 198(8) of the Income-tax Act, 2025)."
)
DECIDED: dict[int, tuple[SchemeTaxClass, str]] = {
    **dict.fromkeys(
        (
            # Aditya Birla Sun Life International Equity Fund
            106872, 106873, 119516, 119517,
            # ICICI Prudential US Bluechip Equity Fund
            117619, 117620, 120185, 120186,
            # Nippon India Japan Equity Fund
            130858, 130859, 130860, 130861, 130863, 130864,
            # Nippon India Taiwan Equity Fund
            149325, 149327, 149328, 149329,
            # Nippon India US Equity Opportunities Fund
            134922, 134923, 134924, 134925,
        ),
        (UNLISTED, f"{ABROAD} An open-ended scheme, so its units are unlisted."),
    ),
    # Mirae Asset S&P 500 Top 50 ETF
    149169: (LISTED, f"{ABROAD} An ETF, so its units are listed."),
    **dict.fromkeys(
        # Franklin Asian Equity Fund
        (106978, 106979, 118558, 118559),
        (
            UNLISTED,
            f"{ABROAD} Its factsheet of 30 Sep 2026 benchmarks it 75% to MSCI Asia (Ex-Japan) "
            "and 25% to the Nifty 500. An open-ended scheme, so its units are unlisted.",
        ),
    ),
}  # fmt: skip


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
        return Classification(
            REVIEW,
            "An arbitrage fund, a hybrid category: equity-oriented only with at least 65% of its "
            "proceeds in domestic listed equity shares, which the category does not state.",
            None,
        )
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
    return len(rows) + apply_decisions(session, now=now)


def apply_decisions(session: Session, *, now: datetime) -> int:
    """Set each `DECIDED` class as the scheme's override, once per scheme, audited, and return
    the overrides set. A scheme Kushagra had already overridden keeps his class; the decision
    is still audited, so it is never applied later, after he changes or clears an override.
    """
    decided_before = set(
        session.scalars(
            select(AuditLog.entity_id).where(
                AuditLog.action == DECIDE_ACTION, AuditLog.entity_type == "scheme_tax_class"
            )
        )
    )
    pending = [code for code in DECIDED if str(code) not in decided_before]
    if not pending:
        return 0
    found = session.execute(
        select(Scheme.amfi_code, SchemeTaxClassification)
        .join(SchemeTaxClassification, SchemeTaxClassification.scheme_id == Scheme.id)
        .where(Scheme.amfi_code.in_(pending))
        .with_for_update(of=SchemeTaxClassification)
    )
    applied = 0
    for amfi_code, row in found:
        tax_class, reason = DECIDED[amfi_code]
        before = _audit_state(row)
        apply = row.override_class is None
        if apply:
            row.override_class = tax_class
            row.override_reason = reason
            row.overridden_at = now
            applied += 1
        session.add(
            AuditLog(
                occurred_at=now,
                actor=DECIDER,
                action=DECIDE_ACTION,
                entity_type="scheme_tax_class",
                entity_id=str(amfi_code),
                before=before,
                after=_audit_state(row)
                | {"decided_on": DECIDED_ON.isoformat(), "decided_class": tax_class.value}
                | {"applied": apply},
            )
        )
    session.flush()
    return applied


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
