"""Daily bars from Upstox for the current Nifty 500 members and the Nifty 500 index.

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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Engine, delete, insert, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.market_calendar import Calendar
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import IndexBar, IndexMembership, Instrument, PriceBar
from alphapulse.models.enums import Source, Timeframe
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500
from alphapulse.upstox.catalogue import equity_keys, index_key
from alphapulse.upstox.client import Candle, CandleResponse, UpstoxClient, open_client
from alphapulse.upstox.errors import UpstoxRefusedError, UpstoxResponseError
from alphapulse.upstox.keys import EquityKey, IndexKey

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


def targets(session: Session) -> tuple[list[Target], list[str]]:
    """The Nifty 500 index, then each current member on Upstox by ISIN, and the members that
    are not on Upstox. A missing index fails the run: the catalogue has not been synced, or
    Upstox renamed the index.
    """
    members = session.execute(
        select(Instrument.id, Instrument.isin)
        .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
        .where(IndexMembership.index_code == NIFTY_500, IndexMembership.valid_to.is_(None))
        .order_by(Instrument.isin)
    ).all()
    keys = equity_keys(session, [isin for _, isin in members])
    found: list[Target] = [IndexTarget(NIFTY_500, index_key(session, NIFTY_500))]
    found += [EquityTarget(id_, keys[isin]) for id_, isin in members if isin in keys]
    return found, [isin for _, isin in members if isin not in keys]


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
        found, not_on_upstox = targets(session)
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
            # Upstox posts a session's bars hours after the close. The index goes first, so
            # while it lacks the session no member asks for it.
            if (
                isinstance(target, IndexTarget)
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
                "not_on_upstox": len(not_on_upstox),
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
