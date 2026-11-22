"""The Groww holdings sync: log in, read the holdings, keep Groww's answer and write one
`holding_snapshot` per ISIN for the IST date.

Each run mints a new access token in memory and drops it at the end. A rerun on the same date
replaces that date's snapshots, so the latest sync of a day is the day's view. The login's
result replaces the `provider_status` row for Groww, which the Connections card reads; a
failed login keeps the last good sync's time and count there.
"""

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import httpx2
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.groww.client import (
    VISIBLE,
    ApprovalKey,
    Credentials,
    GrowwCallError,
    GrowwError,
    GrowwHolding,
    HoldingsRead,
    TotpKey,
    open_client,
    scrub,
    totp_code,
)
from alphapulse.holdings.broker import GROWW, Reconciliation, checks, groww_account
from alphapulse.jobs.job import JobContext
from alphapulse.ledger.accounts import create_account
from alphapulse.ledger.errors import InvalidEntryError, NotFoundError
from alphapulse.ledger.transactions import resolve_instrument
from alphapulse.models import Account, HoldingSnapshot, ProviderStatus
from alphapulse.models.enums import AccountKind, LoginStatus, Provider, Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

log = logging.getLogger(__name__)

JOB = "groww_holdings"
ACCOUNT_LABEL = "Main"
DETAIL_LENGTH = 500
OFF = (
    "Neither GROWW_TOTP_TOKEN_FILE and GROWW_TOTP_SECRET_FILE nor GROWW_API_KEY_FILE and "
    "GROWW_API_SECRET_FILE are set, so Groww is off."
)


class GrowwSyncFailedError(Exception):
    pass


@dataclass(frozen=True)
class LoginResult:
    status: LoginStatus
    checked_at: datetime
    detail: str | None
    expires_at: datetime | None = None
    http_status: int | None = None


@dataclass(frozen=True)
class Unknown:
    holding: GrowwHolding
    reason: str


class _UnreadError(Exception):
    def __init__(self, status: LoginStatus, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _text(path: Path) -> str:
    try:
        text = path.read_text().strip()
    except FileNotFoundError as error:
        raise _UnreadError(LoginStatus.MISSING, f"There is no file at {path}.") from error
    except (OSError, UnicodeDecodeError) as error:
        reason = error.strerror if isinstance(error, OSError) else "it is not UTF-8 text"
        raise _UnreadError(LoginStatus.UNREADABLE, f"{path} cannot be read: {reason}.") from error
    if not text:
        raise _UnreadError(LoginStatus.UNREADABLE, f"{path} is empty.")
    if not VISIBLE.fullmatch(text):
        raise _UnreadError(LoginStatus.UNREADABLE, f"{path} must hold one ASCII value.")
    return text


def read_credentials(settings: Settings, at: datetime) -> Credentials | LoginResult | None:
    """The key to log in with, the result that ends the run here, or None when Groww is off.

    The TOTP key is used when either of its files is set, because it needs no click; the
    approval key is read only without it.
    """
    totp = (settings.groww_totp_token_file, settings.groww_totp_secret_file)
    by_totp = any(path is not None for path in totp)
    key_path, secret_path = (
        totp if by_totp else (settings.groww_api_key_file, settings.groww_api_secret_file)
    )
    key_name, secret_name = (
        ("GROWW_TOTP_TOKEN_FILE", "GROWW_TOTP_SECRET_FILE")
        if by_totp
        else ("GROWW_API_KEY_FILE", "GROWW_API_SECRET_FILE")
    )
    if key_path is None and secret_path is None:
        return None
    if key_path is None or secret_path is None:
        unset = key_name if key_path is None else secret_name
        return LoginResult(LoginStatus.MISSING, at, f"{unset} is not set.")
    try:
        key, secret = _text(key_path), _text(secret_path)
    except _UnreadError as error:
        return LoginResult(error.status, at, error.detail)
    if not by_totp:
        return ApprovalKey(api_key=key, secret=secret)
    try:
        totp_code(secret, at)
    except ValueError:
        detail = f"{secret_path} must hold the base32 TOTP secret Groww showed with the token."
        return LoginResult(LoginStatus.UNREADABLE, at, detail)
    return TotpKey(api_key=key, secret=secret)


def record(session: Session, result: LoginResult, synced: int | None = None) -> None:
    """Replaces Groww's row. `synced` is the holdings count of a good sync; without it the last
    good sync's time and count stay.
    """
    values: dict[str, object] = {
        "status": result.status,
        "checked_at": result.checked_at,
        "expires_at": result.expires_at,
        "http_status": result.http_status,
        "detail": result.detail,
    }
    if synced is not None:
        values |= {"synced_at": result.checked_at, "holdings": synced}
    session.execute(
        insert(ProviderStatus)
        .values(provider=Provider.GROWW, **values)
        .on_conflict_do_update(index_elements=[ProviderStatus.provider], set_=values)
    )


def account_for_sync(session: Session, now: datetime) -> Account:
    found = groww_account(session)
    if found is not None:
        return found
    return create_account(session, AccountKind.DEMAT, GROWW, ACCOUNT_LABEL, now=now, actor=JOB)


def write_snapshots(
    session: Session,
    account: Account,
    read: HoldingsRead,
    as_of: date,
    raw_artifact_id: int | None,
    now: datetime,
) -> list[Unknown]:
    """Replaces the date's Groww snapshots for the account. Returns the holdings left out."""
    session.execute(
        delete(HoldingSnapshot).where(
            HoldingSnapshot.source == Source.GROWW,
            HoldingSnapshot.account_id == account.id,
            HoldingSnapshot.as_of == as_of,
        )
    )
    unknown = []
    for holding in read.holdings:
        try:
            instrument = resolve_instrument(session, holding.isin)
        except (NotFoundError, InvalidEntryError) as error:
            unknown.append(Unknown(holding, str(error)))
            continue
        session.add(
            HoldingSnapshot(
                source=Source.GROWW,
                account_id=account.id,
                instrument_id=instrument.id,
                as_of=as_of,
                quantity=holding.quantity,
                average_price=holding.average_price,
                fetched_at=now,
                raw_artifact_id=raw_artifact_id,
            )
        )
    session.flush()
    return unknown


def _unknown_detail(unknown: list[Unknown]) -> str | None:
    if not unknown:
        return None
    count = len(unknown)
    lines = " ".join(
        f"{item.holding.symbol} ({item.holding.isin}): {item.reason}" for item in unknown
    )
    text = f"{count} {'holding is' if count == 1 else 'holdings are'} not saved. {lines}"
    return text[:DETAIL_LENGTH]


def _fetch(
    credentials: Credentials, at: datetime, transport: httpx2.BaseTransport | None
) -> tuple[datetime, HoldingsRead] | LoginResult:
    """Logs in and reads the holdings. The access token never leaves this function."""
    expires_at = None
    secrets = [credentials.api_key, credentials.secret]
    if isinstance(credentials, TotpKey):
        secrets.append(totp_code(credentials.secret, at))
    with open_client(transport) as client:
        try:
            login = client.login(credentials, at)
            secrets.append(login.token)
            expires_at = login.expires_at
            return expires_at, client.holdings(login)
        except GrowwCallError as error:
            detail = scrub(error.detail, secrets)
            return LoginResult(error.status, at, detail, expires_at, error.http_status)
        except (GrowwError, httpx2.HTTPError, ValueError) as error:
            detail = scrub(f"Groww could not be read: {error}", secrets)
            return LoginResult(LoginStatus.UNCONFIRMED, at, detail, expires_at, None)


def _sync(context: JobContext, settings: Settings, expires_at: datetime, read: HoldingsRead) -> int:
    session, at = context.session, context.started_at
    stored = RawStore(settings.raw_data_dir).put(
        session,
        source=Source.GROWW,
        name="GET /v1/holdings/user",
        content=read.content,
        content_type="application/json",
        fetched_at=at,
    )
    account = account_for_sync(session, at)
    as_of = at.astimezone(IST).date()
    unknown = write_snapshots(session, account, read, as_of, stored.id, at)
    result = LoginResult(LoginStatus.OK, at, _unknown_detail(unknown), expires_at, 200)
    record(session, result, synced=len(read.holdings))
    counts = Counter(item.status for item in checks(session).values())
    written = len(read.holdings) - len(unknown)
    log.info(
        "Groww holdings synced",
        extra={
            "as_of": as_of,
            "holdings": len(read.holdings),
            "snapshots_written": written,
            "unknown_isins": [item.holding.isin for item in unknown],
            "reconciled": counts[Reconciliation.RECONCILED],
            "unreconciled": counts[Reconciliation.UNRECONCILED],
            "no_lots": counts[Reconciliation.NO_LOTS],
        },
    )
    for item in unknown:
        log.warning(
            "Groww holding not saved",
            extra={"isin": item.holding.isin, "symbol": item.holding.symbol, "reason": item.reason},
        )
    return written


def _record_alone(context: JobContext, result: LoginResult) -> None:
    # Committed on its own, so a run that fails still shows on the Connections card.
    with Session(context.engine) as session:
        record(session, result)
        session.commit()


def run_sync(
    context: JobContext, settings: Settings, *, transport: httpx2.BaseTransport | None = None
) -> int:
    at = context.started_at
    credentials = read_credentials(settings, at)
    if credentials is None:
        _record_alone(context, LoginResult(LoginStatus.MISSING, at, OFF))
        log.info(OFF)
        return 0
    if isinstance(credentials, LoginResult):
        fetched: tuple[datetime, HoldingsRead] | LoginResult = credentials
    else:
        fetched = _fetch(credentials, at, transport)
    if isinstance(fetched, LoginResult):
        _record_alone(context, fetched)
        log.warning("Groww sync failed", extra={"status": fetched.status, "reason": fetched.detail})
        raise GrowwSyncFailedError(f"Groww login {fetched.status}: {fetched.detail}")
    expires_at, read = fetched
    return _sync(context, settings, expires_at, read)


def groww_holdings(context: JobContext) -> int:
    return run_sync(context, Settings())
