from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from conftest import FakeClock
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.models import AuditLog, TaxRule
from alphapulse.models.enums import JobStatus, TaxAssetClass, TaxRuleStatus
from alphapulse.tax.choice import choose_rule
from alphapulse.tax.rules import SEEDED_RULES, stored_rules, sync_tax_rules

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
JOB = JOBS["tax_rules_recheck"]
OFFICIAL_HOSTS = {
    "www.pib.gov.in",
    "www.amfiindia.com",
    "www.indiabudget.gov.in",
    "www.incometaxindia.gov.in",
    "egazette.gov.in",
    "www.sebi.gov.in",
    "www.ifsca.gov.in",
}
# The nine rules seeded needing review on 20 Nov 2026 and what became of each on 21 Nov 2026.
VERIFIED_FROM_REVIEW = {
    "specified_debt_fund.before-2023.stcg.2023-04-01",
    "specified_debt_fund.before-2023.ltcg.2023-04-01",
    "specified_debt_fund.before-2023.stcg.2024-07-23",
    "specified_debt_fund.before-2023.ltcg.2024-07-23",
}
STILL_IN_REVIEW = {
    "other_fund_listed.from-2023.2023-04-01",
    "other_fund_unlisted.from-2023.2023-04-01",
}
GOLD_REPLACED = {
    "gold_silver_etf.2023-04-01",
    "gold_silver_etf.stcg.2025-04-01",
    "gold_silver_etf.ltcg.2025-04-01",
}


def audits(session: Session, action: str) -> list[AuditLog]:
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


def test_seeding_writes_every_rule_and_seeding_again_writes_nothing(session: Session) -> None:
    assert sync_tax_rules(session, now=NOW) == len(SEEDED_RULES)
    assert sync_tax_rules(session, now=NOW + timedelta(days=1)) == 0

    assert stored_rules(session) == sorted(
        SEEDED_RULES,
        key=lambda rule: (list(TaxAssetClass).index(rule.asset_class), rule.code),
    )
    assert len(audits(session, "tax_rule.seed")) == len(SEEDED_RULES)
    assert audits(session, "tax_rule.reseed") == []


def test_every_seeded_rule_has_an_official_source_and_a_state() -> None:
    assert len({rule.code for rule in SEEDED_RULES}) == len(SEEDED_RULES)
    for rule in SEEDED_RULES:
        assert rule.sources, rule.code
        for source in rule.sources:
            assert urlsplit(source.url).scheme == "https"
            assert urlsplit(source.url).hostname in OFFICIAL_HOSTS, source.url
            assert source.passage.strip()
        assert rule.section.strip()
        if rule.status is TaxRuleStatus.VERIFIED:
            assert rule.verified_on is not None and rule.review_reason is None, rule.code
            assert rule.term is not None and rule.rate_kind is not None, rule.code
        else:
            assert rule.verified_on is None and rule.review_reason, rule.code


def test_the_reviewed_rules_are_verified_and_only_the_old_specified_test_stays_open() -> None:
    by_code = {rule.code: rule for rule in SEEDED_RULES}

    for code in VERIFIED_FROM_REVIEW:
        assert by_code[code].status is TaxRuleStatus.VERIFIED, code
        assert by_code[code].verified_on == date(2026, 11, 21), code
    assert {r.code for r in SEEDED_RULES if r.status is TaxRuleStatus.NEEDS_REVIEW} == (
        STILL_IN_REVIEW
    )
    for code in STILL_IN_REVIEW:
        reason = by_code[code].review_reason
        assert reason is not None and "Missing: that annual average for the scheme" in reason
    gold = [rule for rule in SEEDED_RULES if rule.asset_class is TaxAssetClass.GOLD_SILVER_ETF]
    assert not GOLD_REPLACED & set(by_code)
    assert len(gold) == 7
    assert all(r.status is TaxRuleStatus.VERIFIED and r.verified_on for r in gold)
    for rule in gold:
        assert any(source.url.startswith("https://www.sebi.gov.in/") for source in rule.sources)
        assert any(source.url.startswith("https://egazette.gov.in/") for source in rule.sources)


def test_reseeding_a_database_seeded_before_the_review_replaces_the_gold_rules(
    session: Session,
) -> None:
    sync_tax_rules(session, now=NOW)
    old_gold = TaxRule(
        code="gold_silver_etf.ltcg.2025-04-01",
        asset_class=TaxAssetClass.GOLD_SILVER_ETF,
        indexation=False,
        section="112",
        sources=[{"url": "https://www.amfiindia.com/", "passage": "x"}],
        status=TaxRuleStatus.NEEDS_REVIEW,
        review_reason="The plan puts gold and silver ETFs in the other-fund bucket.",
        updated_at=NOW,
    )
    session.add(old_gold)
    debt = session.scalars(
        select(TaxRule).where(TaxRule.code == "specified_debt_fund.before-2023.ltcg.2024-07-23")
    ).one()
    debt.status, debt.verified_on, debt.review_reason = TaxRuleStatus.NEEDS_REVIEW, None, "old"
    session.flush()

    assert sync_tax_rules(session, now=NOW + timedelta(days=1)) == 2

    [removed] = audits(session, "tax_rule.remove")
    assert removed.entity_id == "gold_silver_etf.ltcg.2025-04-01"
    [reseed] = audits(session, "tax_rule.reseed")
    assert reseed.before is not None and reseed.before["status"] == "needs_review"
    assert reseed.after is not None and reseed.after["status"] == "verified"
    assert reseed.after["verified_on"] == "2026-11-21"


def test_a_changed_rule_is_put_back_and_audited(session: Session) -> None:
    sync_tax_rules(session, now=NOW)
    row = session.scalars(
        select(TaxRule).where(TaxRule.code == "listed_equity_share.stcg.2024-07-23")
    ).one()
    row.rate_percent = Decimal(25)
    extra = TaxRule(
        code="made.up",
        asset_class=TaxAssetClass.LISTED_EQUITY_SHARE,
        indexation=False,
        section="none",
        sources=[{"url": "https://example.com", "passage": "x"}],
        status=TaxRuleStatus.NEEDS_REVIEW,
        review_reason="test",
        updated_at=NOW,
    )
    session.add(extra)
    session.flush()

    assert sync_tax_rules(session, now=NOW) == 2

    session.refresh(row)
    assert row.rate_percent == Decimal(20)
    [reseed] = audits(session, "tax_rule.reseed")
    assert reseed.entity_id == "listed_equity_share.stcg.2024-07-23"
    assert reseed.before is not None and reseed.before["rate_percent"] == "25"
    assert reseed.after is not None and reseed.after["rate_percent"] == "20"
    [removed] = audits(session, "tax_rule.remove")
    assert removed.entity_id == "made.up"
    assert session.scalars(select(TaxRule).where(TaxRule.code == "made.up")).all() == []


def seed(engine: Engine) -> None:
    with Session(engine) as session:
        sync_tax_rules(session, now=NOW)
        session.commit()


def run_at(engine: Engine, moment: datetime) -> int | None:
    result = Runner(engine, clock=FakeClock(moment, step=timedelta(0))).run_now(JOB)
    assert result.status is JobStatus.SUCCEEDED
    return result.rows_changed


def test_the_recheck_fires_at_nine_on_every_1_april_ist() -> None:
    moment = datetime(2026, 11, 20, tzinfo=IST)
    fires = []
    for _ in range(2):
        moment = JOB.trigger.get_next_fire_time(None, moment + timedelta(microseconds=1))
        fires.append(moment)

    assert fires == [datetime(2027, 4, 1, 9, 0, tzinfo=IST), datetime(2028, 4, 1, 9, 0, tzinfo=IST)]


def test_on_1_april_every_rule_falls_due_once_and_stays_in_use(clean_ops: Engine) -> None:
    seed(clean_ops)
    april = datetime(2027, 4, 1, 9, 0, tzinfo=IST)

    assert run_at(clean_ops, april) == len(SEEDED_RULES)
    assert run_at(clean_ops, april + timedelta(hours=1)) == 0

    with Session(clean_ops) as session:
        rules = stored_rules(session)
        assert {rule.recheck_due_since for rule in rules} == {date(2027, 4, 1)}
        [entry] = audits(session, "tax_rule.recheck_due")
        assert entry.actor == "tax_rules_recheck"
        assert entry.after is not None and len(entry.after["codes"]) == len(SEEDED_RULES)
        choice = choose_rule(
            rules, TaxAssetClass.LISTED_EQUITY_SHARE, date(2026, 1, 2), date(2027, 4, 2)
        )
        assert choice.recheck_due
        # A seed verified before the due date does not clear it.
        assert sync_tax_rules(session, now=april) == 0


def test_a_seed_verified_since_the_due_date_clears_it(clean_ops: Engine) -> None:
    seed(clean_ops)
    # Due from 1 Apr 2026, before the seed's verification on 20 Nov 2026.
    run_at(clean_ops, datetime(2026, 4, 1, 9, 0, tzinfo=IST))

    with Session(clean_ops) as session:
        verified = sum(rule.status is TaxRuleStatus.VERIFIED for rule in SEEDED_RULES)
        assert sync_tax_rules(session, now=NOW) == verified
        still_due = {rule.code for rule in stored_rules(session) if rule.recheck_due_since}
        assert still_due == {
            rule.code for rule in SEEDED_RULES if rule.status is TaxRuleStatus.NEEDS_REVIEW
        }
