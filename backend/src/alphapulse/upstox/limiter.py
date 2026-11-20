import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from alphapulse.clock import Clock, utc_now


@dataclass(frozen=True)
class Window:
    seconds: int
    documented: int

    @property
    def capacity(self) -> int:
        return self.documented // 2

    @property
    def per_second(self) -> float:
        return self.capacity / self.seconds


# Upstox's documented limits for standard APIs, per API and per user.
UPSTOX_WINDOWS = (Window(1, 50), Window(60, 500), Window(1800, 2000))


@dataclass
class _Bucket:
    balance: float
    refilled_at: float


class RateLimiter:
    """Token buckets per named bucket, at half each documented limit. A bucket of capacity N
    refilling N per window lets at most 2N through in any sliding window, which is the documented
    limit, so half is safe whether Upstox counts fixed or sliding windows. Upstox limits each API
    separately, so each route has its own bucket unless its `RouteSpec` names a shared one.
    """

    def __init__(
        self, windows: Sequence[Window], *, clock: Clock, sleep: Callable[[float], None]
    ) -> None:
        self._windows = tuple(windows)
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[_Bucket, ...]] = {}

    def acquire(self, name: str) -> None:
        with self._lock:
            now = self._clock().timestamp()
            buckets = self._buckets.setdefault(
                name, tuple(_Bucket(float(w.capacity), now) for w in self._windows)
            )
            wait = 0.0
            for window, bucket in zip(self._windows, buckets, strict=True):
                elapsed = max(0.0, now - bucket.refilled_at)
                bucket.balance = min(
                    float(window.capacity), bucket.balance + elapsed * window.per_second
                )
                bucket.refilled_at = now
                bucket.balance -= 1
                if bucket.balance < 0:
                    wait = max(wait, -bucket.balance / window.per_second)
        if wait > 0:
            self._sleep(wait)


PROCESS_LIMITER = RateLimiter(UPSTOX_WINDOWS, clock=utc_now, sleep=time.sleep)
