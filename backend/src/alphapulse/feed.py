"""The feed process: one Upstox market data socket for the market strip's indices, the held and
watched names and the stocks on Today, writing each name's latest quote to Redis and
closed watchlist bars to Postgres.

One thread and one state machine, advanced only by `Feed.step()`. Time comes only from the
clock, and a step blocks only in a socket read or in `wait`, so a test steps the feed with a
fixed clock and never sleeps through a backoff or a market open.
"""

import logging
import signal
import threading
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from redis import Redis
from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from alphapulse.circuits import Circuits, ReadLimits
from alphapulse.clock import Clock, utc_now
from alphapulse.daily.store import called_isins
from alphapulse.db import create_db_engine
from alphapulse.intraday_bars import IntradayBars
from alphapulse.live import (
    Backoff,
    Connecting,
    FeedStatus,
    Halted,
    Idle,
    Live,
    LiveReader,
    LiveWriter,
    Phase,
    Quote,
    Symbol,
)
from alphapulse.market_calendar import Calendar
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import Instrument, WatchlistEntry
from alphapulse.news.store import held_instruments
from alphapulse.rules.live_stops import LiveStops
from alphapulse.settings import Settings
from alphapulse.upstox.client import CircuitLimits, open_client
from alphapulse.upstox.errors import UpstoxLoginMissingError, UpstoxLoginRejectedError
from alphapulse.upstox.feed_wire import FeedFrame, FrameKind, SegmentStatus
from alphapulse.upstox.keys import EquityKey
from alphapulse.upstox.login import AnalyticsLogin, read_login
from alphapulse.upstox.market_feed import FEED_URL, FeedDroppedError, MarketFeed, open_feed
from alphapulse.upstox.market_indices import MARKET_INDICES

log = logging.getLogger(__name__)

HELD_CAP = 50
WATCHED_CAP = 50
# Upstox allows 2 sockets a user, and on a socket 2,000 instruments a mode when modes are mixed.
# The feed opens one socket and follows at most these three caps and the indices.
TODAY_CAP = 50
# 09:00 for a 09:15 open. The tail covers the post-close session: the snapshot captured on
# 21 Nov 2026 had trades stamped 15:59:39 and 16:00:00 IST.
LEAD = timedelta(minutes=15)
TAIL = timedelta(minutes=35)
REFRESH = timedelta(seconds=30)
HEARTBEAT = timedelta(seconds=5)
BACKOFF = tuple(timedelta(seconds=s) for s in (1, 2, 5, 10, 30, 60))
BACKOFF_RESET = timedelta(seconds=60)
HALTED_RETRY = timedelta(minutes=5)
SNAPSHOT_WAIT = timedelta(seconds=10)
# The six indices tick many times a second while the market is open, so silence is a fault.
STALL = timedelta(seconds=30)
RATE_WINDOW = timedelta(seconds=60)
TICK = 1.0
# Short, since the feed reads no frame while it waits for the circuit limits.
LIMITS_TIMEOUT = 5.0


@dataclass(frozen=True)
class Watch:
    """What to follow, read from Postgres: Upstox key to Symbol, indices first."""

    keys: dict[str, Symbol]
    indices: int
    held: int
    watched: int
    # Stocks on Today that the lots and the watchlist miss: its buys, which the rule caps at its
    # buy rank, and shares Groww shows before his trades are imported.
    today: int
    left_out: int
    calendar: Calendar
    intraday_ids: dict[str, int]


def load_watch(session: Session) -> Watch:
    held = list(
        session.scalars(
            select(Instrument.isin)
            .where(Instrument.id.in_(held_instruments()))
            .order_by(Instrument.isin)
        )
    )
    watchlist = {
        isin: instrument_id
        for isin, instrument_id in session.execute(
            select(Instrument.isin, Instrument.id)
            .join(WatchlistEntry, WatchlistEntry.instrument_id == Instrument.id)
            .where(WatchlistEntry.removed_at.is_(None))
            .order_by(WatchlistEntry.added_at, Instrument.isin)
        )
    }
    watched = [isin for isin in watchlist if isin not in held]
    keys = {index.key.wire(): Symbol("index", index.code) for index in MARKET_INDICES}
    for isin in held[:HELD_CAP] + watched[:WATCHED_CAP]:
        keys[EquityKey(isin).wire()] = Symbol("isin", isin)
    before = len(keys)
    called = called_isins(session)
    more = [isin for isin in called if EquityKey(isin).wire() not in keys]
    for isin in more[:TODAY_CAP]:
        keys[EquityKey(isin).wire()] = Symbol("isin", isin)
    followed = {symbol.code for symbol in keys.values() if symbol.kind == "isin"}
    return Watch(
        keys=keys,
        indices=len(MARKET_INDICES),
        held=min(len(held), HELD_CAP),
        watched=min(len(watched), WATCHED_CAP),
        today=len(keys) - before,
        left_out=len({*held, *watched, *called} - followed),
        calendar=load_calendar(session),
        intraday_ids={
            key: watchlist[symbol.code]
            for key, symbol in keys.items()
            if symbol.kind == "isin" and symbol.code in watchlist
        },
    )


def feed_window(calendar: Calendar, now: datetime) -> tuple[datetime, datetime]:
    """The window that holds `now`, or else the next one: from LEAD before a session opens
    to TAIL after it closes, so a special session moves the window with its own times.
    """
    session = calendar.next_session(now - TAIL)
    return session.opens_at - LEAD, session.closes_at + TAIL


@dataclass
class Socket:
    feed: MarketFeed
    opened_at: datetime
    priming: bool  # outside the window, to fill quotes Redis lacks; closes after the snapshot
    subscribed: dict[str, Symbol] = field(default_factory=dict)
    full: set[str] = field(default_factory=set)
    snapshot_due: datetime | None = None
    live_since: datetime | None = None
    last_frame_at: datetime | None = None


State = Idle | Connecting | Backoff | Halted | Socket


class Feed:
    def __init__(
        self,
        engine: Engine,
        redis: Redis,
        login_file: Path | None,
        clock: Clock,
        wait: Callable[[float], object],
        read_limits: ReadLimits,
        url: str = FEED_URL,
        read_timeout: float = TICK,
    ) -> None:
        self._engine = engine
        self._bars = IntradayBars(engine)
        self._stops = LiveStops(engine)
        self._writer = LiveWriter(redis)
        self._reader = LiveReader(redis)
        self._circuits = Circuits(self._reader, self._writer, read_limits)
        self._login_file = login_file
        self._clock = clock
        self._wait = wait
        self._url = url
        self._read_timeout = read_timeout
        started = clock()
        self._state: State = Idle(next_at=started)
        with Session(engine) as session:
            self._watch = load_watch(session)
            self._stops.refresh(session, self._watch.keys.values())
        self._refresh_at = started
        self._unpriced: set[Symbol] = set()
        self._primed: set[Symbol] = set()
        self._failures = 0
        self._reconnects = 0
        self._nse: SegmentStatus | None = None
        self._last_frame_at: datetime | None = None
        self._recent: deque[tuple[datetime, int]] = deque()
        self._written: Phase | None = None
        self._since = started
        self._status_due = started

    def step(self) -> None:
        now = self._clock()
        if now >= self._refresh_at:
            self._refresh(now)
        match self._state:
            case Socket() as socket:
                self._step_socket(socket, now)
            case Backoff(retry_at=retry_at) | Halted(retry_at=retry_at) if now < retry_at:
                self._wait(TICK)
            case _:
                self._step_closed(now)
        now = self._clock()
        self._write_status(now)
        self._circuits.prepare(self._watch.calendar, now)
        self._read_circuits(now)
        self._bars.flush(now)
        self._stops.flush(now)

    def close(self) -> None:
        """Close the socket and clear the status, so a clean stop reads as not running."""
        if isinstance(self._state, Socket):
            self._state.feed.close()
        self._writer.clear_status()
        now = self._clock()
        self._bars.flush(now, force=True)
        self._stops.flush(now, force=True)

    def _refresh(self, now: datetime) -> None:
        try:
            with Session(self._engine) as session:
                watch = load_watch(session)
                self._stops.refresh(session, watch.keys.values())
                self._watch = watch
        except SQLAlchemyError:
            log.warning("could not read what the feed follows; keeping the last", exc_info=True)
        self._refresh_at = now + REFRESH
        wanted = set(self._watch.keys.values())
        self._writer.keep_only(wanted)
        self._unpriced = wanted - set(self._reader.quotes())

    def _read_circuits(self, now: datetime) -> None:
        """Only on a live socket with no snapshot due, so a slow answer is not taken for a drop."""
        match self._state:
            case Socket(priming=False, live_since=datetime(), snapshot_due=None):
                pass
            case _:
                return
        watch = self._watch
        if not self._circuits.refresh(
            watch.keys.values(), self._reader.quotes, watch.calendar, now
        ):
            return
        # A stock locked at its limit may not trade again, so its last quote is marked now.
        marked = {
            symbol: quote.model_copy(update={"circuit": side})
            for symbol, quote in self._reader.quotes().items()
            if (side := self._circuits.side(symbol, quote.price, quote.traded_at)) != quote.circuit
        }
        self._writer.write_quotes(marked, snapshot=False)

    def _step_closed(self, now: datetime) -> None:
        login = self._login(now)
        if isinstance(login, str):
            self._halt(now, login)
            return
        opens, closes = feed_window(self._watch.calendar, now)
        if opens <= now < closes:
            self._primed.clear()
            self._open(login, now, priming=False)
        elif self._unpriced - self._primed:
            self._open(login, now, priming=True)
        else:
            self._state = Idle(next_at=opens)
            self._wait(TICK)

    def _login(self, now: datetime) -> AnalyticsLogin | str:
        """The login, or why there is none."""
        if self._login_file is None:
            return "UPSTOX_ANALYTICS_TOKEN_FILE is not set"
        try:
            login = read_login(self._login_file)
        except UpstoxLoginMissingError as error:
            return str(error)
        if login.expired(now):
            return f"the Upstox login expired at {login.expires_at:%Y-%m-%d %H:%M} UTC"
        return login

    def _halt(self, now: datetime, detail: str) -> None:
        if not isinstance(self._state, Halted):
            log.warning("feed halted: %s", detail)
        self._state = Halted(retry_at=now + HALTED_RETRY, detail=detail)

    def _back_off(self, now: datetime, detail: str) -> None:
        self._bars.disconnect()
        delay = BACKOFF[min(self._failures, len(BACKOFF) - 1)]
        self._failures += 1
        self._reconnects += 1
        log.warning("feed dropped, retrying in %ss: %s", delay.seconds, detail)
        self._state = Backoff(retry_at=now + delay, detail=detail)

    def _open(self, login: AnalyticsLogin, now: datetime, *, priming: bool) -> None:
        self._state = Connecting()
        self._write_status(now)
        try:
            feed = open_feed(login, self._url)
        except UpstoxLoginRejectedError as error:
            self._halt(self._clock(), str(error))
            return
        except FeedDroppedError as error:
            self._back_off(self._clock(), str(error))
            return
        if priming:
            self._primed |= self._unpriced
        self._state = Socket(feed, opened_at=self._clock(), priming=priming)

    def _close(self, socket: Socket) -> None:
        socket.feed.close()
        self._bars.disconnect()
        self._state = Idle(next_at=feed_window(self._watch.calendar, self._clock())[0])

    def _step_socket(self, socket: Socket, now: datetime) -> None:
        opens, closes = feed_window(self._watch.calendar, now)
        if not socket.priming and not opens <= now < closes:
            self._close(socket)
            return
        try:
            self._reconcile(socket, now)
            frame = socket.feed.read(self._read_timeout)
        except FeedDroppedError as error:
            socket.feed.close()
            self._back_off(self._clock(), str(error))
            return
        now = self._clock()
        if frame is not None:
            self._take(socket, frame, now)
            if socket.priming and frame.kind is FrameKind.SNAPSHOT:
                self._close(socket)
                return
        fault = self._fault(socket, now)
        if fault:
            socket.feed.close()
            self._back_off(now, fault)
        elif socket.live_since and now - socket.live_since >= BACKOFF_RESET:
            self._failures = 0

    def _reconcile(self, socket: Socket, now: datetime) -> None:
        wanted = self._watch.keys
        leaving = socket.subscribed.keys() - wanted.keys()
        joining = wanted.keys() - socket.subscribed.keys()
        if leaving:
            socket.feed.unsubscribe(leaving)
        if joining:
            socket.feed.subscribe(joining)
            socket.snapshot_due = now + SNAPSHOT_WAIT
        full = set() if socket.priming else set(self._watch.intraday_ids)
        if upgrade := full - socket.full:
            socket.feed.set_full(upgrade, enabled=True)
        if downgrade := (socket.full - full) & wanted.keys():
            socket.feed.set_full(downgrade, enabled=False)
        if full != socket.full:
            self._bars.keep_only(set(self._watch.intraday_ids.values()) if full else set())
        socket.full = full
        socket.subscribed = dict(wanted)

    def _take(self, socket: Socket, frame: FeedFrame, now: datetime) -> None:
        socket.last_frame_at = self._last_frame_at = now
        if frame.kind is FrameKind.MARKET_INFO:
            self._nse = frame.segments.get("NSE_EQ", self._nse)
            return
        quotes = {
            (symbol := socket.subscribed[key]): Quote(
                price=ltpc.price,
                previous_close=ltpc.previous_close,
                traded_at=ltpc.traded_at,
                quantity=ltpc.quantity,
                circuit=self._circuits.side(symbol, ltpc.price, ltpc.traded_at),
            )
            for key, ltpc in frame.quotes.items()
            if key in socket.subscribed
        }
        self._writer.write_quotes(quotes, snapshot=frame.kind is FrameKind.SNAPSHOT)
        if not socket.priming:
            self._bars.take(frame, self._watch.intraday_ids, self._watch.calendar, now)
            self._stops.take(quotes, self._watch.calendar, now)
        self._unpriced -= quotes.keys()
        self._recent.append((now, len(quotes)))
        if frame.kind is FrameKind.SNAPSHOT:
            socket.snapshot_due = None
            socket.live_since = socket.live_since or now

    def _fault(self, socket: Socket, now: datetime) -> str | None:
        if socket.snapshot_due and now >= socket.snapshot_due:
            return f"no snapshot within {SNAPSHOT_WAIT.seconds} s of a subscribe"
        session = self._watch.calendar.session_at(now)
        if session is None:
            return None
        silent_since = max(socket.last_frame_at or socket.opened_at, session.opens_at)
        if now - silent_since >= STALL:
            return f"no frame for {STALL.seconds} s while the market is open"
        return None

    def _phase(self) -> Phase:
        match self._state:
            case Socket(live_since=None):
                return Connecting()
            case Socket():
                return Live()
            case phase:
                return phase

    def _write_status(self, now: datetime) -> None:
        phase = self._phase()
        if phase == self._written and now < self._status_due:
            return
        if type(phase) is not type(self._written):
            self._since = now
        while self._recent and now - self._recent[0][0] >= RATE_WINDOW:
            self._recent.popleft()
        watch = self._watch
        self._writer.write_status(
            FeedStatus(
                phase=phase,
                since=self._since,
                written_at=now,
                indices=watch.indices,
                held=watch.held,
                watched=watch.watched,
                today=watch.today,
                left_out=watch.left_out,
                nse=self._nse,
                last_frame_at=self._last_frame_at,
                quotes_last_minute=sum(count for _, count in self._recent),
                reconnects=self._reconnects,
            )
        )
        self._written = phase
        self._status_due = now + HEARTBEAT


def run(settings: Settings) -> None:
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    def read_limits(isins: Sequence[str]) -> Mapping[str, CircuitLimits]:
        with open_client(settings, timeout=LIMITS_TIMEOUT) as client:
            return client.circuit_limits(isins)

    engine = create_db_engine(settings)
    redis = Redis.from_url(settings.redis_url, socket_timeout=5)
    login_file = settings.upstox_analytics_token_file
    feed = Feed(engine, redis, login_file, utc_now, stop.wait, read_limits)
    log.info("feed started")
    try:
        while not stop.is_set():
            feed.step()
    finally:
        feed.close()
        redis.close()
        engine.dispose()
    log.info("feed stopped")
