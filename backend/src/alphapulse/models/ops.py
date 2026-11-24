from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import (
    HistoryWindowStatus,
    JobStatus,
    JobTrigger,
    LoginStatus,
    Provider,
    Source,
)


class ProviderSession(Base):
    """The current login token for a provider. Saving a new token replaces the row."""

    __tablename__ = "provider_session"

    provider: Mapped[Provider] = mapped_column(primary_key=True)
    token_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    # Null means the provider issued the token without an expiry.
    expires_at: Mapped[datetime | None]


class ProviderStatus(Base):
    """The latest check of a provider's login, replaced by each check. It never holds the login
    or anything derived from it, which `provider_session` exists to hold.

    For a broker whose holdings are synced, it also keeps the last good sync, which a failed
    login leaves in place.
    """

    __tablename__ = "provider_status"
    __table_args__ = (
        CheckConstraint("http_status BETWEEN 100 AND 599", name="http_status_valid"),
        # A refused login has no expiry to state; a login read as valid or expired always has.
        CheckConstraint(
            "expires_at IS NOT NULL OR status NOT IN ('ok', 'expiring', 'expired')",
            name="expiry_when_valid",
        ),
        CheckConstraint(
            "(http_status IS NOT NULL) "
            "OR status NOT IN ('ok', 'expiring', 'rejected', 'needs_approval')",
            name="answered_when_confirmed",
        ),
        CheckConstraint("(synced_at IS NULL) = (holdings IS NULL)", name="synced_with_count"),
        CheckConstraint("holdings >= 0", name="holdings_not_negative"),
    )

    provider: Mapped[Provider] = mapped_column(primary_key=True)
    status: Mapped[LoginStatus]
    checked_at: Mapped[datetime]
    expires_at: Mapped[datetime | None]
    # What the provider answered the check's one request, null when none was sent or answered.
    http_status: Mapped[int | None]
    # Why the status is not ok, redacted.
    detail: Mapped[str | None] = mapped_column(String(500))
    synced_at: Mapped[datetime | None]
    # How many holdings that sync read.
    holdings: Mapped[int | None]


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


class AmfiNavFetch(Base):
    """One `amfi_nav` run's fetch of NAVAll.txt: what AMFI sent, what was parsed, and the checks.

    A run whose fetch got 304 Not Modified still has a row, so the System screen shows every
    slot. Kept per run, these rows also answer when AMFI publishes each day's NAVs.
    """

    __tablename__ = "amfi_nav_fetch"
    __table_args__ = (
        CheckConstraint("http_status IN (200, 304)", name="http_status_known"),
        CheckConstraint(
            "(http_status = 200) = (raw_artifact_id IS NOT NULL)", name="artifact_when_fetched"
        ),
        CheckConstraint("(http_status = 200) = (data_rows IS NOT NULL)", name="rows_when_fetched"),
        CheckConstraint("data_rows >= 0", name="data_rows_not_negative"),
        CheckConstraint(
            "schemes_at_business_date >= 0 AND dormant_schemes >= 0", name="counts_not_negative"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_run_id: Mapped[int] = mapped_column(ForeignKey("job_run.id"), unique=True)
    fetched_at: Mapped[datetime]
    http_status: Mapped[int]
    last_modified: Mapped[datetime | None]
    etag: Mapped[str | None]
    raw_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("raw_artifact.id"))
    data_rows: Mapped[int | None]
    # Parser problems by kind, such as {"zero_nav": 241, "invalid_isin": 11}.
    problems: Mapped[dict[str, Any]]
    newest_nav_date: Mapped[date | None]
    # The latest NSE trading day on or before the fetch date, in IST.
    business_date: Mapped[date]
    # Schemes whose latest stored NAV is dated on or after `business_date`.
    schemes_at_business_date: Mapped[int]
    dormant_schemes: Mapped[int]
    # Check results keyed by check name. `alphapulse.amfi.checks.CheckResult` is the shape.
    checks: Mapped[dict[str, Any]]


class AmfiHistoryWindow(Base):
    """One window of AMFI's NAV history download for one AMC, as the backfill plans and runs it.

    A rerun of the backfill skips windows that are done, so a crash costs one window at most.
    """

    __tablename__ = "amfi_history_window"
    __table_args__ = (
        CheckConstraint("amc_id > 0", name="amc_id_positive"),
        # AMFI documents 90 days inclusive as the most one download may span.
        CheckConstraint(
            "to_date >= from_date AND to_date - from_date < 90", name="at_most_90_days"
        ),
        CheckConstraint(
            "(status = 'done') = (raw_artifact_id IS NOT NULL AND rows_changed IS NOT NULL)",
            name="done_has_result",
        ),
        CheckConstraint("status <> 'failed' OR error IS NOT NULL", name="failure_has_reason"),
        UniqueConstraint(
            "amc_id",
            "from_date",
            "to_date",
            "scheme_codes",
            name="uq_amfi_history_window_amc_id_dates_scheme_codes",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # The `mf` id in AMFI's history download form, such as 3 for Aditya Birla Sun Life.
    amc_id: Mapped[int]
    from_date: Mapped[date]
    to_date: Mapped[date]
    # The schemes whose NAVs this window stores. Empty means every scheme the AMC lists.
    scheme_codes: Mapped[list[int]] = mapped_column(ARRAY(Integer), server_default="{}")
    status: Mapped[HistoryWindowStatus] = mapped_column(
        server_default=HistoryWindowStatus.PENDING.value
    )
    attempts: Mapped[int] = mapped_column(server_default="0")
    raw_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("raw_artifact.id"))
    rows_changed: Mapped[int | None]
    # Stored NAVs the history file disagreed with. The stored value is kept.
    disagreements: Mapped[int | None]
    finished_at: Mapped[datetime | None]
    error: Mapped[str | None]


class AuthCredential(Base):
    """The one login password, as a salted scrypt hash. `alphapulse auth set-password` writes it;
    there is never more than one row.
    """

    __tablename__ = "auth_credential"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("starts_with(password_hash, 'scrypt$')", name="password_hash_scheme"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    password_hash: Mapped[str] = mapped_column(String(255))
    set_at: Mapped[datetime]
    # Logins are refused until then, after too many failures.
    locked_until: Mapped[datetime | None]


class AuthSession(Base):
    """A browser login. Only the SHA-256 of the cookie's token is stored."""

    __tablename__ = "auth_session"
    __table_args__ = (
        CheckConstraint("octet_length(token_sha256) = 32", name="token_sha256_length"),
        CheckConstraint("last_seen_at >= created_at", name="seen_after_created"),
        CheckConstraint("expires_at > last_seen_at", name="expires_after_seen"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    token_sha256: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    expires_at: Mapped[datetime]


class AuthFailure(Base):
    """A failed login, counted for the throttle. A success or a lock-out clears the count; the
    audit log keeps every failure.
    """

    __tablename__ = "auth_failure"
    __table_args__ = (Index("ix_auth_failure_failed_at", "failed_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    failed_at: Mapped[datetime]
    client: Mapped[str | None] = mapped_column(String(200))


class PortfolioLock(Base):
    """The second secret, which the routes that return Kushagra's book need on top of a login.
    `alphapulse auth set-portfolio-lock` writes it. With no row the book needs only a login.
    """

    __tablename__ = "portfolio_lock"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("starts_with(password_hash, 'scrypt$')", name="password_hash_scheme"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    password_hash: Mapped[str] = mapped_column(String(255))
    set_at: Mapped[datetime]
    # Unlocks are refused until then, after too many failures.
    locked_until: Mapped[datetime | None]


class PortfolioUnlock(Base):
    """One browser session's unlock of the book. Only the SHA-256 of the cookie's token is
    stored. It ends with its session, so logging out locks the book too.
    """

    __tablename__ = "portfolio_unlock"
    __table_args__ = (
        CheckConstraint("octet_length(token_sha256) = 32", name="token_sha256_length"),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        Index("ix_portfolio_unlock_auth_session_id", "auth_session_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    token_sha256: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    auth_session_id: Mapped[int] = mapped_column(ForeignKey("auth_session.id", ondelete="CASCADE"))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]


class PortfolioUnlockFailure(Base):
    """A failed unlock, counted for its own throttle. Kept apart from `auth_failure` so that a
    login, which a guest can do, never clears this count.
    """

    __tablename__ = "portfolio_unlock_failure"
    __table_args__ = (Index("ix_portfolio_unlock_failure_failed_at", "failed_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    failed_at: Mapped[datetime]
    client: Mapped[str | None] = mapped_column(String(200))
