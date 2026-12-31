"""The wait between reads of the circuit limits, by what became of the HTTP request. The rest of
the read is in tests/test_feed.py, through the feed.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta

import httpx2
import pytest
from redis import Redis
from test_upstox_client import Harness, harness

from alphapulse.circuits import Circuits
from alphapulse.clock import IST
from alphapulse.live import LiveReader, LiveWriter, Symbol
from alphapulse.market_calendar import Calendar
from alphapulse.upstox.client import CircuitLimits

__all__ = ["harness"]

MONDAY = date(2026, 11, 23)
OPEN = datetime(2026, 11, 23, 9, 15, tzinfo=IST)
RELIANCE = Symbol("isin", "INE002A01018")

Answer = Callable[[httpx2.Request], httpx2.Response]


def lost(error: type[httpx2.TransportError]) -> Answer:
    def answer(request: httpx2.Request) -> httpx2.Response:
        raise error("lost", request=request)

    return answer


def status(code: int) -> Answer:
    return lambda _: httpx2.Response(code, content=b"{}")


@pytest.mark.parametrize(
    ("answer", "minutes"),
    [
        (lost(httpx2.ReadTimeout), 60),
        (lost(httpx2.ConnectTimeout), 60),
        (lost(httpx2.ReadError), 60),
        (lost(httpx2.RemoteProtocolError), 60),
        (status(429), 60),
        (status(503), 15),
        (status(404), 15),
    ],
    ids=["read timeout", "connect timeout", "read error", "cut off", "429", "503", "404"],
)
def test_only_an_answer_that_is_not_a_429_shortens_the_wait_even_across_a_restart(
    harness: Harness, redis: Redis, answer: Answer, minutes: int
) -> None:
    calendar = Calendar.of()
    reader = LiveReader(redis)
    harness.now = OPEN
    harness.upstox.answer = answer

    def read(isins: Sequence[str]) -> Mapping[str, CircuitLimits]:
        with harness.client() as client:
            return client.circuit_limits(isins)

    def restarted_at(now: datetime) -> int:
        """How many requests Upstox has had once a feed started at `now` has looked."""
        harness.now = now
        circuits = Circuits(reader, LiveWriter(redis), read)
        circuits.prepare(calendar, now)
        circuits.refresh([RELIANCE], dict, calendar, now)
        return len(harness.upstox.requests)

    assert restarted_at(OPEN - timedelta(minutes=1)) == 0
    assert restarted_at(OPEN) == 1
    record = reader.circuits()
    assert record is not None
    assert (record.day, record.next_at, record.tries) == (
        MONDAY,
        OPEN + timedelta(minutes=minutes),
        1,
    )
    assert restarted_at(OPEN + timedelta(minutes=minutes, seconds=-1)) == 1
    assert restarted_at(OPEN + timedelta(minutes=minutes)) == 2
