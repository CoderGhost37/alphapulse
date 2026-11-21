"""The capital-gains rules as dated data, each with its official source, and the seed that
writes them to `tax_rule`.

Rates are never typed from memory. A rule is `verified` only when the passages it cites state
it; otherwise it is seeded as `needs_review` with the reason, and the sell preview refuses it.
The rules cover transfers from 1 April 2023, when section 50AA began; an earlier transfer has
no rule.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import AuditLog, TaxRule
from alphapulse.models.enums import TaxAssetClass, TaxRateKind, TaxRuleStatus, TaxTerm
from alphapulse.tax import sources as s
from alphapulse.tax.sources import Source

log = logging.getLogger(__name__)

COVERED_FROM = date(2023, 4, 1)
CHANGE_2024 = date(2024, 7, 23)
FY_2024_25 = date(2024, 4, 1)
FY_2025_26 = date(2025, 4, 1)
VERIFIED_ON = date(2026, 11, 20)
# The needs-review rules settled from the Acts as published in the Gazette.
REVIEWED_ON = date(2026, 11, 21)

ACTOR = "tax_rules_seed"
RECHECK_JOB = "tax_rules_recheck"


@dataclass(frozen=True)
class Rule:
    code: str
    asset_class: TaxAssetClass
    term: TaxTerm | None
    long_term_after_months: int | None
    rate_kind: TaxRateKind | None
    rate_percent: Decimal | None
    section: str
    sources: tuple[Source, ...]
    status: TaxRuleStatus
    verified_on: date | None = None
    review_reason: str | None = None
    indexation: bool = False
    exemption: Decimal | None = None
    transfer_from: date | None = None
    transfer_before: date | None = None
    acquired_from: date | None = None
    acquired_before: date | None = None
    note: str | None = None
    # Not seeded: the April job sets it on the stored row.
    recheck_due_since: date | None = field(default=None, compare=False)

    def covers(self, acquired_on: date, transferred_on: date) -> bool:
        return _within(transferred_on, self.transfer_from, self.transfer_before) and _within(
            acquired_on, self.acquired_from, self.acquired_before
        )


def _within(day: date, start: date | None, before: date | None) -> bool:
    return (start is None or day >= start) and (before is None or day < before)


SECTION_111A = "111A of the Income-tax Act, 1961; 196 of the Income-tax Act, 2025 from 1 Apr 2026"
SECTION_112A = "112A of the Income-tax Act, 1961; 198 of the Income-tax Act, 2025 from 1 Apr 2026"
SECTION_112 = "112 of the Income-tax Act, 1961; 197 of the Income-tax Act, 2025 from 1 Apr 2026"
SECTION_50AA = (
    "50AA of the Income-tax Act, 1961 (deemed short-term, slab rates); 76 of the Income-tax "
    "Act, 2025 from 1 Apr 2026"
)
SECTION_SLAB = "Slab rates (no special rate)"
NEW_ACT_NOTE = (
    "The 2025 Act's numbers come from the Finance Bill 2026 memorandum, which names sections "
    "196, 197 and 198 of that Act where its 1961 Act paragraph names sections 111A, 112 and 112A, "
    "and says no rate changes for the tax year 2026-27."
)
EXEMPTION_NOTE = "The exemption is a financial year's, across every gain taxed under this section."

# Rates unchanged under the Income-tax Act, 2025 from 1 Apr 2026, and its section numbers.
_CONTINUITY = (s.MEMO_NO_RATE_CHANGE, s.MEMO_SECTIONS, s.ACT_IN_FORCE)


def _equity_rules(asset_class: TaxAssetClass, prefix: str) -> list[Rule]:
    # The CBDT FAQs name listed equity and equity-oriented funds together, under 111A and 112A.
    fund = asset_class is TaxAssetClass.EQUITY_ORIENTED_FUND
    held = (s.AMFI_EQUITY_HOLDING,) if fund else (s.FAQ_HOLDING,)
    amfi_short = (s.AMFI_111A,) if fund else ()
    amfi_long = (s.AMFI_112A,) if fund else ()
    rule = partial(
        Rule,
        asset_class=asset_class,
        long_term_after_months=12,
        rate_kind=TaxRateKind.PERCENT,
        status=TaxRuleStatus.VERIFIED,
        verified_on=VERIFIED_ON,
    )
    return [
        rule(
            code=f"{prefix}.stcg.2023-04-01",
            term=TaxTerm.SHORT,
            rate_percent=Decimal("15"),
            section="111A of the Income-tax Act, 1961",
            transfer_from=COVERED_FROM,
            transfer_before=CHANGE_2024,
            sources=(s.FAQ_EQUITY_RATES, *amfi_short, *held, s.SPEC_ITD_EQUITY),
        ),
        rule(
            code=f"{prefix}.stcg.2024-07-23",
            term=TaxTerm.SHORT,
            rate_percent=Decimal("20"),
            section=SECTION_111A,
            transfer_from=CHANGE_2024,
            note=NEW_ACT_NOTE,
            sources=(
                s.FAQ_EQUITY_RATES,
                s.FAQ_IN_FORCE,
                *amfi_short,
                *held,
                s.SPEC_ITD_EQUITY,
                *_CONTINUITY,
            ),
        ),
        rule(
            code=f"{prefix}.ltcg.2023-04-01",
            term=TaxTerm.LONG,
            rate_percent=Decimal("10"),
            exemption=Decimal("100000"),
            section="112A of the Income-tax Act, 1961",
            transfer_from=COVERED_FROM,
            transfer_before=FY_2024_25,
            note=EXEMPTION_NOTE,
            sources=(s.FAQ_EQUITY_RATES, s.FAQ_EXEMPTION, *held, s.SPEC_ITD_EQUITY),
        ),
        rule(
            code=f"{prefix}.ltcg.2024-04-01",
            term=TaxTerm.LONG,
            rate_percent=Decimal("10"),
            exemption=Decimal("125000"),
            section="112A of the Income-tax Act, 1961",
            transfer_from=FY_2024_25,
            transfer_before=CHANGE_2024,
            note=f"{EXEMPTION_NOTE} The ₹1.25 lakh applies to all of FY 2024-25.",
            sources=(s.FAQ_EQUITY_RATES, s.FAQ_EXEMPTION, *amfi_long, *held, s.SPEC_ITD_EQUITY),
        ),
        rule(
            code=f"{prefix}.ltcg.2024-07-23",
            term=TaxTerm.LONG,
            rate_percent=Decimal("12.5"),
            exemption=Decimal("125000"),
            section=SECTION_112A,
            transfer_from=CHANGE_2024,
            note=f"{EXEMPTION_NOTE} {NEW_ACT_NOTE}",
            sources=(
                s.FAQ_EQUITY_RATES,
                s.FAQ_EXEMPTION,
                s.FAQ_IN_FORCE,
                *amfi_long,
                *held,
                s.SPEC_ITD_EQUITY,
                *_CONTINUITY,
            ),
        ),
    ]


OLD_DEFINITION_REASON = (
    "For a sale before 1 Apr 2025 of a unit bought from 1 Apr 2023, section 50AA's first "
    "definition decides: a fund with not more than 35% of its total proceeds in equity shares of "
    "domestic companies, by the annual average of daily closing figures, was specified, and its "
    "gain short-term at slab rates whatever the holding period; any other fund followed the "
    "other-fund periods and rates. Missing: that annual average for the scheme in the year of "
    "the sale, which no stored data gives. A sale from 1 Apr 2025 is not affected."
)
# Section 50AA reaches only units acquired from 1 Apr 2023, in its 2023, 2024 and 2025 texts.
OUTSIDE_50AA = (s.AMFI_50AA, s.ACT_2024_50AA, s.ACT_2025_76)
# A listed unit is a security, so 12 months from 23 Jul 2024; before, "(other than a unit)"
# kept every unit at 36 months.
LISTED_UNIT_HOLDING = (
    s.ACT_2024_HOLDING,
    s.MEMO_2024_HOLDING,
    s.SCRA_UNITS,
    s.ACT_2025_HOLDING,
    s.ACT_2025_SECURITY,
)
UNLISTED_DEBT_NOTE = (
    "For units of an open-ended debt scheme, which are not listed. A listed debt ETF unit bought "
    "before 1 Apr 2023 is long-term after 12 months from 23 Jul 2024; the two periods differ only "
    "for a unit bought from 23 Jul 2022 and sold before 1 Apr 2025."
)
GOLD_NOTE = (
    "For gold and silver ETF units, which SEBI requires to be listed and to hold at least 95% "
    "in the metal, so nearly nothing in equity or debt. A gold or silver fund of funds holds "
    "unlisted units: set its class to other fund, unlisted."
)


def _debt_rules() -> list[Rule]:
    klass = TaxAssetClass.SPECIFIED_DEBT_FUND
    older = partial(
        Rule,
        asset_class=klass,
        acquired_before=COVERED_FROM,
        status=TaxRuleStatus.VERIFIED,
        verified_on=REVIEWED_ON,
        note=UNLISTED_DEBT_NOTE,
    )
    return [
        Rule(
            code="specified_debt_fund.slab.2023-04-01",
            asset_class=klass,
            term=TaxTerm.SHORT,
            long_term_after_months=None,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_50AA,
            transfer_from=COVERED_FROM,
            acquired_from=COVERED_FROM,
            note="Short-term whatever the holding period. No indexation.",
            sources=(
                s.AMFI_50AA,
                s.AMFI_SPECIFIED_TABLE,
                s.AMFI_NEW_DEFINITION,
                s.BUDGET_DEBT_FUNDS,
                s.SPEC_ITD_SPECIFIED,
                s.ACT_2024_NEW_DEFINITION,
                s.ACT_2025_76,
                s.ACT_2025_SPECIFIED,
                s.MEMO_NO_RATE_CHANGE,
                s.ACT_IN_FORCE,
            ),
            status=TaxRuleStatus.VERIFIED,
            verified_on=REVIEWED_ON,
        ),
        older(
            code="specified_debt_fund.before-2023.stcg.2023-04-01",
            term=TaxTerm.SHORT,
            long_term_after_months=36,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_SLAB,
            transfer_from=COVERED_FROM,
            transfer_before=CHANGE_2024,
            sources=(*OUTSIDE_50AA, s.AMFI_OTHER_HOLDING, s.AMFI_OTHER_TABLE, s.ACT_2024_HOLDING),
        ),
        older(
            code="specified_debt_fund.before-2023.ltcg.2023-04-01",
            term=TaxTerm.LONG,
            long_term_after_months=36,
            rate_kind=TaxRateKind.PERCENT,
            rate_percent=Decimal("20"),
            indexation=True,
            section="112 of the Income-tax Act, 1961",
            transfer_from=COVERED_FROM,
            transfer_before=CHANGE_2024,
            sources=(
                *OUTSIDE_50AA,
                s.AMFI_OTHER_HOLDING,
                s.AMFI_112,
                s.FAQ_OTHER_LTCG,
                s.ACT_2024_HOLDING,
            ),
        ),
        older(
            code="specified_debt_fund.before-2023.stcg.2024-07-23",
            term=TaxTerm.SHORT,
            long_term_after_months=24,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_SLAB,
            transfer_from=CHANGE_2024,
            sources=(
                *OUTSIDE_50AA,
                s.AMFI_OTHER_HOLDING,
                s.AMFI_OTHER_TABLE,
                s.ACT_2024_HOLDING,
                s.MEMO_2024_HOLDING,
                s.ACT_2025_HOLDING,
                *_CONTINUITY,
            ),
        ),
        older(
            code="specified_debt_fund.before-2023.ltcg.2024-07-23",
            term=TaxTerm.LONG,
            long_term_after_months=24,
            rate_kind=TaxRateKind.PERCENT,
            rate_percent=Decimal("12.5"),
            section=SECTION_112,
            transfer_from=CHANGE_2024,
            sources=(
                *OUTSIDE_50AA,
                s.AMFI_OTHER_HOLDING,
                s.AMFI_112,
                s.FAQ_OTHER_LTCG,
                s.ACT_2024_HOLDING,
                s.MEMO_2024_HOLDING,
                s.ACT_2025_HOLDING,
                s.ACT_2025_197,
                *_CONTINUITY,
            ),
        ),
    ]


def _other_fund_rules(asset_class: TaxAssetClass, months_after_2024: int) -> list[Rule]:
    prefix = asset_class.value
    verified = partial(
        Rule, asset_class=asset_class, status=TaxRuleStatus.VERIFIED, verified_on=VERIFIED_ON
    )
    short_sources = (s.AMFI_OTHER_HOLDING, s.AMFI_OTHER_TABLE)
    long_sources = (s.AMFI_OTHER_HOLDING, s.AMFI_112, s.AMFI_OTHER_TABLE, s.FAQ_OTHER_LTCG)
    current = (s.AMFI_NEW_DEFINITION, *_CONTINUITY)
    return [
        verified(
            code=f"{prefix}.before-2023.stcg.2023-04-01",
            term=TaxTerm.SHORT,
            long_term_after_months=36,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_SLAB,
            transfer_from=COVERED_FROM,
            transfer_before=CHANGE_2024,
            acquired_before=COVERED_FROM,
            sources=short_sources,
        ),
        verified(
            code=f"{prefix}.before-2023.ltcg.2023-04-01",
            term=TaxTerm.LONG,
            long_term_after_months=36,
            rate_kind=TaxRateKind.PERCENT,
            rate_percent=Decimal("20"),
            indexation=True,
            section="112 of the Income-tax Act, 1961",
            transfer_from=COVERED_FROM,
            transfer_before=CHANGE_2024,
            acquired_before=COVERED_FROM,
            sources=long_sources,
        ),
        verified(
            code=f"{prefix}.before-2023.stcg.2024-07-23",
            term=TaxTerm.SHORT,
            long_term_after_months=months_after_2024,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_SLAB,
            transfer_from=CHANGE_2024,
            acquired_before=COVERED_FROM,
            sources=(*short_sources, *current),
        ),
        verified(
            code=f"{prefix}.before-2023.ltcg.2024-07-23",
            term=TaxTerm.LONG,
            long_term_after_months=months_after_2024,
            rate_kind=TaxRateKind.PERCENT,
            rate_percent=Decimal("12.5"),
            section=SECTION_112,
            transfer_from=CHANGE_2024,
            acquired_before=COVERED_FROM,
            note=NEW_ACT_NOTE,
            sources=(*long_sources, *current),
        ),
        Rule(
            code=f"{prefix}.from-2023.2023-04-01",
            asset_class=asset_class,
            term=None,
            long_term_after_months=None,
            rate_kind=None,
            rate_percent=None,
            section=f"{SECTION_50AA}, or {SECTION_112}",
            transfer_from=COVERED_FROM,
            transfer_before=FY_2025_26,
            acquired_from=COVERED_FROM,
            sources=(s.AMFI_OLD_DEFINITION, s.AMFI_50AA, s.AMFI_OTHER_HOLDING, s.MEMO_2024_GOLD),
            status=TaxRuleStatus.NEEDS_REVIEW,
            review_reason=OLD_DEFINITION_REASON,
        ),
        verified(
            code=f"{prefix}.from-2023.stcg.2025-04-01",
            term=TaxTerm.SHORT,
            long_term_after_months=months_after_2024,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_SLAB,
            transfer_from=FY_2025_26,
            acquired_from=COVERED_FROM,
            sources=(s.AMFI_NEW_DEFINITION, *short_sources, *_CONTINUITY),
        ),
        verified(
            code=f"{prefix}.from-2023.ltcg.2025-04-01",
            term=TaxTerm.LONG,
            long_term_after_months=months_after_2024,
            rate_kind=TaxRateKind.PERCENT,
            rate_percent=Decimal("12.5"),
            section=SECTION_112,
            transfer_from=FY_2025_26,
            acquired_from=COVERED_FROM,
            note=NEW_ACT_NOTE,
            sources=(s.AMFI_NEW_DEFINITION, *long_sources, *_CONTINUITY),
        ),
    ]


def _gold_silver_rules() -> list[Rule]:
    """Gold and silver ETF units, by when they were bought and sold. A unit bought from 1 Apr
    2023 and sold before 1 Apr 2025 was a specified fund's under section 50AA's first
    definition, since a gold or silver ETF holds next to no domestic equity. From FY 2025-26
    only a fund over 65% in debt is specified, so every unit follows the listed-unit rules.
    """
    klass = TaxAssetClass.GOLD_SILVER_ETF
    rule = partial(Rule, asset_class=klass, status=TaxRuleStatus.VERIFIED, verified_on=REVIEWED_ON)
    older = partial(rule, acquired_before=COVERED_FROM)
    newer = partial(rule, acquired_from=COVERED_FROM)
    sebi_now = (s.SEBI_2026_ALLOCATION, s.SEBI_2026_LISTED)
    sebi_then = (s.SEBI_2024_GOLD, s.SEBI_2024_SILVER)
    not_specified = (
        s.ACT_2024_NEW_DEFINITION,
        s.MEMO_2024_FROM_AY,
        s.MEMO_2024_GOLD,
        s.AMFI_NEW_DEFINITION,
        s.ACT_2025_SPECIFIED,
    )
    short_now = (*LISTED_UNIT_HOLDING, s.AMFI_OTHER_HOLDING, s.AMFI_OTHER_TABLE)
    long_now = (
        *LISTED_UNIT_HOLDING,
        s.AMFI_OTHER_HOLDING,
        s.AMFI_112,
        s.FAQ_OTHER_LTCG,
        s.ACT_2025_197,
    )
    return [
        older(
            code="gold_silver_etf.before-2023.stcg.2023-04-01",
            term=TaxTerm.SHORT,
            long_term_after_months=36,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_SLAB,
            transfer_from=COVERED_FROM,
            transfer_before=CHANGE_2024,
            note=GOLD_NOTE,
            sources=(
                *OUTSIDE_50AA,
                s.AMFI_OTHER_HOLDING,
                s.AMFI_OTHER_TABLE,
                s.ACT_2024_HOLDING,
                *sebi_then,
            ),
        ),
        older(
            code="gold_silver_etf.before-2023.ltcg.2023-04-01",
            term=TaxTerm.LONG,
            long_term_after_months=36,
            rate_kind=TaxRateKind.PERCENT,
            rate_percent=Decimal("20"),
            indexation=True,
            section="112 of the Income-tax Act, 1961",
            transfer_from=COVERED_FROM,
            transfer_before=CHANGE_2024,
            note=GOLD_NOTE,
            sources=(
                *OUTSIDE_50AA,
                s.AMFI_OTHER_HOLDING,
                s.AMFI_112,
                s.FAQ_OTHER_LTCG,
                s.ACT_2024_HOLDING,
                *sebi_then,
            ),
        ),
        older(
            code="gold_silver_etf.before-2023.stcg.2024-07-23",
            term=TaxTerm.SHORT,
            long_term_after_months=12,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_SLAB,
            transfer_from=CHANGE_2024,
            note=GOLD_NOTE,
            sources=(*OUTSIDE_50AA, *short_now, *sebi_now, *_CONTINUITY),
        ),
        older(
            code="gold_silver_etf.before-2023.ltcg.2024-07-23",
            term=TaxTerm.LONG,
            long_term_after_months=12,
            rate_kind=TaxRateKind.PERCENT,
            rate_percent=Decimal("12.5"),
            section=SECTION_112,
            transfer_from=CHANGE_2024,
            note=GOLD_NOTE,
            sources=(*OUTSIDE_50AA, *long_now, *sebi_now, *_CONTINUITY),
        ),
        newer(
            code="gold_silver_etf.from-2023.slab.2023-04-01",
            term=TaxTerm.SHORT,
            long_term_after_months=None,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_50AA,
            transfer_from=COVERED_FROM,
            transfer_before=FY_2025_26,
            note=f"Short-term whatever the holding period. No indexation. {GOLD_NOTE}",
            sources=(
                s.AMFI_50AA,
                s.AMFI_OLD_DEFINITION,
                s.AMFI_GOLD_SPECIFIED,
                s.MEMO_2024_GOLD,
                s.ACT_2024_50AA,
                *sebi_then,
                s.AMFI_SPECIFIED_TABLE,
            ),
        ),
        newer(
            code="gold_silver_etf.from-2023.stcg.2025-04-01",
            term=TaxTerm.SHORT,
            long_term_after_months=12,
            rate_kind=TaxRateKind.SLAB,
            rate_percent=None,
            section=SECTION_SLAB,
            transfer_from=FY_2025_26,
            note=GOLD_NOTE,
            sources=(*not_specified, *short_now, *sebi_now, *_CONTINUITY),
        ),
        newer(
            code="gold_silver_etf.from-2023.ltcg.2025-04-01",
            term=TaxTerm.LONG,
            long_term_after_months=12,
            rate_kind=TaxRateKind.PERCENT,
            rate_percent=Decimal("12.5"),
            section=SECTION_112,
            transfer_from=FY_2025_26,
            note=GOLD_NOTE,
            sources=(*not_specified, *long_now, *sebi_now, *_CONTINUITY),
        ),
    ]


SEEDED_RULES: tuple[Rule, ...] = (
    *_equity_rules(TaxAssetClass.LISTED_EQUITY_SHARE, "listed_equity_share"),
    *_equity_rules(TaxAssetClass.EQUITY_ORIENTED_FUND, "equity_oriented_fund"),
    *_debt_rules(),
    *_other_fund_rules(TaxAssetClass.OTHER_FUND_LISTED, 12),
    *_other_fund_rules(TaxAssetClass.OTHER_FUND_UNLISTED, 24),
    *_gold_silver_rules(),
)

_SEEDED_FIELDS = (
    "asset_class",
    "term",
    "long_term_after_months",
    "rate_kind",
    "rate_percent",
    "indexation",
    "exemption",
    "transfer_from",
    "transfer_before",
    "acquired_from",
    "acquired_before",
    "section",
    "note",
    "status",
    "verified_on",
    "review_reason",
)


def _values(rule: Rule) -> dict[str, Any]:
    values = {name: getattr(rule, name) for name in _SEEDED_FIELDS}
    values["sources"] = [{"url": source.url, "passage": source.passage} for source in rule.sources]
    return values


def _comparable(values: dict[str, Any]) -> dict[str, Any]:
    """Values as they read back from Postgres, so a reseed of the same rule compares equal."""
    out = dict(values)
    for name in ("rate_percent", "exemption"):
        if out[name] is not None:
            out[name] = Decimal(out[name]).normalize()
    return out


def _audit_value(values: dict[str, Any]) -> dict[str, Any]:
    return {
        name: (
            f"{value:f}"
            if isinstance(value, Decimal)
            else value.isoformat()
            if isinstance(value, date)
            else value
        )
        for name, value in values.items()
    }


def _stored_values(row: TaxRule) -> dict[str, Any]:
    values = {name: getattr(row, name) for name in _SEEDED_FIELDS}
    values["sources"] = row.sources
    return values


def sync_tax_rules(session: Session, *, now: datetime) -> int:
    """Write `SEEDED_RULES` to `tax_rule` in the caller's transaction and return the rows it
    changed. The same rules again change nothing. A rule whose seed is verified on or after the
    day its re-check fell due is no longer due. Every change is audited.
    """
    stored = {row.code: row for row in session.scalars(select(TaxRule))}
    changed = 0
    for rule in SEEDED_RULES:
        values = _values(rule)
        row = stored.pop(rule.code, None)
        if row is None:
            session.add(TaxRule(code=rule.code, updated_at=now, **values))
            _audit(session, now, "tax_rule.seed", rule.code, None, values)
            changed += 1
            continue
        before = _stored_values(row)
        rechecked = (
            row.recheck_due_since is not None
            and rule.verified_on is not None
            and rule.verified_on >= row.recheck_due_since
        )
        if _comparable(before) == _comparable(values) and not rechecked:
            continue
        for name, value in values.items():
            setattr(row, name, value)
        if rechecked:
            row.recheck_due_since = None
        row.updated_at = now
        _audit(session, now, "tax_rule.reseed", rule.code, before, values)
        changed += 1
    for code, row in stored.items():
        _audit(session, now, "tax_rule.remove", code, _stored_values(row), None)
        session.delete(row)
        changed += 1
    session.flush()
    return changed


def _audit(
    session: Session,
    now: datetime,
    action: str,
    code: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor=ACTOR,
            action=action,
            entity_type="tax_rule",
            entity_id=code,
            before=None if before is None else _audit_value(before),
            after=None if after is None else _audit_value(after),
        )
    )


def _rule_of(row: TaxRule) -> Rule:
    return Rule(
        code=row.code,
        asset_class=row.asset_class,
        term=row.term,
        long_term_after_months=row.long_term_after_months,
        rate_kind=row.rate_kind,
        rate_percent=row.rate_percent,
        section=row.section,
        sources=tuple(Source(item["url"], item["passage"]) for item in row.sources),
        status=row.status,
        verified_on=row.verified_on,
        review_reason=row.review_reason,
        indexation=row.indexation,
        exemption=row.exemption,
        transfer_from=row.transfer_from,
        transfer_before=row.transfer_before,
        acquired_from=row.acquired_from,
        acquired_before=row.acquired_before,
        note=row.note,
        recheck_due_since=row.recheck_due_since,
    )


def stored_rules(session: Session) -> list[Rule]:
    """Every stored rule, by asset class in `TaxAssetClass` order, then by code."""
    order = {klass: index for index, klass in enumerate(TaxAssetClass)}
    rules = [_rule_of(row) for row in session.scalars(select(TaxRule))]
    return sorted(rules, key=lambda rule: (order[rule.asset_class], rule.code))


def mark_recheck_due(session: Session, *, today: date, now: datetime, actor: str) -> int:
    """Mark every rule not already due as due for a re-check from `today`, and audit it once."""
    codes = list(
        session.scalars(
            update(TaxRule)
            .where(TaxRule.recheck_due_since.is_(None))
            .values(recheck_due_since=today, updated_at=now)
            .returning(TaxRule.code)
        )
    )
    if codes:
        session.add(
            AuditLog(
                occurred_at=now,
                actor=actor,
                action="tax_rule.recheck_due",
                entity_type="tax_rule",
                entity_id=None,
                before=None,
                after={"due_since": today.isoformat(), "codes": sorted(codes)},
            )
        )
    return len(codes)


def tax_rules_recheck(context: JobContext) -> int:
    today = context.started_at.astimezone(IST).date()
    marked = mark_recheck_due(
        context.session, today=today, now=context.started_at, actor=RECHECK_JOB
    )
    log.warning(
        "tax rules are due for their yearly re-check against the Income Tax Department's pages",
        extra={"rules_marked": marked, "due_since": today.isoformat()},
    )
    return marked
