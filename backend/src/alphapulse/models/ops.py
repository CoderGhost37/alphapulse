from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import JobStatus, JobTrigger, Provider, Source


class ProviderSession(Base):
    """The current login token for a provider. Saving a new token replaces the row."""

    __tablename__ = "provider_session"

    provider: Mapped[Provider] = mapped_column(primary_key=True)
    token_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    # Null means the provider issued the token without an expiry.
    expires_at: Mapped[datetime | None]


class JobRun(Base):
    """One attempt at a job: requested, run, skipped or closed. The System screen reads it."""

    __tablename__ = "job_run"
    __table_args__ = (
        CheckConstraint(
            "(started_at IS NULL) = (status IN ('pending', 'skipped'))", name="started_when_run"
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (status IN ('pending', 'running'))", name="finished_when_done"
        ),
        CheckConstraint("finished_at >= started_at", name="finishes_after_start"),
        CheckConstraint(
            "status NOT IN ('failed', 'skipped') OR error IS NOT NULL", name="outcome_has_reason"
        ),
        CheckConstraint("rows_changed >= 0", name="rows_changed_not_negative"),
        CheckConstraint(
            "(trigger = 'manual') = (scheduled_for IS NULL)", name="scheduled_unless_manual"
        ),
        CheckConstraint("status <> 'pending' OR trigger = 'manual'", name="only_requests_wait"),
        # A scheduled slot runs once. A retry of that slot is a separate run.
        Index(
            "uq_job_run_scheduled_slot",
            "job_name",
            "scheduled_for",
            unique=True,
            postgresql_where=text("trigger = 'scheduled'"),
        ),
        # A second request while one waits joins the waiting one.
        Index(
            "uq_job_run_pending",
            "job_name",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_job_run_job_name_id", "job_name", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_name: Mapped[str]
    trigger: Mapped[JobTrigger]
    scheduled_for: Mapped[datetime | None]
    requested_at: Mapped[datetime] = mapped_column(server_default=func.now())
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    status: Mapped[JobStatus] = mapped_column(server_default=JobStatus.RUNNING.value)
    rows_changed: Mapped[int | None]
    # Why a run failed or was skipped, redacted.
    error: Mapped[str | None]


class RawArtifact(Base):
    """One downloaded file or API response, secrets redacted before hashing.

    The bytes live on disk under the raw data directory at `<sha256[:2]>/<sha256>`, not in
    Postgres. AMFI history alone runs to gigabytes, and keeping it out of the database keeps
    backups and vacuum small. Identical content is stored once.
    """

    __tablename__ = "raw_artifact"
    __table_args__ = (
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_is_lowercase_hex"),
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
        # A refetch of identical content from the same request is the same artifact.
        UniqueConstraint("source", "name", "sha256", name="uq_raw_artifact_source_name_sha256"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[Source]
    # The file name or the redacted request line, such as `GET /v3/historical-candle/...`.
    name: Mapped[str]
    sha256: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(server_default=func.now())
    content_type: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint("before IS NOT NULL OR after IS NOT NULL", name="has_before_or_after"),
        Index("ix_audit_log_entity", "entity_type", "entity_id"),
        Index("ix_audit_log_occurred_at", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # `user` for Kushagra in the UI, or the job name for a worker change.
    actor: Mapped[str]
    action: Mapped[str]
    entity_type: Mapped[str]
    entity_id: Mapped[str | None]
    before: Mapped[dict[str, Any] | None]
    after: Mapped[dict[str, Any] | None]


class UserSettings(Base):
    """Settings Kushagra edits in the UI. Each key's value is parsed by the feature that owns it."""

    __tablename__ = "user_settings"

    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[dict[str, Any]]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
