"""The single-user login: the password hash, browser sessions and the failed-login throttle.

The password is hashed with scrypt (n = 2^15, r = 8, p = 1, a 16-byte salt and a 64-byte key)
from the standard library, so no new dependency holds the secret path. A session is a random
32-byte token in a cookie; only its SHA-256 is stored, so a database dump cannot be replayed.
"""

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from sqlalchemy import CursorResult, Delete, delete, func, select
from sqlalchemy.orm import Session

from alphapulse.models import AuditLog, AuthCredential, AuthFailure, AuthSession

COOKIE_NAME = "alphapulse_session"
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024
SESSION_LIFETIME = timedelta(days=30)
# A request extends its session at most this often, so reads do not write on every call.
SESSION_SLIDE_EVERY = timedelta(hours=1)
FAILURE_LIMIT = 5
FAILURE_WINDOW = timedelta(minutes=15)
LOCKOUT = timedelta(minutes=15)
NO_PASSWORD = "Set a password with `alphapulse auth set-password`."  # noqa: S105 (a message)

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**15, 8, 1
_SALT_BYTES, _KEY_BYTES = 16, 64
# scrypt needs 128 * n * r bytes (32 MiB here), just over OpenSSL's default ceiling.
_SCRYPT_MAXMEM = 64 * 1024 * 1024
_CREDENTIAL_ID = 1


class PasswordRuleError(ValueError):
    """The new password breaks a rule. The message says which."""


class NoPasswordError(Exception):
    """No password has been set yet."""


class WrongPasswordError(Exception):
    """The password did not match."""


class LockedOutError(Exception):
    """Logins are refused until `until`."""

    def __init__(self, until: datetime, now: datetime) -> None:
        super().__init__(f"logins are refused until {until.isoformat()}")
        self.until = until
        self.remaining = until - now


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordRuleError(f"The password needs at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordRuleError(f"The password can have at most {MAX_PASSWORD_LENGTH} characters.")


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


def status(db: Session, now: datetime) -> Status:
    credential = db.get(AuthCredential, _CREDENTIAL_ID)
    live = db.scalar(select(func.count()).where(AuthSession.expires_at > now)) or 0
    locked = credential.locked_until if credential else None
    return Status(
        password_set=credential is not None,
        password_set_at=credential.set_at if credential else None,
        live_sessions=live,
        locked_until=locked if locked and locked > now else None,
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


def log_in(
    db: Session, password: str, client: Client, now: datetime, replacing: str | None = None
) -> str:
    """Checks the password under the throttle and returns a new session's token, ending the
    session `replacing` names on success. Commits.

    The credential row is locked first, so concurrent attempts are checked one at a time and
    each sees the failures before it; parallel guesses cannot outrun the limit.
    """
    credential = db.get(AuthCredential, _CREDENTIAL_ID, with_for_update=True)
    if credential is None:
        raise NoPasswordError
    if credential.locked_until is not None and credential.locked_until > now:
        raise LockedOutError(credential.locked_until, now)

    if verify_password(password, credential.password_hash):
        credential.locked_until = None
        db.execute(delete(AuthFailure))
        db.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
        if replacing:
            old = _token_hash(replacing)
            db.execute(delete(AuthSession).where(AuthSession.token_sha256 == old))
        token = _new_session(db, now)
        _audit(db, "user", "auth.login", client.details())
        db.commit()
        return token

    db.execute(delete(AuthFailure).where(AuthFailure.failed_at <= now - FAILURE_WINDOW))
    db.add(AuthFailure(failed_at=now, client=(client.address or "")[:200] or None))
    db.flush()
    failures = db.scalar(select(func.count()).select_from(AuthFailure)) or 0
    _audit(db, "login", "auth.login_failed", {**client.details(), "failures": failures})
    if failures >= FAILURE_LIMIT:
        credential.locked_until = now + LOCKOUT
        db.execute(delete(AuthFailure))
        _audit(
            db,
            "login",
            "auth.locked_out",
            {**client.details(), "until": credential.locked_until.isoformat()},
        )
        db.commit()
        raise LockedOutError(credential.locked_until, now)
    db.commit()
    raise WrongPasswordError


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
