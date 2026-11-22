"""Each broker connection's state for the System screen's Connections card: Upstox's from the
latest `upstox_token_check`, Groww's from the latest `groww_holdings` sync. This process never
reads a token or calls a provider.
"""

from enum import StrEnum

from fastapi import APIRouter
from pydantic import BaseModel, Field

from alphapulse.models import ProviderStatus
from alphapulse.models.enums import LoginStatus, Provider
from alphapulse.system_api import Db, IstDatetime
from alphapulse.upstox.token_check import days_left

CHECK_JOBS = {Provider.UPSTOX: "upstox_token_check", Provider.GROWW: "groww_holdings"}


class ConnectionState(StrEnum):
    """A login check's status, or why there is none."""

    OK = LoginStatus.OK.value
    EXPIRING = LoginStatus.EXPIRING.value
    EXPIRED = LoginStatus.EXPIRED.value
    REJECTED = LoginStatus.REJECTED.value
    NEEDS_APPROVAL = LoginStatus.NEEDS_APPROVAL.value
    MISSING = LoginStatus.MISSING.value
    UNREADABLE = LoginStatus.UNREADABLE.value
    UNCONFIRMED = LoginStatus.UNCONFIRMED.value
    NEVER_CHECKED = "never_checked"


class ConnectionOut(BaseModel):
    provider: Provider
    state: ConnectionState
    checked_at: IstDatetime | None
    expires_at: IstDatetime | None = Field(
        description="When the login expires, as the provider states it. For Groww, the access "
        "token the latest sync minted and dropped."
    )
    days_left: int | None = Field(
        description="IST calendar days from the check to the expiry: 0 on the expiry day, "
        "negative after it."
    )
    http_status: int | None = Field(description="What the provider answered the check.")
    detail: str | None = Field(description="Why the state is not ok, or what a sync left out.")
    check_job: str = Field(description="The job that checks this login, to run it now.")
    synced_at: IstDatetime | None = Field(
        description="The last sync that read the holdings. Null for Upstox, or before one."
    )
    holdings: int | None = Field(description="How many holdings that sync read.")


class ConnectionsOut(BaseModel):
    connections: list[ConnectionOut]


def _connection(provider: Provider, row: ProviderStatus | None) -> ConnectionOut:
    if row is None:
        return ConnectionOut(
            provider=provider,
            state=ConnectionState.NEVER_CHECKED,
            checked_at=None,
            expires_at=None,
            days_left=None,
            http_status=None,
            detail=None,
            check_job=CHECK_JOBS[provider],
            synced_at=None,
            holdings=None,
        )
    return ConnectionOut(
        provider=provider,
        state=ConnectionState(row.status.value),
        checked_at=row.checked_at,
        expires_at=row.expires_at,
        days_left=days_left(row.expires_at, row.checked_at) if row.expires_at else None,
        http_status=row.http_status,
        detail=row.detail,
        check_job=CHECK_JOBS[provider],
        synced_at=row.synced_at,
        holdings=row.holdings,
    )


router = APIRouter(prefix="/api")


@router.get("/connections", tags=["connections"])
def list_connections(db: Db) -> ConnectionsOut:
    return ConnectionsOut(
        connections=[
            _connection(provider, db.get(ProviderStatus, provider)) for provider in CHECK_JOBS
        ]
    )
