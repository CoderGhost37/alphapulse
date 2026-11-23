"""Store the watchlist's closed Upstox minute candles.

A frame may contain both open and closed candles. If the provider advances to a new candle
on the same connection, save its last update for the previous candle. Across a reconnect
only candles the provider explicitly reports after their end are saved. Rolls require every
constituent minute.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import Engine, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.market_calendar import Calendar, MarketSession
from alphapulse.models import PriceBar
from alphapulse.models.enums import Timeframe
from alphapulse.upstox.feed_wire import FeedFrame, MinuteBar

log = logging.getLogger(__name__)

MINUTE = timedelta(minutes=1)
FLUSH = timedelta(seconds=5)
RETENTION_DAYS = 90
BATCH_SIZE = 250
ROLLS = {Timeframe.MINUTE_5: 5, Timeframe.MINUTE_15: 15}


@dataclass(frozen=True)
class SessionMinute:
    instrument_id: int
    bar: MinuteBar
    market: MarketSession
    seen_at: datetime


def _upsert(session: Session, timeframe: Timeframe, rows: Sequence[tuple[int, MinuteBar]]) -> None:
    stmt = insert(PriceBar).values(
        [
            {
                "instrument_id": instrument_id,
                "timeframe": timeframe,
                "starts_at": bar.starts_at,
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "volume": bar.volume,
            }
            for instrument_id, bar in rows
        ]
    )
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=[PriceBar.instrument_id, PriceBar.timeframe, PriceBar.starts_at],
            set_={name: stmt.excluded[name] for name in ("open", "high", "low", "close", "volume")},
        )
    )


def _roll(session: Session, instrument_id: int, start: datetime, minutes: int) -> MinuteBar | None:
    rows = list(
        session.scalars(
            select(PriceBar)
            .where(
                PriceBar.instrument_id == instrument_id,
                PriceBar.timeframe == Timeframe.MINUTE_1,
                PriceBar.starts_at >= start,
                PriceBar.starts_at < start + minutes * MINUTE,
            )
            .order_by(PriceBar.starts_at)
        )
    )
    if len(rows) != minutes or any(
        row.starts_at != start + i * MINUTE for i, row in enumerate(rows)
    ):
        return None
    volume = sum(row.volume for row in rows)
    if volume >= 2**63:
        return None
    return MinuteBar(
        start,
        rows[0].open,
        max(row.high for row in rows),
        min(row.low for row in rows),
        rows[-1].close,
        volume,
    )


def _save(session: Session, batch: list[SessionMinute], now: datetime) -> None:
    _upsert(session, Timeframe.MINUTE_1, [(item.instrument_id, item.bar) for item in batch])
    for timeframe, minutes in ROLLS.items():
        duration = minutes * MINUTE
        windows = set()
        for item in batch:
            opened = item.market.opens_at
            start = opened + (item.bar.starts_at - opened) // duration * duration
            if start + duration <= min(item.market.closes_at, now):
                windows.add((item.instrument_id, start))
        rolled = [
            (instrument_id, bar)
            for instrument_id, start in sorted(windows)
            if (bar := _roll(session, instrument_id, start, minutes)) is not None
        ]
        if rolled:
            _upsert(session, timeframe, rolled)


class IntradayBars:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._day: date | None = None
        self._pruned: date | None = None
        self._due: datetime | None = None
        self._saved: dict[tuple[int, datetime], SessionMinute] = {}
        self._pending: dict[tuple[int, datetime], SessionMinute] = {}
        self._working: dict[int, SessionMinute] = {}

    def disconnect(self) -> None:
        self._working.clear()

    def keep_only(self, instrument_ids: set[int]) -> None:
        self._working = {
            key: value for key, value in self._working.items() if key in instrument_ids
        }

    def _queue(self, minute: SessionMinute) -> None:
        key = (minute.instrument_id, minute.bar.starts_at)
        saved = self._saved.get(key)
        latest = self._pending.get(key) or saved
        if latest is not None and latest.seen_at > minute.seen_at:
            return
        if saved is not None and minute.bar == saved.bar:
            self._pending.pop(key, None)
            self._saved[key] = minute
        else:
            self._pending[key] = minute

    def _take_bar(
        self, instrument_id: int, bar: MinuteBar, calendar: Calendar, day: date, watermark: datetime
    ) -> None:
        if bar.starts_at > watermark or bar.starts_at.astimezone(IST).date() != day:
            return
        previous = self._working.get(instrument_id)
        if previous is not None and previous.bar.starts_at < bar.starts_at:
            if previous.seen_at > watermark:
                return
            self._queue(previous)
            self._working.pop(instrument_id)
            previous = None
        market = calendar.session_at(bar.starts_at)
        end = bar.starts_at + MINUTE
        if market is None or end > market.closes_at:
            return
        minute = SessionMinute(instrument_id, bar, market, watermark)
        if end <= watermark:
            if previous is not None and previous.bar.starts_at == bar.starts_at:
                self._working.pop(instrument_id)
            self._queue(minute)
        elif previous is None or (
            previous.bar.starts_at == bar.starts_at and previous.seen_at <= watermark
        ):
            self._working[instrument_id] = minute

    def take(
        self, frame: FeedFrame, ids: Mapping[str, int], calendar: Calendar, now: datetime
    ) -> None:
        if frame.sent_at is None or not frame.minute_bars:
            return
        day = now.astimezone(IST).date()
        if day != self._day:
            self._day = day
            self._saved.clear()
            self.disconnect()
        watermark = min(frame.sent_at, now)
        for key, bars in frame.minute_bars.items():
            instrument_id = ids.get(key)
            if instrument_id is None:
                continue
            for bar in sorted(bars, key=lambda item: item.starts_at):
                self._take_bar(instrument_id, bar, calendar, day, watermark)

    def flush(self, now: datetime, *, force: bool = False) -> None:
        if not self._pending or (not force and self._due is not None and now < self._due):
            return
        self._due = now + FLUSH
        today = now.astimezone(IST).date()
        cutoff = datetime.combine(today - timedelta(days=RETENTION_DAYS), time(), IST)
        identities = list(self._pending)[:BATCH_SIZE]
        try:
            with Session(self._engine) as session, session.begin():
                if today != self._pruned:
                    session.execute(
                        delete(PriceBar).where(
                            PriceBar.timeframe != Timeframe.DAY, PriceBar.starts_at < cutoff
                        )
                    )
                _save(session, [self._pending[key] for key in identities], now)
        except SQLAlchemyError:
            log.warning("could not store closed watchlist candles; will retry", exc_info=True)
            return
        self._pruned = today
        for key in identities:
            self._saved[key] = self._pending.pop(key)
