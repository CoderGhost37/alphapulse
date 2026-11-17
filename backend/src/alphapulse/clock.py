from collections.abc import Callable
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# Code that reads the time takes a Clock, so tests pass a fixed one instead of patching.
Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)
