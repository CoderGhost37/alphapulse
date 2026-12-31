"""Today's circuit limits of the followed names, for the feed. The socket does not carry them, so
they come from Upstox's full quote route: one request for every name, through the client's limiter.

The first read of a day is just after the open. Another is made only when a name was not in the
last one, or when a price is near or past a limit, which the exchange may have moved. No two
attempts are closer than `EVERY`. They are `RATE_LIMITED` apart when the first was refused with a
429 or no answer to it is known: a timeout, a lost connection, a feed that died waiting. A day has
at most `A_DAY`.

Redis keeps the count and the wait, so a restarted feed goes on from them. Redis itself saves
nothing, so its own restart loses them. The day's record is therefore started before the open, and
one missing while the market is open counts as lost: the feed assumes every attempt the day so far
had room for was made, the last of them refused just now.
"""

import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal

from alphapulse.clock import IST
from alphapulse.live import Band, CircuitRead, CircuitSide, LiveReader, LiveWriter, Quote, Symbol
from alphapulse.market_calendar import Calendar
from alphapulse.upstox.client import CircuitLimits
from alphapulse.upstox.errors import UpstoxError, UpstoxRateLimitedError, UpstoxUnansweredError

log = logging.getLogger(__name__)

EVERY = timedelta(minutes=15)
RATE_LIMITED = timedelta(minutes=60)
# A regular session's 375 minutes hold 25 attempts `EVERY` apart. A longer special one gets no more.
A_DAY = 25
# A price this share of a limit away or closer may be about to move the limit.
NEAR = Decimal("0.01")
# How often a day past its wait looks again for a reason to ask.
LOOK = timedelta(seconds=30)

ReadLimits = Callable[[Sequence[str]], Mapping[str, CircuitLimits]]


class Circuits:
    def __init__(self, reader: LiveReader, writer: LiveWriter, read: ReadLimits) -> None:
        self._writer = writer
        self._ask = read
        self._read = reader.circuits()
        self._look_at: datetime | None = None

    def side(
        self, symbol: Symbol, price: Decimal, traded_at: datetime | None
    ) -> CircuitSide | None:
        """The limit a trade was at. A price past a limit means the limit has moved since it was
        read, so nothing is said of it.
        """
        found = self._read
        if symbol.kind != "isin" or found is None or traded_at is None:
            return None
        if traded_at.astimezone(IST).date() != found.day:
            return None
        band = found.bands.get(symbol.code)
        if band is None:
            return None
        return "upper" if price == band.upper else "lower" if price == band.lower else None

    def prepare(self, calendar: Calendar, now: datetime) -> None:
        """Start the day's record, whether or not the socket is up. Before the open it has no
        attempt; without one while the market is open, see the module's account of a loss.
        """
        today = now.astimezone(IST).date()
        if self._read is not None and self._read.day == today:
            return
        session = calendar.session(today)
        if session is None or now >= session.closes_at:
            return
        if now < session.opens_at:
            self._keep(CircuitRead(day=today, next_at=session.opens_at, tries=0))
            return
        most = min((now - session.opens_at) // EVERY + 1, A_DAY)
        log.warning("no record of today's circuit limit reads, next try in %s", RATE_LIMITED)
        self._keep(CircuitRead(day=today, next_at=now + RATE_LIMITED, tries=most))

    def refresh(
        self,
        symbols: Collection[Symbol],
        quotes: Callable[[], Mapping[Symbol, Quote]],
        calendar: Calendar,
        now: datetime,
    ) -> bool:
        """Read the limits if they are due. True when there are new ones."""
        session = calendar.session_at(now)
        if session is None or (self._look_at is not None and now < self._look_at):
            return False
        self._look_at = now + LOOK
        found = self._read
        if found is None or found.day != session.day:
            return False
        if now < found.next_at or found.tries >= A_DAY:
            return False
        isins = sorted(s.code for s in symbols if s.kind == "isin")
        if not isins or (found.asked.issuperset(isins) and not _near(found, quotes())):
            return False
        # Written before the request, with the longer wait: a feed that dies in it cannot say on
        # its return whether the answer was a 429.
        found = found.model_copy(update={"next_at": now + RATE_LIMITED, "tries": found.tries + 1})
        self._keep(found)
        try:
            limits = self._ask(isins)
        except UpstoxError as error:
            maybe_limited = isinstance(error, UpstoxRateLimitedError | UpstoxUnansweredError)
            wait = RATE_LIMITED if maybe_limited else EVERY
            log.warning("no circuit limits, next try in %s: %s", wait, error)
            self._keep(found.model_copy(update={"next_at": now + wait}))
            return False
        self._keep(
            CircuitRead(
                day=session.day,
                next_at=now + EVERY,
                tries=found.tries,
                asked=frozenset(isins),
                bands={i: Band(lower=b.lower, upper=b.upper) for i, b in limits.items()},
            )
        )
        return True

    def _keep(self, read: CircuitRead) -> None:
        self._writer.write_circuits(read)
        self._read = read


def _near(read: CircuitRead, quotes: Mapping[Symbol, Quote]) -> bool:
    for symbol, quote in quotes.items():
        band = read.bands.get(symbol.code) if symbol.kind == "isin" else None
        if band and not band.lower * (1 + NEAR) < quote.price < band.upper * (1 - NEAR):
            return True
    return False
