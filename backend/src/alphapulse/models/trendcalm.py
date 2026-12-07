from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base


class TrendCalmReview(Base):
    """One published review of a rule in `alphapulse.trendcalm.rule.RULES`, worked out once
    from the members of that rule's review before and never recomputed. Only
    `alphapulse.trendcalm.store` writes it, and the one change it makes to a stored row is to
    fill the entry prices of an open review and close it. `members`, `leavers` and `entrants`
    hold `{"rows": [...]}`. The tables keep the name of the rule Trend 20 replaced, Trend and
    Calm.
    """

    __tablename__ = "trendcalm_review"
    __table_args__ = (
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint_hex"),
        CheckConstraint("trade_date > signal_date", name="trades_after_signal"),
        CheckConstraint("universe_size >= 0", name="universe_size_not_negative"),
        UniqueConstraint("rule", "trade_date", name="uq_trendcalm_review_rule_trade_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # The rule's key in `RULES`. Rows stored before a second rule existed are Trend 20's.
    rule: Mapped[str] = mapped_column(String(32), server_default="trend20")
    trade_date: Mapped[date]
    signal_date: Mapped[date]
    published_at: Mapped[datetime]
    # The hash of the rule's constants and `RULE_VERSION` it was worked out under.
    fingerprint: Mapped[str] = mapped_column(String(64))
    # True until the trade session's closes arrive and the entrants' entry prices are filled.
    open: Mapped[bool]
    # The first review stored: the replay's latest when the job first ran. Its leavers were never
    # his to sell.
    starting_point: Mapped[bool]
    members: Mapped[dict[str, Any]]
    leavers: Mapped[dict[str, Any]]
    entrants: Mapped[dict[str, Any]]
    universe_size: Mapped[int]


class TrendCalmRun(Base):
    """One run of one rule by the Trend 20 job: the record, a fresh walk over all stored
    history, as it came out on `last_session` under the rule `fingerprint`. Only the newest few
    of each rule are kept.
    """

    __tablename__ = "trendcalm_run"
    __table_args__ = (
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint_hex"),
        UniqueConstraint(
            "rule", "fingerprint", "last_session", name="uq_trendcalm_run_rule_session"
        ),
        Index("ix_trendcalm_run_taken_at", "taken_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    rule: Mapped[str] = mapped_column(String(32), server_default="trend20")
    taken_at: Mapped[datetime]
    fingerprint: Mapped[str] = mapped_column(String(64))
    last_session: Mapped[date]
    # A fresh walk's members differ from the stored review of the same trade date: old prices
    # were restated since that review was published.
    restated: Mapped[bool]
    record: Mapped[dict[str, Any]]
