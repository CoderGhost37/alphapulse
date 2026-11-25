"""Every query behind the Trend and Calm page, and the `trendcalm` job that publishes reviews and
stores the record. Only this module writes `trendcalm_review` and `trendcalm_run`.
"""

import hashlib
import math
from array import array
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Float, cast, delete, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.market_calendar import Calendar
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import (
    CorporateAction,
    IndexBar,
    IndexMembership,
    Instrument,
    InstrumentSector,
    PriceBar,
    Sector,
    TrendCalmReview,
    TrendCalmRun,
)
from alphapulse.models.enums import AssetClass, CorporateActionType, Timeframe
from alphapulse.trendcalm import backtest, rule
from alphapulse.trendcalm.rule import (
    Demerger,
    Leaver,
    LeftWhy,
    Member,
    Move,
    Review,
    Sleeve,
    StoredLeaver,
)

# The newest runs kept; older ones are deleted.
RUNS_KEPT = 3
# How far back the job looks for the latest whole session.
_RECENT = timedelta(days=21)
_LOCK = int.from_bytes(
    hashlib.blake2b(b"alphapulse.trendcalm", digest_size=8).digest(), "big", signed=True
)


@dataclass(frozen=True)
class Stock:
    instrument_id: int
    isin: str


def universe(session: Session) -> list[Stock]:
    """Today's equity members of the universe index."""
    rows = session.execute(
        select(Instrument.id, Instrument.isin)
        .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
        .where(
            IndexMembership.index_code == rule.UNIVERSE_INDEX,
            IndexMembership.valid_to.is_(None),
            Instrument.asset_class == AssetClass.EQUITY,
        )
        .order_by(Instrument.isin)
    )
    return [Stock(instrument_id, isin) for instrument_id, isin in rows]


def _bar_day() -> Any:
    return cast(func.timezone("Asia/Kolkata", PriceBar.starts_at), Date)


def latest_session(session: Session, stocks: Sequence[Stock]) -> date | None:
    """The latest session whose closes are stored for `PUBLISH_COVERAGE_PCT` percent of the
    stocks that had a close on the session before. A session counts only once it is whole, so
    a run never works from a half-stored day.
    """
    ids = [s.instrument_id for s in stocks]
    if not ids:
        return None
    newest = session.scalar(
        select(func.max(PriceBar.starts_at)).where(
            PriceBar.timeframe == Timeframe.DAY, PriceBar.instrument_id.in_(ids)
        )
    )
    if newest is None:
        return None
    newest_day = newest.astimezone(IST).date()
    days = list(
        session.scalars(
            select(IndexBar.day)
            .where(
                IndexBar.index_code == rule.SESSION_INDEX,
                IndexBar.day <= newest_day,
                IndexBar.day >= newest_day - _RECENT,
            )
            .order_by(IndexBar.day)
        )
    )
    if len(days) < 2:
        return None
    day = _bar_day()
    counts: dict[date, int] = dict(
        session.execute(
            select(day, func.count())
            .where(
                PriceBar.timeframe == Timeframe.DAY,
                PriceBar.instrument_id.in_(ids),
                PriceBar.starts_at >= datetime.combine(days[0], time(), IST),
            )
            .group_by(day)
        ).all()
    )
    for k in range(len(days) - 1, 0, -1):
        have, before = counts.get(days[k], 0), counts.get(days[k - 1], 0)
        if have > 0 and have * 100 >= before * rule.PUBLISH_COVERAGE_PCT:
            return days[k]
    return None


def sectors(session: Session, stocks: Sequence[Stock]) -> dict[str, str]:
    by_id = {s.instrument_id: s.isin for s in stocks}
    rows = session.execute(
        select(InstrumentSector.instrument_id, InstrumentSector.sector_code).where(
            InstrumentSector.instrument_id.in_(by_id)
        )
    )
    return {by_id[instrument_id]: code for instrument_id, code in rows}


def demergers(session: Session) -> list[Demerger]:
    """Confirmed demergers with a cost share. The parent's closes before the ex-date still
    include the part that left, so they are scaled down by it.
    """
    rows = session.execute(
        select(Instrument.isin, CorporateAction.ex_date, CorporateAction.cost_share_percent)
        .join(Instrument, Instrument.id == CorporateAction.instrument_id)
        .where(
            CorporateAction.type == CorporateActionType.DEMERGER,
            CorporateAction.confirmed_at.is_not(None),
            CorporateAction.cost_share_percent.is_not(None),
        )
        .order_by(CorporateAction.ex_date)
    )
    return [Demerger(isin, ex_date, share) for isin, ex_date, share in rows if share is not None]


def sessions(session: Session, last: date) -> tuple[list[date], array[float]]:
    """The sessions up to `last` and the session index's close on each."""
    rows = session.execute(
        select(IndexBar.day, cast(IndexBar.close, Float))
        .where(IndexBar.index_code == rule.SESSION_INDEX, IndexBar.day <= last)
        .order_by(IndexBar.day)
    ).all()
    return [day for day, _ in rows], array("d", [close for _, close in rows])


def bars(
    session: Session, stocks: Sequence[Stock], days: Sequence[date]
) -> dict[str, tuple[array[float], array[float]]]:
    """Each stock's closes and volumes aligned to `days`, NaN where it has no bar. The bars are
    read as a stream, never as a list of rows.
    """
    position = {day: k for k, day in enumerate(days)}
    by_id = {s.instrument_id: s.isin for s in stocks}
    n = len(days)
    found: dict[int, tuple[array[float], array[float]]] = {
        s.instrument_id: (array("d", [math.nan]) * n, array("d", [math.nan]) * n) for s in stocks
    }
    if not days:
        return {by_id[k]: v for k, v in found.items()}
    end = datetime.combine(days[-1] + timedelta(days=1), time(), IST)
    day = _bar_day()
    stream = session.execute(
        select(
            PriceBar.instrument_id, day, cast(PriceBar.close, Float), cast(PriceBar.volume, Float)
        )
        .where(
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.instrument_id.in_(by_id),
            PriceBar.starts_at < end,
        )
        .execution_options(yield_per=20000)
    )
    for instrument_id, on, close, volume in stream:
        k = position.get(on)
        if k is None:
            continue
        closes, volumes = found[instrument_id]
        closes[k] = close
        volumes[k] = volume
    return {by_id[k]: v for k, v in found.items()}


# ---------------------------------------------------------------- stored reviews


def _text(value: float | None) -> str | None:
    return None if value is None else f"{value:.6f}"


def _float(value: str | None) -> float | None:
    return None if value is None else float(value)


def _member_json(m: Member) -> dict[str, Any]:
    return {
        "isin": m.isin,
        "sleeve": m.sleeve.value,
        "entered": m.entered.isoformat(),
        "entry_price": None if m.entry_price is None else str(m.entry_price),
        "trend_rank": m.trend_rank,
        "calm_rank": m.calm_rank,
        "r12": _text(m.r12),
        "vol": _text(m.vol),
    }


def _member(row: Mapping[str, Any]) -> Member:
    return Member(
        row["isin"],
        Sleeve(row["sleeve"]),
        date.fromisoformat(row["entered"]),
        None if row["entry_price"] is None else Decimal(row["entry_price"]),
        row["trend_rank"],
        row["calm_rank"],
        _float(row["r12"]),
        _float(row["vol"]),
    )


def _leaver_json(leaver: Leaver) -> dict[str, Any]:
    return {
        "isin": leaver.isin,
        "sleeve": leaver.sleeve.value,
        "entered": leaver.entered.isoformat(),
        "entry_price": None if leaver.entry_price is None else str(leaver.entry_price),
        "why": leaver.why.value,
        "rank": leaver.rank,
        "keep_rank": leaver.keep_rank,
    }


def _leaver(row: Mapping[str, Any]) -> Leaver:
    return Leaver(
        row["isin"],
        Sleeve(row["sleeve"]),
        date.fromisoformat(row["entered"]),
        None if row["entry_price"] is None else Decimal(row["entry_price"]),
        LeftWhy(row["why"]),
        row["rank"],
        row["keep_rank"],
    )


def as_review(row: TrendCalmReview) -> Review:
    return Review(
        row.signal_date,
        row.trade_date,
        tuple(_member(m) for m in row.members["rows"]),
        tuple(_leaver(x) for x in row.leavers["rows"]),
        tuple(row.entrants["rows"]),
        tuple(Move(x["isin"], Sleeve(x["from"]), Sleeve(x["to"])) for x in row.moved["rows"]),
        row.universe_size,
        row.members.get("eligible", 0),
    )


def _store(session: Session, done: Review, now: datetime, is_open: bool) -> TrendCalmReview:
    row = TrendCalmReview(
        trade_date=done.trade,
        signal_date=done.signal,
        published_at=now,
        fingerprint=rule.fingerprint(),
        open=is_open,
        members={"rows": [_member_json(m) for m in done.members], "eligible": done.eligible},
        leavers={"rows": [_leaver_json(x) for x in done.leavers]},
        entrants={"rows": list(done.entrants)},
        moved={
            "rows": [
                {"isin": x.isin, "from": x.from_sleeve.value, "to": x.to_sleeve.value}
                for x in done.moved
            ]
        },
        universe_size=done.universe,
    )
    session.add(row)
    session.flush()
    return row


def stored_reviews(session: Session) -> list[TrendCalmReview]:
    return list(session.scalars(select(TrendCalmReview).order_by(TrendCalmReview.trade_date)))


def latest_review(session: Session) -> TrendCalmReview | None:
    return session.scalars(
        select(TrendCalmReview).order_by(TrendCalmReview.trade_date.desc()).limit(1)
    ).first()


def stored_leavers(session: Session) -> list[StoredLeaver]:
    return [
        StoredLeaver(_leaver(x), row.trade_date)
        for row in stored_reviews(session)
        for x in row.leavers["rows"]
    ]


def latest_run(session: Session) -> TrendCalmRun | None:
    return session.scalars(
        select(TrendCalmRun).order_by(TrendCalmRun.taken_at.desc(), TrendCalmRun.id.desc()).limit(1)
    ).first()


def _signals(days: Sequence[date], calendar: Calendar) -> list[tuple[int, date]]:
    """Each signal session's position and its trade session. The last stored session's next
    session comes from the market calendar, so a review can be published before it trades.
    """
    out = []
    for i, day in enumerate(days):
        following = days[i + 1] if i + 1 < len(days) else calendar.next_trading_day(day)
        if following.month != day.month and day.month in rule.SIGNAL_MONTHS:
            out.append((i, following))
    return out


def _publish(
    session: Session,
    h: rule.History,
    found: backtest.Inputs,
    walked: Sequence[Review],
    calendar: Calendar,
    now: datetime,
) -> int:
    """Store each review not yet stored, each from the stored members of the one before, and
    fill the entry prices of an open review once its trade session is stored.
    """
    written = 0
    stored = stored_reviews(session)
    if not stored:
        if not walked:
            return 0
        stored = [_store(session, walked[-1], now, is_open=False)]
        written += 1
    latest = stored[-1]
    for i, trade in _signals(h.days, calendar):
        if trade <= latest.trade_date or i < rule.YEAR_SESSIONS:
            continue
        standing = found.standings.get(i) or rule.boards(h, [i])[i]
        t = h.position.get(trade)
        done = rule.review(
            as_review(latest).members,
            standing,
            h.days[i],
            trade,
            rule.entry_prices(h, t),
            found.sectors,
            rule.prices_on(h),
        )
        latest = _store(session, done, now, is_open=t is None)
        written += 1
    for row in stored_reviews(session):
        t = h.position.get(row.trade_date)
        if not row.open or t is None:
            continue
        rows = []
        for m in row.members["rows"]:
            if m["entry_price"] is None and m["entered"] == row.trade_date.isoformat():
                price = rule.to_price(h.value_at(m["isin"], t))
                m = {**m, "entry_price": None if price is None else str(price)}
            rows.append(m)
        row.members = {**row.members, "rows": rows}
        row.open = False
        written += 1
    session.flush()
    return written


def _restated(session: Session, walked: Sequence[Review]) -> bool:
    by_trade = {done.trade: done for done in walked}
    for row in reversed(stored_reviews(session)):
        fresh = by_trade.get(row.trade_date)
        if fresh is None:
            continue
        mine = {(m["isin"], m["sleeve"]) for m in row.members["rows"]}
        return mine != {(m.isin, m.sleeve.value) for m in fresh.members}
    return False


def inputs(session: Session, last: date) -> tuple[backtest.Inputs, list[Stock]]:
    stocks = universe(session)
    days, nifty = sessions(session, last)
    h = rule.history(days, bars(session, stocks, days), demergers(session))
    return (
        backtest.Inputs(h, nifty, rule.boards(h, rule.month_ends(days)), sectors(session, stocks)),
        stocks,
    )


def take(session: Session, now: datetime) -> int:
    """Publish what is due and store one run for the latest whole session, in the caller's
    transaction. Does nothing once a run exists for this rule and session.
    """
    session.execute(select(func.pg_advisory_xact_lock(_LOCK)))
    stocks = universe(session)
    last = latest_session(session, stocks)
    if last is None:
        return 0
    fingerprint = rule.fingerprint()
    done = session.scalar(
        select(TrendCalmRun.id).where(
            TrendCalmRun.fingerprint == fingerprint, TrendCalmRun.last_session == last
        )
    )
    if done is not None:
        return 0
    found, _ = inputs(session, last)
    h = found.history
    walked = rule.walk(h, found.standings, found.sectors)
    written = _publish(session, h, found, walked, load_calendar(session), now)
    if not walked:
        return written
    figures = backtest.record(found, walked)
    figures["caveats"] = backtest.caveats(figures)
    session.add(
        TrendCalmRun(
            taken_at=now,
            fingerprint=fingerprint,
            last_session=last,
            restated=_restated(session, walked),
            record=figures,
        )
    )
    session.flush()
    keep = select(TrendCalmRun.id).order_by(TrendCalmRun.taken_at.desc(), TrendCalmRun.id.desc())
    kept = list(session.scalars(keep.limit(RUNS_KEPT)))
    removed = session.scalars(
        delete(TrendCalmRun).where(TrendCalmRun.id.not_in(kept)).returning(TrendCalmRun.id)
    ).all()
    return written + 1 + len(removed)


def trendcalm(context: JobContext) -> int:
    return take(context.session, context.started_at)


@dataclass(frozen=True)
class Named:
    isin: str
    name: str
    symbol: str | None
    sector_code: str | None
    sector_name: str | None


def named(session: Session, isins: Sequence[str]) -> dict[str, Named]:
    rows = session.execute(
        select(Instrument.isin, Instrument.name, Instrument.symbol, Sector.code, Sector.name)
        .outerjoin(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .outerjoin(Sector, Sector.code == InstrumentSector.sector_code)
        .where(Instrument.isin.in_(isins))
    )
    return {
        isin: Named(isin, name, symbol, code, sector_name)
        for isin, name, symbol, code, sector_name in rows
    }


def closes(session: Session, isins: Sequence[str], now: datetime) -> dict[str, rule.Close]:
    """Each stock's latest daily close at `now`, as stored."""
    rows = session.execute(
        select(Instrument.isin, PriceBar.starts_at, PriceBar.close)
        .join(PriceBar, PriceBar.instrument_id == Instrument.id)
        .where(
            Instrument.isin.in_(isins),
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at <= now,
        )
        .ext(distinct_on(Instrument.isin))
        .order_by(Instrument.isin, PriceBar.starts_at.desc())
    )
    return {
        isin: rule.Close(starts_at.astimezone(IST).date(), close) for isin, starts_at, close in rows
    }
