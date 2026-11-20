import base64
import binascii
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from alphapulse.upstox.errors import UpstoxLoginMissingError, UpstoxLoginUnreadableError


@dataclass(frozen=True)
class AnalyticsLogin:
    expires_at: datetime
    _jwt: str = field(repr=False)

    def bearer(self) -> str:
        return f"Bearer {self._jwt}"

    def expired(self, now: datetime) -> bool:
        return now >= self.expires_at


def login_expiry(text: str) -> datetime:
    """The JWT's `exp` claim, read from its payload segment without checking the signature, which
    is Upstox's to check. Each refusal says why without quoting any part of the text.
    """
    parts = text.strip().split(".")
    if len(parts) != 3 or not all(parts):
        raise UpstoxLoginUnreadableError("the Upstox login file does not hold a JWT")
    claims_part = parts[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(claims_part + "=" * (-len(claims_part) % 4)))
    except (binascii.Error, ValueError) as error:
        raise UpstoxLoginUnreadableError(
            "the Upstox login's claims are not base64url-encoded JSON"
        ) from error
    if not isinstance(claims, dict) or "exp" not in claims:
        raise UpstoxLoginUnreadableError("the Upstox login has no exp claim")
    expires = claims["exp"]
    if isinstance(expires, bool) or not isinstance(expires, int):
        raise UpstoxLoginUnreadableError(
            "the Upstox login's expiry is not a whole number of seconds"
        )
    try:
        return datetime.fromtimestamp(expires, UTC)
    except (OverflowError, OSError, ValueError) as error:
        raise UpstoxLoginUnreadableError("the Upstox login's expiry is out of range") from error


def parse_login(text: str) -> AnalyticsLogin:
    return AnalyticsLogin(login_expiry(text), text.strip())


def read_login(path: Path) -> AnalyticsLogin:
    try:
        text = path.read_text()
    except OSError as error:
        raise UpstoxLoginMissingError(f"{path} cannot be read: {error.strerror}") from error
    return parse_login(text)
