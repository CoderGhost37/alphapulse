from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Price
from alphapulse.models.enums import (
    AlertTrigger,
    NotificationChannel,
    NotificationStatus,
    RuleCadence,
    RuleCondition,
    RulePhase,
    RuleScope,
    SuggestionKind,
    SuggestionState,
    WatchlistBook,
    WatchlistOrigin,
)

# The plan's cap on watched names: the feed's 100 live symbols less up to 50 holdings.
WATCHLIST_CAP = 50
WATCHLIST_NOTE_LENGTH = 500
RULE_NAME_LENGTH = 120
# About a year of sessions. A longer silence is a rule switched off.
MAX_COOLDOWN_SESSIONS = 250
SUGGESTION_KEY_LENGTH = 120
SUGGESTION_TEXT_LENGTH = 500
SUGGESTION_NOTE_LENGTH = 1000


class WatchlistEntry(Base):
    """A name Kushagra watches, one row per instrument. Removing it sets `removed_at` and a
    re-add clears it, so the row stays; every add, edit and removal is in `audit_log`.
    """

    __tablename__ = "watchlist_entry"
    __table_args__ = (
        CheckConstraint("note <> '' AND note = btrim(note)", name="note_trimmed"),
        CheckConstraint("removed_at >= added_at", name="removed_after_added"),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    book: Mapped[WatchlistBook]
    origin: Mapped[WatchlistOrigin]
    added_at: Mapped[datetime]
    note: Mapped[str | None] = mapped_column(String(WATCHLIST_NOTE_LENGTH))
    removed_at: Mapped[datetime | None]


class AlertRule(Base):
    """A rule Kushagra wrote: what it looks for, in which names, for which book, and how long it
    stays quiet after firing. Every save, switch and deletion bumps `version`, restarts its
    evaluation from `version_from` and is in `audit_log`. A deleted rule keeps its row for the
    events it left.
    """

    __tablename__ = "alert_rule"
    __table_args__ = (
        CheckConstraint("name <> '' AND name = btrim(name)", name="name_trimmed"),
        CheckConstraint(
            "(scope = 'instrument') = (instrument_id IS NOT NULL)", name="scope_target"
        ),
        CheckConstraint(
            f"cooldown_sessions >= 0 AND cooldown_sessions <= {MAX_COOLDOWN_SESSIONS}",
            name="cooldown_in_range",
        ),
        CheckConstraint(
            "cadence <> 'tick' OR (scope = 'instrument' AND condition = 'price_cross')",
            name="tick_price_cross",
        ),
        CheckConstraint("stop > 0", name="stop_positive"),
        CheckConstraint("stop IS NULL OR scope = 'instrument'", name="stop_on_one_instrument"),
        # The plan: a short-term rule cannot be switched on without a stop.
        CheckConstraint(
            "NOT enabled OR book <> 'short_term' OR stop IS NOT NULL", name="short_term_has_stop"
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("deleted_at IS NULL OR NOT enabled", name="deleted_is_off"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(RULE_NAME_LENGTH))
    condition: Mapped[RuleCondition]
    # The condition's parameters, as `rules.conditions` validates them.
    parameters: Mapped[dict[str, Any]]
    scope: Mapped[RuleScope]
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instrument.id"))
    book: Mapped[WatchlistBook]
    cadence: Mapped[RuleCadence]
    cooldown_sessions: Mapped[int]
    stop: Mapped[Price | None]
    enabled: Mapped[bool]
    version: Mapped[int]
    version_from: Mapped[datetime]
    created_at: Mapped[datetime]
    deleted_at: Mapped[datetime | None]


class AlertRuleState(Base):
    """Where an enabled rule stands for one name after the latest evaluation. It is worked out
    again from `starts_on` on every run, so it is a record of the last run, not an input to it.
    """

    __tablename__ = "alert_rule_state"
    __table_args__ = (
        CheckConstraint("suppressed >= 0", name="suppressed_not_negative"),
        CheckConstraint("(phase = 'armed') OR fired_on IS NOT NULL", name="fired_has_a_day"),
        CheckConstraint("evaluated_through >= starts_on", name="evaluated_after_start"),
    )

    rule_id: Mapped[int] = mapped_column(
        ForeignKey("alert_rule.id", ondelete="CASCADE"), primary_key=True
    )
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    rule_version: Mapped[int]
    # The first session the rule may fire on for this name: the later of the day the rule
    # version was saved and the day the name came into its scope.
    starts_on: Mapped[date]
    # The latest session evaluated, null until the first session on or after `starts_on`.
    evaluated_through: Mapped[date | None]
    phase: Mapped[RulePhase]
    fired_on: Mapped[date | None]
    # Times the condition occurred inside the cooldown, so did not fire.
    suppressed: Mapped[int]
    # The condition's reading on `evaluated_through`, or why there is none.
    latest: Mapped[dict[str, Any] | None]
    latest_reason: Mapped[str | None]
    updated_at: Mapped[datetime]


class AlertEvent(Base):
    """A rule firing for one name on one session, with the rule as it was and the exact inputs.
    A condition and a stop can each fire once per rule, name and session.
    Suggestions (main plan items 21 and 22) are built from these rows.
    """

    __tablename__ = "alert_event"
    __table_args__ = (
        UniqueConstraint(
            "rule_id", "instrument_id", "session", "trigger", name="uq_alert_event_dedupe"
        ),
        CheckConstraint(
            "(trigger IN ('stop', 'tick')) = (traded_at IS NOT NULL)", name="trigger_trade"
        ),
        Index("ix_alert_event_session", "session"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("alert_rule.id"))
    rule_version: Mapped[int]
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    # The IST trading day of the bar that fired it.
    session: Mapped[date]
    trigger: Mapped[AlertTrigger] = mapped_column(server_default=text("'condition'"))
    traded_at: Mapped[datetime | None]
    recorded_at: Mapped[datetime]
    job_run_id: Mapped[int | None] = mapped_column(ForeignKey("job_run.id"))
    # The rule's name, condition, parameters, scope, book, cooldown and stop when it fired.
    rule: Mapped[dict[str, Any]]
    # Every reading the condition used and the comparison that held (`rules.evidence`).
    evidence: Mapped[dict[str, Any]]


class Suggestion(Base):
    """What Kushagra is asked to consider, built once from one rule event or one data-health
    finding. `key` names that source, so building again adds nothing. The words carry no figures:
    the screen shows them, formatted, from the event or from `detail`. Each move Kushagra makes
    is in `audit_log` with before and after.
    """

    __tablename__ = "suggestion"
    __table_args__ = (
        CheckConstraint("(kind = 'rule') = (alert_event_id IS NOT NULL)", name="rule_has_event"),
        CheckConstraint("(kind = 'data_health') = (detail IS NOT NULL)", name="health_has_detail"),
        CheckConstraint(
            "(state = 'snoozed') = (snoozed_until IS NOT NULL)", name="snoozed_has_until"
        ),
        CheckConstraint("note IS NULL OR state = 'acted'", name="note_when_acted"),
        CheckConstraint("note <> '' AND note = btrim(note)", name="note_trimmed"),
        CheckConstraint("state_changed_at >= created_at", name="changed_after_created"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[SuggestionKind]
    # The source it was built from, such as `alert_event:12` or `job_run:345`.
    key: Mapped[str] = mapped_column(String(SUGGESTION_KEY_LENGTH), unique=True)
    alert_event_id: Mapped[int | None] = mapped_column(ForeignKey("alert_event.id"), unique=True)
    # A data-health finding, as `alphapulse.suggestions.build` stores it.
    detail: Mapped[dict[str, Any] | None]
    headline: Mapped[str] = mapped_column(String(SUGGESTION_TEXT_LENGTH))
    # What to consider doing, in words. Never an order: Kushagra places every order himself.
    action: Mapped[str] = mapped_column(String(SUGGESTION_TEXT_LENGTH))
    created_at: Mapped[datetime]
    state: Mapped[SuggestionState]
    state_changed_at: Mapped[datetime]
    snoozed_until: Mapped[datetime | None]
    # What Kushagra did, when he marks it acted.
    note: Mapped[str | None] = mapped_column(String(SUGGESTION_NOTE_LENGTH))


class Notification(Base):
    """One suggestion sent on one channel, and whether it arrived. The in-app channel delivers it
    as the suggestion is written.
    """

    __tablename__ = "notification"
    __table_args__ = (
        UniqueConstraint("suggestion_id", "channel"),
        CheckConstraint(
            "(status = 'delivered') = (delivered_at IS NOT NULL)", name="delivered_has_time"
        ),
        CheckConstraint("status <> 'failed' OR detail IS NOT NULL", name="failure_has_reason"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    suggestion_id: Mapped[int] = mapped_column(ForeignKey("suggestion.id", ondelete="CASCADE"))
    channel: Mapped[NotificationChannel]
    status: Mapped[NotificationStatus]
    attempted_at: Mapped[datetime]
    delivered_at: Mapped[datetime | None]
    # Why it failed, redacted.
    detail: Mapped[str | None] = mapped_column(String(SUGGESTION_TEXT_LENGTH))
