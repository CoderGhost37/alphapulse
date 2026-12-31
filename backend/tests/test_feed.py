import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import test_daily_store
import test_today_api
from conftest import FakeClock, host_limit
from ledger_seed import entry, trade
from redis import Redis
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session
from test_daily_store import ids
from test_upstox_client import fake_jwt
from upstox_feed_fake import FakeUpstox
from upstox_feed_frames import LIVE_KIND, Tick, frame, full_feed, minute_candle

from alphapulse.clock import IST
from alphapulse.feed import Feed, feed_window, load_watch
from alphapulse.live import (
    Backoff,
    Band,
    CircuitRead,
    FeedStatus,
    Idle,
    LiveReader,
    LiveWriter,
    Quote,
    Symbol,
)
from alphapulse.market_calendar import Calendar, SpecialSession
from alphapulse.models import (
    Account,
    AlertEvent,
    DailyDay,
    Instrument,
    Lot,
    MarketDay,
    PriceBar,
    Suggestion,
    Transaction,
    WatchlistEntry,
)
from alphapulse.models.enums import (
    AccountKind,
    AlertTrigger,
    AssetClass,
    MarketDayKind,
    RuleScope,
    Source,
    Timeframe,
    TransactionType,
    WatchlistBook,
    WatchlistOrigin,
)
from alphapulse.rules import store
from alphapulse.rules.conditions import Direction, PriceCross
from alphapulse.rules.store import Draft
from alphapulse.suggestions.build import build
from alphapulse.upstox.client import CircuitLimits
from alphapulse.upstox.errors import (
    UpstoxError,
    UpstoxRateLimitedError,
    UpstoxUnansweredError,
    UpstoxUnavailableError,
)
from alphapulse.upstox.market_indices import MARKET_INDICES

__all__ = ["ids"]

MONDAY = date(2026, 11, 23)
SATURDAY = date(2026, 11, 21)
RELIANCE, HDFCBANK, INFY = "INE002A01018", "INE040A01034", "INE009A01021"
INDEX_KEYS = {index.key.wire() for index in MARKET_INDICES}
INDEX_SYMBOLS = {Symbol("index", index.code) for index in MARKET_INDICES}


def ist(day: date, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=IST)


def key(isin: str) -> str:
    return f"NSE_EQ|{isin}"


def add_instrument(session: Session, isin: str) -> Instrument:
    instrument = Instrument(isin=isin, symbol=isin[-4:], name=isin, asset_class=AssetClass.EQUITY)
    session.add(instrument)
    session.flush()
    return instrument


def hold(session: Session, isin: str) -> None:
    instrument = add_instrument(session, isin)
    account = Account(kind=AccountKind.DEMAT, institution="Groww", number=isin)
    session.add(account)
    session.flush()
    buy = Transaction(
        account_id=account.id,
        instrument_id=instrument.id,
        type=TransactionType.BUY,
        source=Source.MANUAL,
        source_ref=isin,
        trade_date=date(2026, 1, 5),
        quantity=Decimal(10),
        price=Decimal(100),
        amount=Decimal(1000),
    )
    session.add(buy)
    session.flush()
    session.add(
        Lot(
            account_id=account.id,
            instrument_id=instrument.id,
            acquired_on=date(2026, 1, 5),
            original_quantity=Decimal(10),
            remaining_quantity=Decimal(10),
            unit_cost=Decimal(100),
            transaction_id=buy.id,
        )
    )


def watch(session: Session, instrument: Instrument, added_at: datetime) -> None:
    session.add(
        WatchlistEntry(
            instrument_id=instrument.id,
            book=WatchlistBook.SHORT_TERM,
            origin=WatchlistOrigin.MANUAL,
            added_at=added_at,
        )
    )


@dataclass
class FakeLimits:
    """Upstox's full quote route: the limits it has, or the error it answers with."""

    bands: dict[str, CircuitLimits] = field(default_factory=dict)
    error: UpstoxError | None = None
    asked: list[list[str]] = field(default_factory=list)

    def __call__(self, isins: Sequence[str]) -> Mapping[str, CircuitLimits]:
        self.asked.append(list(isins))
        if self.error:
            raise self.error
        return {isin: self.bands[isin] for isin in isins if isin in self.bands}


@dataclass
class Rig:
    feed: Feed
    clock: FakeClock
    upstox: FakeUpstox
    redis: Redis
    engine: Engine
    limits: "FakeLimits"

    def status(self) -> FeedStatus:
        status = LiveReader(self.redis).status()
        assert status is not None
        return status

    def phase(self) -> str:
        return self.status().phase.phase

    def prices(self) -> dict[Symbol, Decimal]:
        return {s: q.price for s, q in LiveReader(self.redis).quotes().items()}

    def step_until(self, done: Callable[[], bool], limit: int = 100) -> None:
        for _ in range(limit):
            self.feed.step()
            if done():
                return
        raise AssertionError(f"still {self.phase()} after {limit} steps")

    def until_phase(self, phase: str) -> None:
        self.step_until(lambda: self.phase() == phase)

    def advance(self, **delta: float) -> None:
        self.clock.now += timedelta(**delta)

    def trade_until(self, end: datetime, isin: str, price: float) -> None:
        """Pass time with a trade every 20 s, so silence is never taken for a drop."""
        while self.clock.now < end:
            self.advance(seconds=20)
            self.upstox.push({key(isin): traded(self.clock.now, price)})
            self.feed.step()


@pytest.fixture
def upstox() -> Iterator[FakeUpstox]:
    with FakeUpstox().running() as fake:
        fake.prices = {k: Tick(100.5) for k in INDEX_KEYS} | {
            key(RELIANCE): Tick(1377.5, quantity=25, previous_close=1375.6),
            key(HDFCBANK): Tick(990.25, quantity=5),
        }
        yield fake


@pytest.fixture
def login_file(tmp_path: Path) -> Path:
    path = tmp_path / "upstox_analytics_token"
    path.write_text(fake_jwt(datetime(2027, 6, 1, tzinfo=UTC)))
    return path


@pytest.fixture
def make_rig(
    clean_ops: Engine, redis: Redis, upstox: FakeUpstox, login_file: Path
) -> Callable[..., Rig]:
    with Session(clean_ops) as session:
        hold(session, RELIANCE)
        watch(session, add_instrument(session, HDFCBANK), ist(MONDAY, 8, 0) - timedelta(days=7))
        session.commit()

    def make(at: datetime, login: Path | None = login_file) -> Rig:
        clock, limits = FakeClock(at, step=timedelta(0)), FakeLimits()
        feed = Feed(
            clean_ops,
            redis,
            login,
            clock,
            wait=lambda _: False,
            read_limits=limits,
            url=upstox.url,
            read_timeout=0.05,
        )
        return Rig(feed, clock, upstox, redis, clean_ops, limits)

    return make


def wait_for(done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + host_limit(5)
    while not done():
        assert time.monotonic() < deadline
        time.sleep(0.01)


FOLLOWED = INDEX_SYMBOLS | {Symbol("isin", RELIANCE), Symbol("isin", HDFCBANK)}


def test_at_09_00_it_subscribes_every_followed_name_and_stores_the_snapshot(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 9, 0))
    rig.until_phase("live")

    assert rig.upstox.subscribed == {"NSE_INDEX|Nifty 50", key(RELIANCE), key(HDFCBANK)}
    prices = rig.prices()
    assert set(prices) == FOLLOWED
    assert prices[Symbol("isin", RELIANCE)] == Decimal("1377.5")
    assert prices[Symbol("index", "NIFTY 50")] == Decimal("100.5")
    status = rig.status()
    assert (status.indices, status.held, status.watched, status.left_out) == (1, 1, 1, 0)
    assert status.nse == "CLOSING_END"
    assert status.since == ist(MONDAY, 9, 0)
    assert status.quotes_last_minute == 3
    assert [h.get("Authorization") for _, h in rig.upstox.handshakes][1] is None


def test_restart_removes_cached_quotes_for_indices_no_longer_tracked(
    make_rig: Callable[..., Rig], redis: Redis
) -> None:
    cached = Quote(
        price=Decimal("100"), previous_close=None, traded_at=ist(MONDAY, 9, 0), quantity=None
    )
    retired = {Symbol("index", "SENSEX"), Symbol("index", "INDIA VIX")}
    LiveWriter(redis).write_quotes(dict.fromkeys(retired, cached), snapshot=True)

    rig = make_rig(ist(MONDAY, 9, 0))
    rig.until_phase("live")

    assert set(rig.prices()) == FOLLOWED
    assert retired.isdisjoint(rig.prices())


def test_live_frames_replace_quotes_and_count_toward_the_rate(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 10, 0))
    rig.until_phase("live")

    rig.upstox.push({key(RELIANCE): Tick(1380.05, quantity=3), "NSE_EQ|INE000000000": Tick(1)})
    rig.step_until(lambda: rig.prices()[Symbol("isin", RELIANCE)] == Decimal("1380.05"))
    rig.advance(seconds=5)
    rig.feed.step()

    assert Symbol("isin", "INE000000000") not in rig.prices()
    assert rig.status().quotes_last_minute == 4
    assert rig.status().last_frame_at == ist(MONDAY, 10, 0)


def test_before_the_window_with_every_quote_stored_it_idles_until_09_00(
    make_rig: Callable[..., Rig], redis: Redis
) -> None:
    stored = Quote(price=Decimal(1), previous_close=None, traded_at=None, quantity=None)
    LiveWriter(redis).write_quotes(dict.fromkeys(FOLLOWED, stored), snapshot=True)
    rig = make_rig(ist(MONDAY, 8, 44))
    for _ in range(3):
        rig.feed.step()

    assert rig.status().phase == Idle(next_at=ist(MONDAY, 9, 0))
    assert rig.upstox.handshakes == []


def test_after_16_05_it_closes_the_socket_and_idles_until_the_next_session(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 16, 4))
    rig.until_phase("live")
    rig.advance(minutes=1)
    rig.feed.step()

    assert rig.status().phase == Idle(next_at=ist(MONDAY + timedelta(days=1), 9, 0))
    wait_for(lambda: rig.upstox.closed == 1)
    assert set(rig.prices()) == FOLLOWED


def test_outside_the_window_it_primes_missing_quotes_once(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(SATURDAY, 23, 30))
    rig.upstox.prices.pop(key(HDFCBANK))
    rig.step_until(lambda: rig.phase() == "idle" and rig.upstox.connections == 1)
    for _ in range(3):
        rig.advance(seconds=31)
        rig.feed.step()

    assert set(rig.prices()) == FOLLOWED - {Symbol("isin", HDFCBANK)}
    assert rig.status().phase == Idle(next_at=ist(MONDAY, 9, 0))
    assert rig.upstox.connections == 1
    wait_for(lambda: rig.upstox.closed == 1)


def test_a_watchlist_change_is_reconciled_on_the_open_socket(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 15, 40))
    rig.until_phase("live")
    with Session(rig.engine) as session:
        session.execute(update(WatchlistEntry).values(removed_at=ist(MONDAY, 15, 40)))
        watch(session, add_instrument(session, INFY), ist(MONDAY, 15, 40))
        session.commit()
    rig.upstox.prices[key(INFY)] = Tick(1510.4)
    rig.advance(seconds=30)
    rig.step_until(lambda: Symbol("isin", INFY) in rig.prices())
    wait_for(lambda: len(rig.upstox.requests) == 5)
    requests = len(rig.upstox.requests)
    rig.advance(seconds=30)
    rig.feed.step()

    assert [
        (r["method"], r["data"]["mode"], r["data"]["instrumentKeys"])
        for r in rig.upstox.requests[1:]
    ] == [
        ("change_mode", "full", [key(HDFCBANK)]),
        ("unsub", "ltpc", [key(HDFCBANK)]),
        ("sub", "ltpc", [key(INFY)]),
        ("change_mode", "full", [key(INFY)]),
    ]
    assert len(rig.upstox.requests) == requests
    assert set(rig.prices()) == INDEX_SYMBOLS | {Symbol("isin", RELIANCE), Symbol("isin", INFY)}
    assert rig.upstox.subscribed == INDEX_KEYS | {key(RELIANCE), key(INFY)}
    assert rig.upstox.connections == 1


def test_silence_while_the_market_is_open_drops_the_socket_and_reconnects(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 10, 0))
    rig.until_phase("live")
    rig.advance(seconds=29)
    rig.feed.step()
    assert rig.phase() == "live"

    rig.advance(seconds=1)
    rig.feed.step()
    assert rig.status().phase.model_dump() == {
        "phase": "backoff",
        "retry_at": ist(MONDAY, 10, 0, 31),
        "detail": "no frame for 30 s while the market is open",
    }
    rig.feed.step()
    assert rig.upstox.connections == 1

    rig.advance(seconds=1)
    rig.until_phase("live")
    assert rig.upstox.connections == 2
    assert rig.status().reconnects == 1


def test_drops_back_off_1_2_then_5_seconds_and_reset_after_a_minute_live(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 15, 40))
    rig.until_phase("live")
    rig.upstox.drop()
    rig.until_phase("backoff")
    retries = []
    rig.upstox.refuse_with = 503
    for _ in range(3):
        status = rig.status()
        assert isinstance(status.phase, Backoff)
        retries.append(status.phase.retry_at - rig.clock.now)
        rig.clock.now = status.phase.retry_at
        rig.feed.step()
    rig.upstox.refuse_with = None
    rig.advance(seconds=10)
    rig.until_phase("live")
    rig.advance(seconds=60)
    rig.feed.step()
    rig.upstox.drop()
    rig.until_phase("backoff")
    status = rig.status()
    assert isinstance(status.phase, Backoff)

    assert retries == [timedelta(seconds=s) for s in (1, 2, 5)]
    assert status.phase.retry_at - rig.clock.now == timedelta(seconds=1)
    assert status.reconnects == 5


def test_a_subscribe_left_unanswered_for_10_seconds_is_a_drop(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 15, 40))
    rig.upstox.snapshots = False
    rig.step_until(lambda: rig.upstox.subscribed != set())
    rig.advance(seconds=9)
    rig.feed.step()
    assert rig.phase() == "connecting"

    rig.advance(seconds=1)
    rig.feed.step()
    assert rig.status().phase.model_dump()["detail"] == "no snapshot within 10 s of a subscribe"
    assert rig.prices() == {}


def test_without_a_login_file_the_feed_halts_and_never_dials(
    make_rig: Callable[..., Rig], tmp_path: Path
) -> None:
    unset = make_rig(ist(MONDAY, 10, 0), login=None)
    unset.feed.step()
    assert unset.status().phase.model_dump() == {
        "phase": "halted",
        "retry_at": ist(MONDAY, 10, 5),
        "detail": "UPSTOX_ANALYTICS_TOKEN_FILE is not set",
    }
    missing = make_rig(ist(MONDAY, 10, 0), login=tmp_path / "absent")
    missing.feed.step()
    assert "cannot be read" in missing.status().phase.model_dump()["detail"]
    expired_file = tmp_path / "expired"
    expired_file.write_text(fake_jwt(datetime(2026, 11, 1, tzinfo=UTC)))
    expired = make_rig(ist(MONDAY, 10, 0), login=expired_file)
    expired.feed.step()
    assert "expired" in expired.status().phase.model_dump()["detail"]
    assert unset.upstox.handshakes == []


def test_a_refused_login_halts_and_is_tried_again_after_5_minutes(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 10, 0))
    rig.upstox.refuse_with = 401
    rig.feed.step()
    assert rig.status().phase.model_dump() == {
        "phase": "halted",
        "retry_at": ist(MONDAY, 10, 5),
        "detail": "Upstox refused the feed login: HTTP 401",
    }
    rig.upstox.refuse_with = None
    rig.advance(minutes=4, seconds=59)
    rig.feed.step()
    assert len(rig.upstox.handshakes) == 1

    rig.advance(seconds=1)
    rig.until_phase("live")


def test_a_clean_stop_reads_as_not_running(make_rig: Callable[..., Rig], redis: Redis) -> None:
    rig = make_rig(ist(MONDAY, 10, 0))
    rig.until_phase("live")
    rig.feed.close()

    assert LiveReader(redis).status() is None
    wait_for(lambda: rig.upstox.closed == 1)


def test_holdings_and_watchlist_names_are_capped_at_50_each(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        for n in range(52):
            hold(session, f"INE{n:03d}H01010")
        for n in range(51):
            instrument = add_instrument(session, f"INE{n:03d}W01010")
            watch(session, instrument, ist(MONDAY, 8, 0) + timedelta(minutes=n))
        watch(
            session,
            session.scalars(select(Instrument).filter_by(isin="INE000H01010")).one(),
            ist(MONDAY, 7, 0),
        )
        session.commit()
        followed = load_watch(session)

    assert (followed.indices, followed.held, followed.watched, followed.left_out) == (1, 50, 50, 3)
    assert key("INE049H01010") in followed.keys
    assert key("INE050H01010") not in followed.keys
    assert key("INE049W01010") in followed.keys
    assert key("INE050W01010") not in followed.keys
    assert len(followed.keys) == 101


def call(session: Session, day: date, isins: list[str]) -> None:
    """A stored day of Today's calls, with only what the feed reads of them."""
    calls = [{"verb": "buy", "stock": {"isin": isin}} for isin in isins]
    session.add(
        DailyDay(
            trade_date=day,
            prices_session=day - timedelta(days=3),
            built_at=ist(day, 8, 50),
            groww_synced_at=ist(day, 8, 50),
            freed_cash=Decimal(0),
            body={"day": {"calls": calls}},
        )
    )


def test_the_newest_days_calls_are_followed_and_counted_apart(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        hold(session, RELIANCE)
        watch(session, add_instrument(session, HDFCBANK), ist(MONDAY, 8, 0))
        call(session, MONDAY - timedelta(days=3), ["INE111A01025"])
        call(session, MONDAY, [RELIANCE, HDFCBANK, INFY])
        session.commit()
        followed = load_watch(session)

    assert (followed.held, followed.watched, followed.today, followed.left_out) == (1, 1, 1, 0)
    assert followed.keys.keys() - INDEX_KEYS == {key(RELIANCE), key(HDFCBANK), key(INFY)}
    # Minute candles stay for the watchlist.
    assert followed.intraday_ids.keys() == {key(HDFCBANK)}


def test_a_day_built_while_the_socket_is_open_adds_its_stocks(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 9, 1))
    rig.until_phase("live")
    assert Symbol("isin", INFY) not in rig.prices()

    with Session(rig.engine) as session:
        call(session, MONDAY, [INFY])
        session.commit()
    rig.upstox.prices[key(INFY)] = Tick(1510.4)
    rig.advance(seconds=31)
    rig.step_until(lambda: Symbol("isin", INFY) in rig.prices())

    assert rig.status().today == 1
    # On the socket already open, in one message: Upstox allows two sockets a user.
    assert rig.upstox.connections == 1
    subscribed = [r["data"]["instrumentKeys"] for r in rig.upstox.requests if r["method"] == "sub"]
    assert subscribed[1:] == [[key(INFY)]]


def test_todays_stocks_are_capped_at_50(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        call(session, MONDAY, [f"INE{n:03d}T01010" for n in range(53)])
        session.commit()
        followed = load_watch(session)

    assert (followed.today, followed.left_out) == (50, 3)
    assert len(followed.keys) == 51


def test_a_special_session_moves_the_window_with_its_own_times() -> None:
    muhurat = date(2026, 11, 8)
    calendar = Calendar.of(
        [SpecialSession(muhurat, "Muhurat trading", ist(muhurat, 18, 0), ist(muhurat, 19, 0))]
    )

    assert feed_window(calendar, ist(muhurat, 12, 0)) == (
        ist(muhurat, 17, 45),
        ist(muhurat, 19, 35),
    )
    assert feed_window(calendar, ist(muhurat, 19, 34)) == (
        ist(muhurat, 17, 45),
        ist(muhurat, 19, 35),
    )
    assert feed_window(calendar, ist(muhurat, 19, 35))[0] == ist(muhurat + timedelta(days=1), 9, 0)


def test_closed_watchlist_candles_roll_up_only_when_every_minute_is_present(
    make_rig: Callable[..., Rig],
) -> None:
    start = ist(MONDAY, 9, 15)
    now = start + timedelta(minutes=15)
    rig = make_rig(now)
    rig.until_phase("live")
    wait_for(lambda: any(r["method"] == "change_mode" for r in rig.upstox.requests))
    (change_mode,) = [r for r in rig.upstox.requests if r["method"] == "change_mode"]
    assert change_mode["data"] == {"mode": "full", "instrumentKeys": [key(HDFCBANK)]}

    def send(minutes: list[int], *, corrected: bool = False) -> None:
        candles = [
            minute_candle(
                int((start + timedelta(minutes=i)).timestamp() * 1000),
                120 if corrected else 100 + i,
                i + 1,
            )
            for i in minutes
        ]
        rig.upstox.push_frame(
            frame(
                LIVE_KIND,
                {key(HDFCBANK): Tick(100), key(RELIANCE): Tick(100)},
                feed=full_feed(Tick(100), candles),
                sent_ms=int(rig.clock.now.timestamp() * 1000),
            )
        )

    def bars() -> list[PriceBar]:
        with Session(rig.engine) as session:
            return list(
                session.scalars(select(PriceBar).order_by(PriceBar.timeframe, PriceBar.starts_at))
            )

    send([i for i in range(16) if i != 2])
    rig.step_until(lambda: len(bars()) == 16)
    assert len([bar for bar in bars() if bar.timeframe is Timeframe.MINUTE_1]) == 14
    assert all(bar.starts_at < now for bar in bars())
    assert len({bar.instrument_id for bar in bars()}) == 1
    assert not any(bar.timeframe is Timeframe.MINUTE_15 for bar in bars())

    rig.advance(seconds=5)
    send([2, 2])
    rig.step_until(lambda: len(bars()) == 19)
    (rolled,) = [bar for bar in bars() if bar.timeframe is Timeframe.MINUTE_15]
    assert (
        rolled.starts_at,
        rolled.open,
        rolled.high,
        rolled.low,
        rolled.close,
        rolled.volume,
    ) == (start, Decimal(100), Decimal(116), Decimal(99), Decimal(115), 120)

    rig.advance(seconds=5)
    send([14], corrected=True)
    rig.step_until(
        lambda: any(
            bar.timeframe is Timeframe.MINUTE_15 and bar.close == Decimal(121) for bar in bars()
        )
    )
    assert len(bars()) == 19


def test_a_minute_rollover_stores_the_last_update_on_a_continuous_socket(
    make_rig: Callable[..., Rig],
) -> None:
    start = ist(MONDAY, 9, 15)
    rig = make_rig(start + timedelta(seconds=10))
    rig.until_phase("live")

    def send(i: int, price: int) -> None:
        candle = minute_candle(int((start + timedelta(minutes=i)).timestamp() * 1000), price, 2)
        rig.upstox.push_frame(
            frame(
                LIVE_KIND,
                {key(HDFCBANK): Tick(0)},
                feed=full_feed(Tick(price), [candle]),
                sent_ms=int(rig.clock.now.timestamp() * 1000),
            )
        )
        rig.step_until(lambda: rig.prices()[Symbol("isin", HDFCBANK)] == price)

    def stored() -> list[tuple[datetime, Decimal]]:
        with Session(rig.engine) as session:
            return [
                (bar.starts_at, bar.close)
                for bar in session.scalars(select(PriceBar).order_by(PriceBar.starts_at))
            ]

    send(0, 100)
    assert stored() == []
    rig.advance(seconds=49)
    send(0, 105)
    assert stored() == []
    rig.advance(seconds=2)
    send(1, 110)
    assert stored() == [(start, Decimal(106))]

    rig.upstox.drop()
    rig.until_phase("backoff")
    rig.advance(minutes=1)
    rig.until_phase("live")
    send(2, 115)
    assert stored() == [(start, Decimal(106))]


def test_a_fresh_live_stop_reaches_the_inbox_once_and_leaves_the_daily_condition_available(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 10, 0))
    rig.until_phase("live")
    with Session(rig.engine) as session, session.begin():
        instrument = session.scalar(select(Instrument).where(Instrument.isin == HDFCBANK))
        assert instrument is not None
        store.create(
            session,
            Draft(
                name="Bank watch",
                condition=PriceCross(level=Decimal(110), direction=Direction.UP),
                scope=RuleScope.INSTRUMENT,
                instrument_id=instrument.id,
                book=WatchlistBook.SHORT_TERM,
                cooldown_sessions=0,
                stop=Decimal(100),
                enabled=True,
            ),
            now=rig.clock.now,
        )

    def trade(price: int, age: int) -> None:
        at = rig.clock.now - timedelta(seconds=age)
        rig.upstox.push({key(HDFCBANK): Tick(price, traded_ms=int(at.timestamp() * 1000))})
        rig.step_until(lambda: rig.prices()[Symbol("isin", HDFCBANK)] == price)

    rig.advance(seconds=25)
    trade(105, 0)
    rig.advance(seconds=10)
    rig.feed.step()
    trade(99, 31)
    trade(101, 0)
    with Session(rig.engine) as session:
        assert not list(session.scalars(select(AlertEvent)))

    trade(100, 2)
    rig.upstox.drop()
    rig.until_phase("backoff")
    rig.advance(seconds=5)
    rig.until_phase("live")
    trade(98, 0)
    with Session(rig.engine) as session, session.begin():
        (stop,) = session.scalars(select(AlertEvent))
        assert stop.trigger is AlertTrigger.STOP
        assert stop.session == MONDAY
        assert stop.traded_at is not None
        assert stop.recorded_at - stop.traded_at == timedelta(seconds=2)
        assert stop.evidence["comparison"]["left"]["value"] == "100.0"

        session.add(
            AlertEvent(
                rule_id=stop.rule_id,
                rule_version=stop.rule_version,
                instrument_id=stop.instrument_id,
                session=stop.session,
                recorded_at=rig.clock.now,
                rule=stop.rule,
                evidence=stop.evidence,
            )
        )
        session.flush()
        assert build(session, rig.clock.now, {}) == 2
        headlines = {row.headline for row in session.scalars(select(Suggestion))}
        assert any("reached the stop in Bank watch" in headline for headline in headlines)
        assert any("Bank watch fired for" in headline for headline in headlines)
        assert build(session, rig.clock.now, {}) == 0


RELIANCE_BAND = CircuitLimits(Decimal("1238.1"), Decimal("1513.2"))


def traded(at: datetime, price: float) -> Tick:
    return Tick(price, traded_ms=int(at.timestamp() * 1000), quantity=1, previous_close=1375.6)


def circuit(rig: Rig, isin: str) -> str | None:
    return LiveReader(rig.redis).quotes()[Symbol("isin", isin)].circuit


def limits_unread(redis: Redis, tries: int = 0) -> None:
    """The day's record as a feed that ran before the open leaves it."""
    LiveWriter(redis).write_circuits(
        CircuitRead(day=MONDAY, next_at=ist(MONDAY, 9, 15), tries=tries)
    )


def circuit_record(redis: Redis) -> CircuitRead:
    read = LiveReader(redis).circuits()
    assert read is not None
    return read


def test_circuit_limits_are_read_once_after_the_open_and_mark_a_price_at_one(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(ist(MONDAY, 9, 14))
    rig.limits.bands = {RELIANCE: RELIANCE_BAND}
    # It opens locked at its limit, so it may never trade again.
    rig.upstox.prices[key(RELIANCE)] = traded(ist(MONDAY, 9, 8), 1238.1)
    rig.until_phase("live")
    assert rig.limits.asked == []

    rig.clock.now = ist(MONDAY, 9, 15)
    rig.step_until(lambda: circuit(rig, RELIANCE) == "lower")
    assert rig.limits.asked == [sorted([RELIANCE, HDFCBANK])]
    # Upstox gave no limits for HDFCBANK, so nothing is said of it.
    assert circuit(rig, HDFCBANK) is None

    for price, side in ((1513.2, "upper"), (1500.0, None), (1520.0, None), (1238.1, "lower")):
        rig.upstox.push({key(RELIANCE): traded(rig.clock.now, price)})
        rig.step_until(
            lambda price=price: rig.prices()[Symbol("isin", RELIANCE)] == Decimal(str(price))  # type: ignore[misc]
        )
        assert circuit(rig, RELIANCE) == side
    assert len(rig.limits.asked) == 1
    assert rig.upstox.connections == 1


def test_away_from_its_limits_a_day_asks_once_and_near_one_every_15_minutes(
    make_rig: Callable[..., Rig], redis: Redis
) -> None:
    limits_unread(redis)
    rig = make_rig(ist(MONDAY, 9, 15))
    rig.limits.bands = {RELIANCE: RELIANCE_BAND}

    rig.step_until(lambda: len(rig.limits.asked) == 1)
    rig.trade_until(ist(MONDAY, 10, 0), RELIANCE, 1377.5)
    assert len(rig.limits.asked) == 1
    rig.trade_until(ist(MONDAY, 11, 0), RELIANCE, 1505.0)
    assert 4 <= len(rig.limits.asked) <= 6


def test_a_restart_keeps_the_limits_and_a_new_name_waits_its_turn(
    make_rig: Callable[..., Rig], redis: Redis
) -> None:
    limits_unread(redis)
    rig = make_rig(ist(MONDAY, 10, 0))
    rig.limits.bands = {RELIANCE: RELIANCE_BAND}
    rig.step_until(lambda: len(rig.limits.asked) == 1)
    rig.feed.close()

    again = make_rig(ist(MONDAY, 10, 1))
    again.limits.bands = {RELIANCE: RELIANCE_BAND, INFY: RELIANCE_BAND}
    again.upstox.prices[key(RELIANCE)] = traded(ist(MONDAY, 10, 1), 1513.2)
    with Session(again.engine) as session:
        call(session, MONDAY, [INFY])
        session.commit()
    again.until_phase("live")
    for _ in range(5):
        again.feed.step()
    assert circuit(again, RELIANCE) == "upper"
    assert again.limits.asked == []

    again.trade_until(ist(MONDAY, 10, 17), RELIANCE, 1400.0)
    assert again.limits.asked == [sorted([RELIANCE, HDFCBANK, INFY])]


@pytest.mark.parametrize(
    ("error", "minutes"),
    [
        (UpstoxRateLimitedError("429"), 60),
        (UpstoxUnansweredError("timed out"), 60),
        (UpstoxUnavailableError("503"), 15),
    ],
)
def test_a_failed_read_waits_even_across_a_restart_and_marks_nothing(
    make_rig: Callable[..., Rig], redis: Redis, error: UpstoxError, minutes: int
) -> None:
    limits_unread(redis)
    rig = make_rig(ist(MONDAY, 10, 0))
    rig.limits.error = error
    rig.upstox.prices[key(RELIANCE)] = traded(ist(MONDAY, 10, 0), 1513.2)
    rig.step_until(lambda: len(rig.limits.asked) == 1)
    assert circuit(rig, RELIANCE) is None
    rig.feed.close()

    again = make_rig(ist(MONDAY, 10, 0) + timedelta(minutes=minutes, seconds=-1))
    again.limits.bands = {RELIANCE: RELIANCE_BAND}
    again.until_phase("live")
    for _ in range(5):
        again.feed.step()
    assert again.limits.asked == []
    again.trade_until(again.clock.now + timedelta(minutes=1), RELIANCE, 1513.2)
    assert circuit(again, RELIANCE) == "upper"
    assert len(again.limits.asked) == 1


def test_a_longer_special_session_still_asks_at_most_25_times(
    make_rig: Callable[..., Rig], redis: Redis
) -> None:
    limits_unread(redis, tries=23)
    rig = make_rig(ist(MONDAY, 14, 50))
    rig.limits.bands = {RELIANCE: RELIANCE_BAND}
    with Session(rig.engine) as session:
        session.add(
            MarketDay(
                day=MONDAY,
                kind=MarketDayKind.SPECIAL_SESSION,
                description="A session of ten hours",
                opens_at=ist(MONDAY, 9, 15),
                closes_at=ist(MONDAY, 19, 15),
                source=Source.MANUAL,
            )
        )
        session.commit()
    rig.until_phase("live")
    rig.trade_until(ist(MONDAY, 16, 0), RELIANCE, 1513.2)

    assert len(rig.limits.asked) == 2
    assert circuit_record(redis).tries == 25
    assert circuit(rig, RELIANCE) == "upper"


def test_a_redis_that_lost_the_day_while_the_market_is_open_waits_as_after_a_429(
    make_rig: Callable[..., Rig], redis: Redis
) -> None:
    limits_unread(redis)
    rig = make_rig(ist(MONDAY, 10, 0))
    rig.limits.error = UpstoxRateLimitedError("429")
    rig.step_until(lambda: len(rig.limits.asked) == 1)
    rig.feed.close()
    redis.flushdb()

    again = make_rig(ist(MONDAY, 10, 1))
    again.limits.bands = {RELIANCE: RELIANCE_BAND}
    again.upstox.prices[key(RELIANCE)] = traded(ist(MONDAY, 10, 1), 1513.2)
    again.until_phase("live")
    # The 46 minutes since the open had room for 4 attempts.
    assert circuit_record(redis).tries == 4
    again.trade_until(ist(MONDAY, 11, 0), RELIANCE, 1513.2)
    assert again.limits.asked == []
    assert circuit(again, RELIANCE) is None
    again.trade_until(ist(MONDAY, 11, 2), RELIANCE, 1513.2)
    assert len(again.limits.asked) == 1
    assert circuit_record(redis).tries == 5
    assert circuit(again, RELIANCE) == "upper"


def test_a_feed_that_dies_in_a_request_waits_an_hour_because_it_may_have_been_a_429(
    make_rig: Callable[..., Rig], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    limits_unread(redis)
    rig = make_rig(ist(MONDAY, 10, 0))

    def killed(self: FakeLimits, isins: Sequence[str]) -> Mapping[str, CircuitLimits]:
        self.asked.append(list(isins))
        raise SystemExit

    with monkeypatch.context() as patch:
        patch.setattr(FakeLimits, "__call__", killed)
        with pytest.raises(SystemExit):
            rig.until_phase("backoff")
    assert len(rig.limits.asked) == 1
    rig.feed.close()

    again = make_rig(ist(MONDAY, 10, 1))
    again.limits.bands = {RELIANCE: RELIANCE_BAND}
    again.until_phase("live")
    again.trade_until(ist(MONDAY, 10, 59), RELIANCE, 1377.5)
    assert again.limits.asked == []
    again.trade_until(ist(MONDAY, 11, 1), RELIANCE, 1377.5)
    assert len(again.limits.asked) == 1
    assert circuit_record(redis).tries == 2


def test_the_days_record_is_started_before_the_open_even_with_no_login(
    make_rig: Callable[..., Rig], redis: Redis
) -> None:
    rig = make_rig(ist(MONDAY, 8, 0), login=None)
    rig.feed.step()

    assert circuit_record(redis) == CircuitRead(day=MONDAY, next_at=ist(MONDAY, 9, 15), tries=0)


def test_yesterdays_limits_say_nothing_today_and_none_are_read_while_the_market_is_shut(
    make_rig: Callable[..., Rig], redis: Redis
) -> None:
    friday = MONDAY - timedelta(days=3)
    band = Band(lower=RELIANCE_BAND.lower, upper=RELIANCE_BAND.upper)
    LiveWriter(redis).write_circuits(
        CircuitRead(
            day=friday,
            next_at=ist(friday, 15, 30),
            tries=3,
            asked=frozenset({RELIANCE, HDFCBANK}),
            bands={RELIANCE: band},
        )
    )
    for closed in (ist(MONDAY, 9, 5), ist(MONDAY, 15, 31), ist(SATURDAY, 11, 0)):
        rig = make_rig(closed)
        rig.upstox.prices[key(RELIANCE)] = traded(ist(MONDAY, 9, 5), 1513.2)
        rig.step_until(lambda rig=rig: Symbol("isin", RELIANCE) in rig.prices())  # type: ignore[misc]
        for _ in range(3):
            rig.feed.step()
        assert rig.limits.asked == []
        assert circuit(rig, RELIANCE) is None
        rig.feed.close()


def test_live_prices_and_limits_change_nothing_of_a_whole_built_day(
    clean_ops: Engine, ids: dict[int, int], make_rig: Callable[..., Rig]
) -> None:
    """The day as built, from the store and as Today reads it, before and after every stock on it
    trades far from its close and at a circuit limit.
    """

    def stored() -> list[tuple[object, ...]]:
        with Session(clean_ops) as session:
            days = session.scalars(select(DailyDay).order_by(DailyDay.trade_date))
            return [(d.trade_date, d.built_at, d.freed_cash, d.body) for d in days]

    day = test_daily_store.MONDAY
    held = test_daily_store.everything(ids)
    test_daily_store.sync(clean_ops, ist(day, 8, 52), held)
    with Session(clean_ops) as session:
        account = session.scalars(select(Account).where(Account.institution == "Groww")).one()
        for n, instrument_id in enumerate(held):
            isin = session.get_one(Instrument, instrument_id).isin
            bought = date(2025, 1, 6) if n % 2 else date(2024, 1, 8)
            trade(session, account, isin, entry(TransactionType.BUY, bought, "10", "100"))
        session.commit()
    assert test_daily_store.run(clean_ops, ist(day, 9, 0)) == 1

    noon = ist(day, 12, 0)
    before, body = test_today_api.get(clean_ops, noon)["day"], stored()
    calls = {call["stock"]["isin"]: call for call in before["calls"]}
    buys = [c for c in calls.values() if c["verb"] == "buy"]
    sells = [c for c in calls.values() if c["verb"] == "sell"]
    holds = [c for c in calls.values() if c["verb"] == "hold"]
    # Each kind is there with the figures that must not move, so that equality below says something.
    assert any(c["order"] and c["order"]["shares"] and c["order"]["limit"] for c in buys)
    assert all(c["limit"] and c["target"] and c["long_term_from"] == "2026-06-03" for c in buys)
    assert all(c["facts"]["rank"] for c in buys + holds)
    assert any(c["order"] and c["order"]["shares"] for c in sells)
    assert any(c["short"] for c in holds) and any(c["tax"] and c["tax"]["waits"] for c in sells)
    young = [c["short"] for c in holds] + [c["tax"]["waits"] for c in sells if c["tax"]]
    assert {w["long_term_from"] for waits in young for w in waits or []} == {"2026-01-07"}
    assert before["slot"] and before["slots"] == 12 and before["kept"] is not None

    rig = make_rig(ist(day, 9, 14))
    closes = {isin: Decimal(c["facts"]["close"]) for isin, c in calls.items() if "facts" in c}
    prices = {
        isin: c * (Decimal("0.5") if n % 2 else 2) for n, (isin, c) in enumerate(closes.items())
    }
    rig.limits.bands = {
        isin: CircuitLimits(p, p * 3) if n % 2 else CircuitLimits(p / 3, p)
        for n, (isin, p) in enumerate(prices.items())
    }
    rig.until_phase("live")
    rig.clock.now = ist(day, 9, 15)
    rig.upstox.push({key(isin): traded(rig.clock.now, float(p)) for isin, p in prices.items()})
    rig.step_until(lambda: all(circuit(rig, isin) for isin in prices))
    assert {circuit(rig, isin) for isin in prices} == {"upper", "lower"}
    assert {isin: rig.prices()[Symbol("isin", isin)] for isin in prices} == prices

    after = test_today_api.get(clean_ops, noon)["day"]
    assert [c["stock"]["isin"] for c in after["calls"]] == list(calls)
    for call in after["calls"]:
        assert call == calls[call["stock"]["isin"]]
    assert after == before
    assert stored() == body
