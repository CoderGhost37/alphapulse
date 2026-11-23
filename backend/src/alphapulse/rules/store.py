"""Writing rules: create, replace and delete, each audited with before and after.

Every write runs in the caller's transaction and bumps the rule's version, which restarts its
evaluation from that moment, so a changed or re-enabled rule never fires for sessions it did
not watch. Saving the values already stored writes nothing.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.models import AlertRule, AuditLog, Instrument
from alphapulse.models.enums import RuleCadence, RuleCondition, RuleScope, WatchlistBook
from alphapulse.models.rules import MAX_COOLDOWN_SESSIONS, RULE_NAME_LENGTH
from alphapulse.rules.conditions import Condition, parameters, parse


class InvalidRuleError(ValueError):
    """The rule as sent cannot be stored."""


class RuleNotFoundError(LookupError):
    """No rule has the id, or it was deleted."""


@dataclass(frozen=True, slots=True)
class Draft:
    """A rule as Kushagra wrote it. `instrument_id` is set only for an instrument scope."""

    name: str
    condition: Condition
    scope: RuleScope
    instrument_id: int | None
    book: WatchlistBook
    cooldown_sessions: int
    stop: Decimal | None
    enabled: bool
    cadence: RuleCadence = RuleCadence.END_OF_DAY


def condition_of(rule: AlertRule) -> Condition:
    return parse(rule.condition, rule.parameters)


def snapshot(rule: AlertRule, isin: str | None) -> dict[str, Any]:
    """The rule as JSON, for the audit log and for each event it fires."""
    return {
        "id": rule.id,
        "version": rule.version,
        "name": rule.name,
        "condition": rule.condition.value,
        "parameters": rule.parameters,
        "scope": rule.scope.value,
        "isin": isin,
        "book": rule.book.value,
        "cadence": rule.cadence.value,
        "cooldown_sessions": rule.cooldown_sessions,
        "stop": None if rule.stop is None else f"{rule.stop:f}",
        "enabled": rule.enabled,
        "deleted": rule.deleted_at is not None,
    }


def _isin(session: Session, rule: AlertRule) -> str | None:
    if rule.instrument_id is None:
        return None
    return session.get_one(Instrument, rule.instrument_id).isin


def _check(draft: Draft) -> str:
    name = draft.name.strip()
    if not name:
        raise InvalidRuleError("Give the rule a name.")
    if len(name) > RULE_NAME_LENGTH:
        raise InvalidRuleError(
            f"The name is {len(name):,} characters. Keep it to {RULE_NAME_LENGTH}."
        )
    if (draft.scope is RuleScope.INSTRUMENT) != (draft.instrument_id is not None):
        raise InvalidRuleError(
            "Name the instrument for a rule on one instrument, and none for any other scope."
        )
    if draft.cadence is RuleCadence.TICK and (
        draft.scope is not RuleScope.INSTRUMENT
        or draft.condition.kind is not RuleCondition.PRICE_CROSS
    ):
        raise InvalidRuleError(
            "Live price crossing requires a price-cross condition on one instrument."
        )
    if not 0 <= draft.cooldown_sessions <= MAX_COOLDOWN_SESSIONS:
        raise InvalidRuleError(
            f"The cooldown is {draft.cooldown_sessions} sessions. Keep it from 0 to "
            f"{MAX_COOLDOWN_SESSIONS}."
        )
    if draft.stop is not None:
        if draft.stop <= 0 or not draft.stop.is_finite():
            raise InvalidRuleError("A stop must be a price above zero.")
        if draft.scope is not RuleScope.INSTRUMENT:
            raise InvalidRuleError("A stop is a price, so it needs a rule on one instrument.")
    if draft.enabled and draft.book is WatchlistBook.SHORT_TERM and draft.stop is None:
        raise InvalidRuleError(
            "A short-term rule cannot be switched on without a stop. Give it one, or save it "
            "switched off."
        )
    return name


def _audit(
    session: Session,
    rule: AlertRule,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any],
    now: datetime,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="alert_rule",
            entity_id=str(rule.id),
            before=before,
            after=after,
        )
    )


def _apply(rule: AlertRule, draft: Draft, name: str) -> None:
    rule.name = name
    rule.condition = draft.condition.kind
    rule.parameters = parameters(draft.condition)
    rule.scope = draft.scope
    rule.instrument_id = draft.instrument_id
    rule.book = draft.book
    rule.cadence = draft.cadence
    rule.cooldown_sessions = draft.cooldown_sessions
    rule.stop = draft.stop
    rule.enabled = draft.enabled


def create(session: Session, draft: Draft, *, now: datetime) -> AlertRule:
    name = _check(draft)
    rule = AlertRule(version=1, version_from=now, created_at=now, deleted_at=None)
    _apply(rule, draft, name)
    session.add(rule)
    session.flush()
    _audit(session, rule, "rule_create", None, snapshot(rule, _isin(session, rule)), now)
    session.flush()
    return rule


def live(session: Session, rule_id: int) -> AlertRule:
    rule = session.get(AlertRule, rule_id)
    if rule is None or rule.deleted_at is not None:
        raise RuleNotFoundError(f"No rule has the id {rule_id}.")
    return rule


def _comparable(snap: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in snap.items() if key not in ("id", "version")}


def replace(session: Session, rule_id: int, draft: Draft, *, now: datetime) -> AlertRule:
    """Store the rule as given. Values already stored change nothing."""
    rule = live(session, rule_id)
    name = _check(draft)
    before = snapshot(rule, _isin(session, rule))
    _apply(rule, draft, name)
    session.flush()
    after = snapshot(rule, _isin(session, rule))
    if _comparable(after) == _comparable(before):
        return rule
    rule.version += 1
    rule.version_from = now
    after["version"] = rule.version
    _audit(session, rule, "rule_edit", before, after, now)
    session.flush()
    return rule


def delete(session: Session, rule_id: int, *, now: datetime) -> AlertRule:
    """Switch the rule off and hide it. Its events stay, with the rule as it was."""
    rule = live(session, rule_id)
    before = snapshot(rule, _isin(session, rule))
    rule.enabled = False
    rule.deleted_at = now
    rule.version += 1
    rule.version_from = now
    _audit(session, rule, "rule_delete", before, snapshot(rule, _isin(session, rule)), now)
    session.flush()
    return rule


def rules(session: Session) -> list[AlertRule]:
    """Every rule not deleted, oldest first."""
    return list(
        session.scalars(
            select(AlertRule).where(AlertRule.deleted_at.is_(None)).order_by(AlertRule.id)
        )
    )
