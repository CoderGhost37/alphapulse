"""The single-user login: the password hash, browser sessions and the failed-login throttle.
And the portfolio lock, a second password that the routes returning Kushagra's book need on top
of a login, so the login password can be shared without the book.

Each password is hashed with scrypt (n = 2^15, r = 8, p = 1, a 16-byte salt and a 64-byte key)
from the standard library, so no new dependency holds the secret path. A session or an unlock
is a random 32-byte token in a cookie; only its SHA-256 is stored, so a database dump cannot
be replayed.
"""

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from sqlalchemy import CursorResult, Delete, delete, func, or_, select
from sqlalchemy.orm import Session

from alphapulse.models import (
    AuditLog,
    AuthCredential,
    AuthFailure,
    AuthSession,
    PortfolioLock,
    PortfolioUnlock,
    PortfolioUnlockFailure,
)

COOKIE_NAME = "alphapulse_session"
PORTFOLIO_COOKIE_NAME = "alphapulse_portfolio"
MIN_PASSWORD_LENGTH = 12
MIN_PORTFOLIO_PASSWORD_LENGTH = 6
MAX_PASSWORD_LENGTH = 1024
SESSION_LIFETIME = timedelta(days=30)
# Fixed from the unlock: using the book does not extend it.
UNLOCK_LIFETIME = timedelta(hours=12)
# A request extends its session at most this often, so reads do not write on every call.
SESSION_SLIDE_EVERY = timedelta(hours=1)
FAILURE_LIMIT = 5
FAILURE_WINDOW = timedelta(minutes=15)
LOCKOUT = timedelta(minutes=15)
NO_PASSWORD = "Set a password with `alphapulse auth set-password`."  # noqa: S105 (a message)
NO_PORTFOLIO_LOCK = "No portfolio lock is set. Set one with `alphapulse auth set-portfolio-lock`."
# Whoever is given the login password would otherwise hold the portfolio password too.
SAME_PASSWORD = "The login password and the portfolio password must differ."  # noqa: S105

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**15, 8, 1
_SALT_BYTES, _KEY_BYTES = 16, 64
# scrypt needs 128 * n * r bytes (32 MiB here), just over OpenSSL's default ceiling.
_SCRYPT_MAXMEM = 64 * 1024 * 1024
_CREDENTIAL_ID = 1


class PasswordRuleError(ValueError):
    """The new password breaks a rule. The message says which."""


class NoPasswordError(Exception):
    """No password has been set yet."""


class NoPortfolioLockError(Exception):
    """No portfolio lock has been set, so there is nothing to unlock."""


class NoSessionError(Exception):
    """The request's session ended before its unlock could be tied to it."""


class WrongPasswordError(Exception):
    """The password did not match."""


class LockedOutError(Exception):
    """Tries at this password are refused until `until`."""

    def __init__(self, until: datetime, now: datetime) -> None:
        super().__init__(f"tries are refused until {until.isoformat()}")
        self.until = until
        self.remaining = until - now


def _check_length(password: str, minimum: int) -> None:
    if len(password) < minimum:
        raise PasswordRuleError(f"The password needs at least {minimum} characters.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordRuleError(f"The password can have at most {MAX_PASSWORD_LENGTH} characters.")


def check_password_rules(password: str) -> None:
    _check_length(password, MIN_PASSWORD_LENGTH)


def check_portfolio_password_rules(password: str) -> None:
    _check_length(password, MIN_PORTFOLIO_PASSWORD_LENGTH)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=n, r=r, p=p, maxmem=_SCRYPT_MAXMEM, dklen=length
    )


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def hash_password(password: str) -> str:
    """`scrypt$n=..,r=..,p=..$salt$key`, so a later change of parameters can still verify."""
    salt = secrets.token_bytes(_SALT_BYTES)
    key = _scrypt(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _KEY_BYTES)
    params = f"n={_SCRYPT_N},r={_SCRYPT_R},p={_SCRYPT_P}"
    return f"scrypt${params}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, encoded: str) -> bool:
    scheme, params, salt_b64, key_b64 = encoded.split("$")
    if scheme != "scrypt":
        raise ValueError(f"unknown password hash scheme {scheme!r}")
    values = dict(part.split("=") for part in params.split(","))
    expected = base64.b64decode(key_b64)
    actual = _scrypt(
        password,
        base64.b64decode(salt_b64),
        int(values["n"]),
        int(values["r"]),
        int(values["p"]),
        len(expected),
    )
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _delete(db: Session, statement: Delete) -> int:
    """Runs a delete and returns how many rows it removed."""
    result = cast(CursorResult[Any], db.execute(statement))
    return result.rowcount


def _audit(db: Session, actor: str, action: str, details: dict[str, object]) -> None:
    db.add(AuditLog(actor=actor, action=action, entity_type="auth", entity_id=None, after=details))


@dataclass(frozen=True)
class PasswordSet:
    sessions_ended: int


def set_password(
    db: Session, password: str, now: datetime, via: Literal["terminal", "stdin"]
) -> PasswordSet:
    """Writes the new hash, ends every session and clears the throttle. Commits."""
    check_password_rules(password)
    lock = db.get(PortfolioLock, _CREDENTIAL_ID)
    if lock is not None and verify_password(password, lock.password_hash):
        raise PasswordRuleError(SAME_PASSWORD)
    encoded = hash_password(password)
    credential = db.get(AuthCredential, _CREDENTIAL_ID, with_for_update=True)
    replaced = credential is not None
    if credential is None:
        db.add(AuthCredential(id=_CREDENTIAL_ID, password_hash=encoded, set_at=now))
    else:
        credential.password_hash = encoded
        credential.set_at = now
        credential.locked_until = None
    ended = _delete(db, delete(AuthSession))
    db.execute(delete(AuthFailure))
    _audit(
        db,
        "cli",
        "auth.password_set",
        {"replaced": replaced, "sessions_ended": ended, "via": via},
    )
    db.commit()
    return PasswordSet(sessions_ended=ended)


def password_is_set(db: Session) -> bool:
    return db.get(AuthCredential, _CREDENTIAL_ID) is not None


@dataclass(frozen=True)
class Status:
    password_set: bool
    password_set_at: datetime | None
    live_sessions: int
    locked_until: datetime | None
    portfolio_lock_set_at: datetime | None
    live_unlocks: int
    unlocks_refused_until: datetime | None


def status(db: Session, now: datetime) -> Status:
    credential = db.get(AuthCredential, _CREDENTIAL_ID)
    live = db.scalar(select(func.count()).where(AuthSession.expires_at > now)) or 0
    locked = credential.locked_until if credential else None
    lock = db.get(PortfolioLock, _CREDENTIAL_ID)
    unlocks = db.scalar(select(func.count()).where(PortfolioUnlock.expires_at > now)) or 0
    refused = lock.locked_until if lock else None
    return Status(
        password_set=credential is not None,
        password_set_at=credential.set_at if credential else None,
        live_sessions=live,
        locked_until=locked if locked and locked > now else None,
        portfolio_lock_set_at=lock.set_at if lock else None,
        live_unlocks=unlocks,
        unlocks_refused_until=refused if refused and refused > now else None,
    )


@dataclass(frozen=True)
class Client:
    """Where a login came from, for the audit log. `forwarded_for` is whatever the proxy (or
    the caller) put in X-Forwarded-For, so it is a hint, never an identity.
    """

    address: str | None
    forwarded_for: str | None = None

    def details(self) -> dict[str, object]:
        return {"client": self.address, "forwarded_for": self.forwarded_for}


def _new_session(db: Session, now: datetime) -> str:
    token = secrets.token_urlsafe(32)
    db.add(
        AuthSession(
            token_sha256=_token_hash(token),
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_LIFETIME,
        )
    )
    return token


@dataclass(frozen=True)
class _Gate:
    """One throttled password: where its failures are counted, and what the audit log calls
    a failure and a lock-out.
    """

    failures: type[AuthFailure] | type[PortfolioUnlockFailure]
    actor: str
    failed: str
    locked_out: str


_LOGIN = _Gate(AuthFailure, "login", "auth.login_failed", "auth.locked_out")
_PORTFOLIO = _Gate(
    PortfolioUnlockFailure, "unlock", "auth.portfolio_unlock_failed", "auth.portfolio_locked_out"
)


def _check(
    db: Session,
    gate: _Gate,
    credential: AuthCredential | PortfolioLock,
    password: str,
    client: Client,
    now: datetime,
) -> None:
    """Checks a password under its throttle. On a match it clears the throttle and returns,
    leaving the commit to the caller. Otherwise it records the failure, commits and raises.

    The caller holds the credential row's lock, so concurrent attempts are checked one at a
    time and each sees the failures before it; parallel guesses cannot outrun the limit.
    """
    if credential.locked_until is not None and credential.locked_until > now:
        raise LockedOutError(credential.locked_until, now)
    if verify_password(password, credential.password_hash):
        credential.locked_until = None
        db.execute(delete(gate.failures))
        return

    db.execute(delete(gate.failures).where(gate.failures.failed_at <= now - FAILURE_WINDOW))
    db.add(gate.failures(failed_at=now, client=(client.address or "")[:200] or None))
    db.flush()
    failures = db.scalar(select(func.count()).select_from(gate.failures)) or 0
    _audit(db, gate.actor, gate.failed, {**client.details(), "failures": failures})
    if failures >= FAILURE_LIMIT:
        credential.locked_until = now + LOCKOUT
        db.execute(delete(gate.failures))
        _audit(
            db,
            gate.actor,
            gate.locked_out,
            {**client.details(), "until": credential.locked_until.isoformat()},
        )
        db.commit()
        raise LockedOutError(credential.locked_until, now)
    db.commit()
    raise WrongPasswordError


def log_in(
    db: Session, password: str, client: Client, now: datetime, replacing: str | None = None
) -> str:
    """Checks the password under the throttle and returns a new session's token, ending the
    session `replacing` names on success. Commits.
    """
    credential = db.get(AuthCredential, _CREDENTIAL_ID, with_for_update=True)
    if credential is None:
        raise NoPasswordError
    _check(db, _LOGIN, credential, password, client, now)
    db.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
    if replacing:
        old = _token_hash(replacing)
        db.execute(delete(AuthSession).where(AuthSession.token_sha256 == old))
    token = _new_session(db, now)
    _audit(db, "user", "auth.login", client.details())
    db.commit()
    return token


@dataclass(frozen=True)
class Seen:
    """A live session, and whether this request extended it (so the cookie must be renewed)."""

    expires_at: datetime
    extended: bool


def touch_session(db: Session, token: str | None, now: datetime) -> Seen | None:
    """The live session for this token, extended when due. Commits any change."""
    if not token:
        return None
    found = db.scalar(
        select(AuthSession).where(AuthSession.token_sha256 == _token_hash(token)).with_for_update()
    )
    if found is None:
        return None
    if found.expires_at <= now:
        db.delete(found)
        db.commit()
        return None
    if now - found.last_seen_at < SESSION_SLIDE_EVERY:
        return Seen(expires_at=found.expires_at, extended=False)
    found.last_seen_at = now
    found.expires_at = now + SESSION_LIFETIME
    db.commit()
    return Seen(expires_at=found.expires_at, extended=True)


def log_out(db: Session, token: str | None, client: Client) -> bool:
    """Ends this session. Commits. False when there was no such session."""
    if not token:
        return False
    ended = _delete(db, delete(AuthSession).where(AuthSession.token_sha256 == _token_hash(token)))
    if ended == 0:
        db.rollback()
        return False
    _audit(db, "user", "auth.logout", client.details())
    db.commit()
    return True


def log_out_everywhere(db: Session, client: Client) -> int:
    """Ends every session. Commits. Returns how many ended."""
    ended = _delete(db, delete(AuthSession))
    _audit(db, "user", "auth.logout_everywhere", {**client.details(), "sessions_ended": ended})
    db.commit()
    return ended


@dataclass(frozen=True)
class PortfolioLockSet:
    unlocks_ended: int


def set_portfolio_lock(
    db: Session, password: str, now: datetime, via: Literal["terminal", "stdin"]
) -> PortfolioLockSet:
    """Writes the portfolio password's hash, ends every unlock and clears its throttle.
    Commits. From then on the book needs an unlock on top of a login.
    """
    check_portfolio_password_rules(password)
    credential = db.get(AuthCredential, _CREDENTIAL_ID)
    if credential is not None and verify_password(password, credential.password_hash):
        raise PasswordRuleError(SAME_PASSWORD)
    encoded = hash_password(password)
    lock = db.get(PortfolioLock, _CREDENTIAL_ID, with_for_update=True)
    replaced = lock is not None
    if lock is None:
        db.add(PortfolioLock(id=_CREDENTIAL_ID, password_hash=encoded, set_at=now))
    else:
        lock.password_hash = encoded
        lock.set_at = now
        lock.locked_until = None
    ended = _delete(db, delete(PortfolioUnlock))
    db.execute(delete(PortfolioUnlockFailure))
    _audit(
        db,
        "cli",
        "auth.portfolio_lock_set",
        {"replaced": replaced, "unlocks_ended": ended, "via": via},
    )
    db.commit()
    return PortfolioLockSet(unlocks_ended=ended)


def clear_portfolio_lock(db: Session) -> bool:
    """Removes the portfolio lock, so a login shows the book again. Commits. False when none
    was set.
    """
    lock = db.get(PortfolioLock, _CREDENTIAL_ID, with_for_update=True)
    if lock is None:
        return False
    db.delete(lock)
    ended = _delete(db, delete(PortfolioUnlock))
    db.execute(delete(PortfolioUnlockFailure))
    _audit(db, "cli", "auth.portfolio_lock_cleared", {"unlocks_ended": ended})
    db.commit()
    return True


@dataclass(frozen=True)
class PortfolioAccess:
    """Whether a portfolio lock is set, and until when this browser has it unlocked."""

    lock_set: bool
    unlocked_until: datetime | None

    @property
    def book_visible(self) -> bool:
        """With no lock set a login shows the book, as it did before there was a lock."""
        return not self.lock_set or self.unlocked_until is not None


def portfolio_access(
    db: Session, session_token: str | None, unlock_token: str | None, now: datetime
) -> PortfolioAccess:
    """An unlock counts only with the session it was made under, and only while both live."""
    if db.get(PortfolioLock, _CREDENTIAL_ID) is None:
        return PortfolioAccess(lock_set=False, unlocked_until=None)
    if not session_token or not unlock_token:
        return PortfolioAccess(lock_set=True, unlocked_until=None)
    until = db.scalar(
        select(PortfolioUnlock.expires_at)
        .join(AuthSession, AuthSession.id == PortfolioUnlock.auth_session_id)
        .where(
            PortfolioUnlock.token_sha256 == _token_hash(unlock_token),
            PortfolioUnlock.expires_at > now,
            AuthSession.token_sha256 == _token_hash(session_token),
            AuthSession.expires_at > now,
        )
    )
    return PortfolioAccess(lock_set=True, unlocked_until=until)


def unlock_portfolio(
    db: Session, password: str, session_token: str | None, client: Client, now: datetime
) -> str:
    """Checks the portfolio password under its own throttle and returns a new unlock's token,
    tied to the session `session_token` names and replacing that session's earlier unlock.
    Commits.
    """
    lock = db.get(PortfolioLock, _CREDENTIAL_ID, with_for_update=True)
    if lock is None:
        raise NoPortfolioLockError
    session_id = None
    if session_token:
        session_id = db.scalar(
            select(AuthSession.id).where(
                AuthSession.token_sha256 == _token_hash(session_token), AuthSession.expires_at > now
            )
        )
    if session_id is None:
        raise NoSessionError
    _check(db, _PORTFOLIO, lock, password, client, now)
    db.execute(
        delete(PortfolioUnlock).where(
            or_(PortfolioUnlock.expires_at <= now, PortfolioUnlock.auth_session_id == session_id)
        )
    )
    token = secrets.token_urlsafe(32)
    db.add(
        PortfolioUnlock(
            token_sha256=_token_hash(token),
            auth_session_id=session_id,
            created_at=now,
            expires_at=now + UNLOCK_LIFETIME,
        )
    )
    _audit(db, "user", "auth.portfolio_unlock", client.details())
    db.commit()
    return token


def lock_portfolio(db: Session, unlock_token: str | None, client: Client) -> bool:
    """Ends this browser's unlock. Commits. False when it had none."""
    if not unlock_token:
        return False
    ended = _delete(
        db, delete(PortfolioUnlock).where(PortfolioUnlock.token_sha256 == _token_hash(unlock_token))
    )
    if ended == 0:
        db.rollback()
        return False
    _audit(db, "user", "auth.portfolio_lock", client.details())
    db.commit()
    return True
