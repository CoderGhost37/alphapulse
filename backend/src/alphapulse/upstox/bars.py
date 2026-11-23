"""Daily bars from Upstox for the Nifty 500 index, the market indices of the Market screen's
strip, the Nifty 500's current members, every watched name, every tracked gold or silver ETF
and every instrument held in an open lot or in Groww's latest holdings.

One job is both the backfill and the daily top-up. A target with no bars is read from
2000-01-01. A target with bars is read from its latest stored day, so that day is read twice. If
Upstox's close for it has changed, Upstox has adjusted the series again (its prices look
adjusted for splits and bonuses), so the whole history is read again and replaces the stored
one. Each target commits on its own, so a stopped run resumes where it stopped.

A candle that breaks the rules `price_bar` and `index_bar` check (prices above 0, open and
close within low to high, volume at least 0) is dropped and counted, never stored. Upstox's
history has such rows: zero prices where adjusted old prices round to 0, closes outside the
day's range on days without trades, and a negative volume.
"""

import logging
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Engine, delete, exists, insert, or_, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import broker_book
from alphapulse.jobs.job import JobContext
from alphapulse.market_calendar import Calendar
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import IndexBar, Instrument, Lot, PriceBar, WatchlistEntry
from alphapulse.models.enums import Source, Timeframe
from alphapulse.picks.read import pick_isins
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500
from alphapulse.upstox.catalogue import (
    equity_keys,
    index_key,
    listed_index_keys,
    nifty_500_members,
)
from alphapulse.upstox.client import Candle, CandleResponse, UpstoxClient, open_client
from alphapulse.upstox.errors import UpstoxRefusedError, UpstoxResponseError
from alphapulse.upstox.keys import EquityKey, IndexKey
from alphapulse.upstox.market_indices import MARKET_INDICES

log = logging.getLogger(__name__)

HISTORY_START = date(2000, 1, 1)
ARTIFACT_TYPE = "application/json"


Artifacts = Mapping[CandleResponse, int]


class DailyBarsError(RuntimeError):
    pass


@dataclass(frozen=True)
class StoredEnd:
    day: date
    close: Decimal


@dataclass(frozen=True)
class EquityTarget:
    instrument_id: int
    key: EquityKey

    @property
    def label(self) -> str:
        return self.key.isin

    def end(self, session: Session) -> StoredEnd | None:
        row = session.execute(
            select(PriceBar.starts_at, PriceBar.close)
            .where(
                PriceBar.instrument_id == self.instrument_id, PriceBar.timeframe == Timeframe.DAY
            )
            .order_by(PriceBar.starts_at.desc())
            .limit(1)
        ).first()
        return None if row is None else StoredEnd(row.starts_at.astimezone(IST).date(), row.close)

    def clear(self, session: Session) -> None:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == self.instrument_id, PriceBar.timeframe == Timeframe.DAY
            )
        )

    def add(self, session: Session, candles: Sequence[Candle], artifacts: Artifacts) -> None:
        session.execute(
            insert(PriceBar),
            [
                {
                    "instrument_id": self.instrument_id,
                    "timeframe": Timeframe.DAY,
                    "starts_at": datetime.combine(c.day, time(0), IST),
                    **_ohlcv(c),
                    "raw_artifact_id": artifacts[c.response],
                }
                for c in candles
            ],
        )


@dataclass(frozen=True)
class IndexTarget:
    index_code: str
    key: IndexKey

    @property
    def label(self) -> str:
        return self.index_code

    def end(self, session: Session) -> StoredEnd | None:
        row = session.execute(
            select(IndexBar.day, IndexBar.close)
            .where(IndexBar.index_code == self.index_code)
            .order_by(IndexBar.day.desc())
            .limit(1)
        ).first()
        return None if row is None else StoredEnd(row.day, row.close)

    def clear(self, session: Session) -> None:
        session.execute(delete(IndexBar).where(IndexBar.index_code == self.index_code))

    def add(self, session: Session, candles: Sequence[Candle], artifacts: Artifacts) -> None:
        session.execute(
            insert(IndexBar),
            [
                {
                    "index_code": self.index_code,
                    "day": c.day,
                    **_ohlcv(c),
                    "raw_artifact_id": artifacts[c.response],
                }
                for c in candles
            ],
        )


Target = EquityTarget | IndexTarget


class Outcome(StrEnum):
    UP_TO_DATE = "up_to_date"
    TOPPED_UP = "topped_up"
    BACKFILLED = "backfilled"
    READJUSTED = "readjusted"
    FAILED = "failed"

    @property
    def fetched(self) -> bool:
        return self in (Outcome.TOPPED_UP, Outcome.BACKFILLED, Outcome.READJUSTED)


@dataclass(frozen=True)
class Refreshed:
    outcome: Outcome
    latest_stored: date | None = None
    written: int = 0
    dropped: tuple[str, ...] = ()


def problem(candle: Candle) -> str | None:
    if min(candle.open, candle.high, candle.low, candle.close) <= 0:
        return "a price is not above 0"
    if candle.low > min(candle.open, candle.close) or candle.high < max(candle.open, candle.close):
        return "open or close outside low to high"
    if candle.volume < 0:
        return "negative volume"
    return None


def _bars(candles: Sequence[Candle], dropped: list[str]) -> list[Candle]:
    kept = []
    for candle in candles:
        if reason := problem(candle):
            dropped.append(f"{candle.day} {reason}")
        else:
            kept.append(candle)
    return kept


def _ohlcv(candle: Candle) -> dict[str, object]:
    return {
        "open": candle.open,
        "high": candle.high,
        "low": candle.low,
        "close": candle.close,
        "volume": candle.volume,
    }


def latest_completed_session(calendar: Calendar, now: datetime) -> date:
    local = now.astimezone(IST)
    today = calendar.session(local.date())
    if today and local >= today.closes_at:
        return today.day
    return calendar.previous_trading_day(local.date())


class TargetSource(StrEnum):
    """Why a target is fetched. A target in several counts under the first, in this order."""

    INDEX = "index"
    MARKET = "market"
    NIFTY_500 = "nifty_500"
    WATCHLIST = "watchlist"
    TRACKED = "tracked"
    HELD = "held"
    PICKS = "picks"


@dataclass(frozen=True)
class Targets:
    found: list[Target]
    not_on_upstox: list[str]
    sources: Counter[TargetSource]
    # Market indices Upstox's instruments file no longer names.
    indices_not_listed: list[str]


def _instruments(session: Session, source: TargetSource) -> list[tuple[int, str]]:
    query = select(Instrument.id, Instrument.isin).order_by(Instrument.isin)
    if source is TargetSource.WATCHLIST:
        query = query.join(WatchlistEntry, WatchlistEntry.instrument_id == Instrument.id).where(
            WatchlistEntry.removed_at.is_(None)
        )
    elif source is TargetSource.TRACKED:
        query = query.where(Instrument.tracked_at.is_not(None))
    elif source is TargetSource.PICKS:
        query = query.where(Instrument.isin.in_(pick_isins(session)))
    else:
        broker = broker_book(session)
        query = query.where(
            or_(
                exists().where(Lot.instrument_id == Instrument.id, Lot.remaining_quantity > 0),
                Instrument.id.in_(list(broker.snapshots) if broker else []),
            )
        )
    return [(id_, isin) for id_, isin in session.execute(query)]


def targets(session: Session) -> Targets:
    """The Nifty 500 index, then each market index Upstox lists, then each current member on
    Upstox by ISIN, then each watched name, each tracked ETF, each instrument with an open lot
    or in Groww's latest holdings and each fund pick down to the exit rank not already a target,
    and the
    ISINs and market indices that are not on Upstox. A missing Nifty 500 fails the run: the
    catalogue has not been synced, or Upstox renamed the index.
    """
    members, not_on_upstox = nifty_500_members(session)
    found: list[Target] = [IndexTarget(NIFTY_500, index_key(session, NIFTY_500))]
    sources = Counter({TargetSource.INDEX: 1})
    listed = listed_index_keys(session, [index.key for index in MARKET_INDICES])
    indices_not_listed = []
    for index in MARKET_INDICES:
        if index.key in listed:
            found.append(IndexTarget(index.code, index.key))
            sources[TargetSource.MARKET] += 1
        else:
            indices_not_listed.append(index.code)
    seen = set(not_on_upstox)

    def add(source: TargetSource, rows: Iterable[tuple[int, EquityKey]]) -> None:
        for id_, key in rows:
            if key.isin not in seen:
                seen.add(key.isin)
                found.append(EquityTarget(id_, key))
                sources[source] += 1

    add(TargetSource.NIFTY_500, members)
    for source in (
        TargetSource.WATCHLIST,
        TargetSource.TRACKED,
        TargetSource.HELD,
        TargetSource.PICKS,
    ):
        rows = [(id_, isin) for id_, isin in _instruments(session, source) if isin not in seen]
        keys = equity_keys(session, [isin for _, isin in rows])
        add(source, [(id_, keys[isin]) for id_, isin in rows if isin in keys])
        missing = [isin for _, isin in rows if isin not in keys]
        not_on_upstox += missing
        seen.update(missing)
    return Targets(found, not_on_upstox, sources, indices_not_listed)


def _store(
    session: Session, store: RawStore, candles: Sequence[Candle], now: datetime
) -> dict[CandleResponse, int]:
    return {
        response: store.put(
            session,
            source=Source.UPSTOX,
            name=f"GET {response.path}",
            content=response.body,
            content_type=ARTIFACT_TYPE,
            fetched_at=now,
        ).id
        for response in {c.response for c in candles}
    }


def refresh(
    engine: Engine,
    client: UpstoxClient,
    store: RawStore,
    target: Target,
    latest: date,
    now: datetime,
) -> Refreshed:
    with Session(engine) as session:
        end = target.end(session)
    if end is not None and end.day >= latest:
        return Refreshed(Outcome.UP_TO_DATE, end.day)
    dropped: list[str] = []
    first = end.day if end else HISTORY_START
    candles = _bars(client.daily_candles(target.key, first, latest), dropped)
    outcome = Outcome.BACKFILLED
    if end is not None:
        overlap = next((c for c in candles if c.day == end.day), None)
        if not candles or (overlap is not None and overlap.close == end.close):
            outcome = Outcome.TOPPED_UP
            candles = [c for c in candles if c.day > end.day]
        else:
            outcome = Outcome.READJUSTED
            dropped.clear()
            candles = _bars(client.daily_candles(target.key, HISTORY_START, latest), dropped)
            if not candles:
                raise UpstoxResponseError(f"{target.label} has no history left on Upstox")
    with Session(engine) as session, session.begin():
        if outcome is Outcome.READJUSTED:
            target.clear(session)
        if candles:
            target.add(session, candles, _store(session, store, candles, now))
    latest_stored = candles[-1].day if candles else end.day if end else None
    return Refreshed(outcome, latest_stored, len(candles), tuple(dropped))


def refresh_all(context: JobContext, client: UpstoxClient, store: RawStore) -> int:
    engine, now = context.engine, context.started_at
    with Session(engine) as session:
        calendar = load_calendar(session)
        chosen = targets(session)
    found = chosen.found
    if chosen.indices_not_listed:
        log.warning(
            "market indices not in Upstox's instruments file",
            extra={"indices": chosen.indices_not_listed},
        )
    if missing := calendar.years_missing_holidays(now.astimezone(IST).date()):
        log.warning(
            "no holiday list for %s, so every weekday counts as a session",
            ", ".join(map(str, missing)),
        )
    latest = published = latest_completed_session(calendar, now)
    outcomes: Counter[Outcome] = Counter()
    failed: list[str] = []
    rows = dropped = 0
    try:
        for target in found:
            try:
                result = refresh(engine, client, store, target, published, now)
            except (UpstoxResponseError, UpstoxRefusedError) as error:
                reason = {"target": target.label, "reason": str(error)}
                log.warning("daily bars failed for one target", extra=reason)
                result = Refreshed(Outcome.FAILED)
                failed.append(target.label)
            if result.dropped:
                shown = {"target": target.label, "dropped": len(result.dropped)}
                log.warning(
                    "daily bars dropped candles", extra=shown | {"first": result.dropped[:3]}
                )
            # Upstox posts a session's bars hours after the close. The Nifty 500 goes first, so
            # while it lacks the session no later target asks for it.
            if (
                isinstance(target, IndexTarget)
                and target.index_code == NIFTY_500
                and result.latest_stored
                and result.latest_stored < published
            ):
                published = result.latest_stored
            outcomes[result.outcome] += 1
            rows += result.written
            dropped += len(result.dropped)
    finally:
        log.info(
            "daily bars stored",
            extra={
                "latest_session": latest,
                "published_to": published,
                "targets": len(found),
                "fetched": sum(outcomes[o] for o in Outcome if o.fetched),
                **{outcome.value: outcomes[outcome] for outcome in Outcome},
                "not_reached": len(found) - outcomes.total(),
                "not_on_upstox": len(chosen.not_on_upstox),
                **{f"from_{source.value}": chosen.sources[source] for source in TargetSource},
                "dropped_candles": dropped,
                "requests": client.requests_sent,
                "rows": rows,
            },
        )
    if failed:
        raise DailyBarsError(
            f"{len(failed)} of {len(found)} targets failed, the rest are stored: "
            + ", ".join(failed)
        )
    return rows


def daily_bars(context: JobContext) -> int:
    settings = Settings()
    with open_client(settings) as client:
        return refresh_all(context, client, RawStore(settings.raw_data_dir))
