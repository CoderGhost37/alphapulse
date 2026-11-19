import base64
import binascii
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from alphapulse.upstox.errors import UpstoxLoginMissingError


@dataclass(frozen=True)
class AnalyticsLogin:
    expires_at: datetime
    _jwt: str = field(repr=False)

    def bearer(self) -> str:
        return f"Bearer {self._jwt}"

    def expired(self, now: datetime) -> bool:
        return now >= self.expires_at


def parse_login(text: str) -> AnalyticsLogin:
    """Reads `exp` from the JWT's claims. The signature is Upstox's to check, not ours."""
    jwt = text.strip()
    parts = jwt.split(".")
    if len(parts) != 3:
        raise UpstoxLoginMissingError("the Upstox login file does not hold a JWT")
    claims_part = parts[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(claims_part + "=" * (-len(claims_part) % 4)))
        expires = claims["exp"]
    except (binascii.Error, ValueError, TypeError, KeyError) as error:
        raise UpstoxLoginMissingError("the Upstox login has no readable expiry") from error
    if not isinstance(expires, int):
        raise UpstoxLoginMissingError("the Upstox login's expiry is not a whole number of seconds")
    return AnalyticsLogin(datetime.fromtimestamp(expires, UTC), jwt)


def read_login(path: Path) -> AnalyticsLogin:
    try:
        text = path.read_text()
    except OSError as error:
        raise UpstoxLoginMissingError(f"{path} cannot be read: {error.strerror}") from error
    return parse_login(text)
