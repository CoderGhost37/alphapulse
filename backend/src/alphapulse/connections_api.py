"""Each broker connection's state for the System screen's Connections card. Upstox's is the latest
`upstox_token_check`; this process never reads a token or calls a provider.
"""

from enum import StrEnum

from fastapi import APIRouter
from pydantic import BaseModel, Field

from alphapulse.models import ProviderStatus
from alphapulse.models.enums import LoginStatus, Provider
from alphapulse.system_api import Db, IstDatetime
from alphapulse.upstox.token_check import days_left

UPSTOX_CHECK_JOB = "upstox_token_check"
GROWW_WAITS_FOR = (
    "The Groww login test (Phase 0 item 2), which needs the Groww TOTP, then the Groww login "
    "job and holdings sync (main plan items 12 and 14)."
)


class ConnectionState(StrEnum):
    """A login check's status, or why there is none."""

    OK = LoginStatus.OK.value
    EXPIRING = LoginStatus.EXPIRING.value
    EXPIRED = LoginStatus.EXPIRED.value
    REJECTED = LoginStatus.REJECTED.value
    MISSING = LoginStatus.MISSING.value
    UNREADABLE = LoginStatus.UNREADABLE.value
    UNCONFIRMED = LoginStatus.UNCONFIRMED.value
    NEVER_CHECKED = "never_checked"
    NOT_BUILT = "not_built"


class ConnectionOut(BaseModel):
    provider: Provider
    state: ConnectionState
    checked_at: IstDatetime | None
    expires_at: IstDatetime | None
    days_left: int | None = Field(
        description="IST calendar days from the check to the expiry: 0 on the expiry day, "
        "negative after it."
    )
    http_status: int | None = Field(description="What the provider answered the check.")
    detail: str | None = Field(description="Why the state is not ok.")
    check_job: str | None = Field(description="The job that checks this login, to run it now.")
    waits_for: str | None = Field(description="What a connection that is not built waits for.")


class ConnectionsOut(BaseModel):
    connections: list[ConnectionOut]


def _upstox(row: ProviderStatus | None) -> ConnectionOut:
    if row is None:
        return ConnectionOut(
            provider=Provider.UPSTOX,
            state=ConnectionState.NEVER_CHECKED,
            checked_at=None,
            expires_at=None,
            days_left=None,
            http_status=None,
            detail=None,
            check_job=UPSTOX_CHECK_JOB,
            waits_for=None,
        )
    return ConnectionOut(
        provider=Provider.UPSTOX,
        state=ConnectionState(row.status.value),
        checked_at=row.checked_at,
        expires_at=row.expires_at,
        days_left=days_left(row.expires_at, row.checked_at) if row.expires_at else None,
        http_status=row.http_status,
        detail=row.detail,
        check_job=UPSTOX_CHECK_JOB,
        waits_for=None,
    )


router = APIRouter(prefix="/api")


@router.get("/connections", tags=["connections"])
def list_connections(db: Db) -> ConnectionsOut:
    groww = ConnectionOut(
        provider=Provider.GROWW,
        state=ConnectionState.NOT_BUILT,
        checked_at=None,
        expires_at=None,
        days_left=None,
        http_status=None,
        detail=None,
        check_job=None,
        waits_for=GROWW_WAITS_FOR,
    )
    return ConnectionsOut(connections=[_upstox(db.get(ProviderStatus, Provider.UPSTOX)), groww])
