"""The daily check of the Upstox Analytics Token: its expiry from the JWT, and one cheap signed
read to confirm Upstox still accepts it. The result replaces the `provider_status` row for Upstox,
which the System screen's Connections card reads.

The token itself never leaves the file, the guarded transport and the request to Upstox. Nothing
here logs it or stores it, or anything derived from it.
"""

import logging
from dataclasses import dataclass
from datetime import datetime

import httpx2
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.logs import redact
from alphapulse.models import ProviderStatus
from alphapulse.models.enums import LoginStatus, Provider
from alphapulse.settings import Settings
from alphapulse.upstox.client import open_client
from alphapulse.upstox.errors import (
    StaticIpRequiredError,
    UpstoxError,
    UpstoxLoginRejectedError,
    UpstoxLoginUnreadableError,
)
from alphapulse.upstox.limiter import RateLimiter
from alphapulse.upstox.login import login_expiry

log = logging.getLogger(__name__)

EXPIRING_WITHIN_DAYS = 14
# The plan's reminders, plus the expiry day. Each is a warning in the worker's log, and the
# `suggestions` job turns each into a data-health suggestion.
REMINDER_DAYS = frozenset({14, 3, 1, 0})
# Statuses that fail the job's run, so the System screen's failed-jobs line names it.
FAILING = frozenset(
    {
        LoginStatus.EXPIRED,
        LoginStatus.REJECTED,
        LoginStatus.MISSING,
        LoginStatus.UNREADABLE,
        LoginStatus.UNCONFIRMED,
    }
)
DETAIL_LENGTH = 500


class UpstoxCheckFailedError(UpstoxError):
    pass


@dataclass(frozen=True)
class LoginCheck:
    status: LoginStatus
    checked_at: datetime
    expires_at: datetime | None = None
    http_status: int | None = None
    detail: str | None = None

    @property
    def days_left(self) -> int | None:
        return None if self.expires_at is None else days_left(self.expires_at, self.checked_at)


def days_left(expires_at: datetime, at: datetime) -> int:
    """Calendar days from `at` to the expiry, both read as IST dates: 0 on the expiry day."""
    return (expires_at.astimezone(IST).date() - at.astimezone(IST).date()).days


def expiry_status(expires_at: datetime, at: datetime) -> LoginStatus:
    if at >= expires_at:
        return LoginStatus.EXPIRED
    if days_left(expires_at, at) <= EXPIRING_WITHIN_DAYS:
        return LoginStatus.EXPIRING
    return LoginStatus.OK


def _read(settings: Settings, at: datetime) -> LoginCheck | datetime:
    """The token's expiry, or the check that ends here because the file cannot give one."""
    path = settings.upstox_analytics_token_file
    if path is None:
        return LoginCheck(LoginStatus.MISSING, at, detail="UPSTOX_ANALYTICS_TOKEN_FILE is not set.")
    try:
        text = path.read_text()
    except FileNotFoundError:
        return LoginCheck(LoginStatus.MISSING, at, detail=f"There is no file at {path}.")
    except (OSError, UnicodeDecodeError) as error:
        reason = error.strerror if isinstance(error, OSError) else "it is not UTF-8 text"
        return LoginCheck(LoginStatus.UNREADABLE, at, detail=f"{path} cannot be read: {reason}.")
    try:
        return login_expiry(text)
    except UpstoxLoginUnreadableError as error:
        reason = str(error)
        return LoginCheck(LoginStatus.UNREADABLE, at, detail=f"{reason[:1].upper()}{reason[1:]}.")


def check_login(
    settings: Settings,
    at: datetime,
    *,
    transport: httpx2.BaseTransport | None = None,
    limiter: RateLimiter | None = None,
) -> LoginCheck:
    """Reads the token's expiry and, unless it has passed, asks Upstox for NSE's market status:
    the smallest signed read the client makes, and the one `alphapulse upstox check` uses.
    """
    read = _read(settings, at)
    if isinstance(read, LoginCheck):
        return read
    expires_at = read
    if at >= expires_at:
        shown = f"{expires_at.astimezone(IST):%d %b %Y %H:%M} IST"
        return LoginCheck(LoginStatus.EXPIRED, at, expires_at, detail=f"It expired on {shown}.")
    with open_client(settings, transport=transport, limiter=limiter, clock=lambda: at) as client:
        try:
            client.market_status("NSE")
        except UpstoxError as error:
            answered = client.last_status
            rejected = isinstance(error, UpstoxLoginRejectedError) or (
                answered == 403 and not isinstance(error, StaticIpRequiredError)
            )
            status = LoginStatus.REJECTED if rejected else LoginStatus.UNCONFIRMED
            detail = redact(str(error))[:DETAIL_LENGTH]
            return LoginCheck(status, at, expires_at, answered, detail)
        answered = client.last_status
    return LoginCheck(expiry_status(expires_at, at), at, expires_at, answered)


def record(session: Session, check: LoginCheck) -> None:
    values = {
        "status": check.status,
        "checked_at": check.checked_at,
        "expires_at": check.expires_at,
        "http_status": check.http_status,
        "detail": check.detail,
    }
    session.execute(
        insert(ProviderStatus)
        .values(provider=Provider.UPSTOX, **values)
        .on_conflict_do_update(index_elements=[ProviderStatus.provider], set_=values)
    )


def _log(check: LoginCheck) -> None:
    expires_on = check.expires_at.astimezone(IST).date() if check.expires_at else None
    extra = {
        "status": check.status,
        "expires_on": expires_on,
        "days_left": check.days_left,
        "http_status": check.http_status,
    }
    log.info("Upstox login checked", extra=extra)
    if check.days_left in REMINDER_DAYS:
        days = check.days_left
        when = "today" if days == 0 else f"in {days} day{'' if days == 1 else 's'}"
        log.warning(
            "Upstox login expires on %s, %s. Generate a new Analytics Token on the Upstox "
            "developer page, replace the token file on the server, then run the check.",
            expires_on,
            when,
            extra=extra,
        )


def run_check(
    context: JobContext,
    settings: Settings,
    *,
    transport: httpx2.BaseTransport | None = None,
    limiter: RateLimiter | None = None,
) -> int:
    check = check_login(settings, context.started_at, transport=transport, limiter=limiter)
    # Committed on its own, so a check that fails the run still shows on the Connections card.
    with Session(context.engine) as session:
        record(session, check)
        session.commit()
    _log(check)
    if check.status in FAILING:
        raise UpstoxCheckFailedError(f"Upstox login {check.status}: {check.detail}")
    return 1


def upstox_token_check(context: JobContext) -> int:
    return run_check(context, Settings())
