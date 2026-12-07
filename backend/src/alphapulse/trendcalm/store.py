"""Every query behind the Trend 20 pages, and the `trendcalm` job that publishes each rule's
reviews and stores its record. Only this module writes `trendcalm_review` and `trendcalm_run`.
"""

import hashlib
import logging
import math
from array import array
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Engine, Float, cast, delete, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import BrokerBook, Reconciliation, check
from alphapulse.jobs.job import JobContext
from alphapulse.ledger.actions import pending
from alphapulse.ledger.rebuild import book_of
from alphapulse.lots.engine import FromTransaction
from alphapulse.lots.store import InstrumentHolding, holdings
from alphapulse.macro.store import latest_values
from alphapulse.market_calendar import Calendar
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import (
    CorporateAction,
    IndexBar,
    IndexMembership,
    Instrument,
    InstrumentSector,
    MacroSeries,
    PriceBar,
    Sector,
    TrendCalmReview,
    TrendCalmRun,
)
from alphapulse.models.enums import AssetClass, CorporateActionType, Source, Timeframe
from alphapulse.trendcalm import backtest, oil, rule
from alphapulse.trendcalm.rule import (
    Demerger,
    Leaver,
    LeftWhy,
    Measure,
    Member,
    OwnLot,
    Review,
    RuleSpec,
    StoredLeaver,
)

log = logging.getLogger(__name__)

# The newest runs kept of each rule; older ones are deleted.
RUNS_KEPT = 3
# How far back the job looks for the latest whole session: far enough to hold the
# `rule.WHOLE_LOOKBACK` sessions the coverage test compares a session with.
_RECENT = timedelta(days=40)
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
    """The latest whole session (`rule.whole_session`), so a run never works from a half-stored
    day, nor from a day after an empty one.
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
    found: dict[date, set[int]] = {}
    for on, instrument_id in session.execute(
        select(day, PriceBar.instrument_id).where(
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.instrument_id.in_(ids),
            PriceBar.starts_at >= datetime.combine(days[0], time(), IST),
        )
    ):
        found.setdefault(on, set()).add(instrument_id)
    present = [frozenset(found.get(d, ())) for d in days]
    for k in range(len(days) - 1, 0, -1):
        if rule.whole_session(present.__getitem__, k):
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
        "entered": m.entered.isoformat(),
        "entry_price": None if m.entry_price is None else str(m.entry_price),
        "rank": m.rank,
        "r12": _text(m.r12),
        "vol": _text(m.vol),
        "kept_young": m.kept_young,
    }


def _member(row: Mapping[str, Any]) -> Member:
    return Member(
        row["isin"],
        date.fromisoformat(row["entered"]),
        None if row["entry_price"] is None else Decimal(row["entry_price"]),
        row["rank"],
        _float(row["r12"]),
        _float(row["vol"]),
        row.get("kept_young", False),
    )


def _leaver_json(leaver: Leaver) -> dict[str, Any]:
    return {
        "isin": leaver.isin,
        "entered": leaver.entered.isoformat(),
        "entry_price": None if leaver.entry_price is None else str(leaver.entry_price),
        "why": leaver.why.value,
        "rank": leaver.rank,
        "keep_rank": leaver.keep_rank,
    }


def _leaver(row: Mapping[str, Any]) -> Leaver:
    return Leaver(
        row["isin"],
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
        row.universe_size,
        row.members.get("eligible", 0),
    )


def _store(
    session: Session,
    spec: RuleSpec,
    done: Review,
    now: datetime,
    *,
    is_open: bool,
    starting_point: bool = False,
) -> TrendCalmReview:
    row = TrendCalmReview(
        rule=spec.key,
        trade_date=done.trade,
        signal_date=done.signal,
        published_at=now,
        fingerprint=rule.fingerprint(spec),
        open=is_open,
        starting_point=starting_point,
        members={
            "rows": [_member_json(m) for m in done.members],
            "eligible": done.eligible,
            "rule_version": rule.RULE_VERSION,
        },
        leavers={"rows": [_leaver_json(x) for x in done.leavers]},
        entrants={"rows": list(done.entrants)},
        universe_size=done.universe,
    )
    session.add(row)
    session.flush()
    return row


def stored_reviews(session: Session, spec: RuleSpec) -> list[TrendCalmReview]:
    return list(
        session.scalars(
            select(TrendCalmReview)
            .where(TrendCalmReview.rule == spec.key)
            .order_by(TrendCalmReview.trade_date)
        )
    )


def latest_review(session: Session, spec: RuleSpec) -> TrendCalmReview | None:
    return session.scalars(
        select(TrendCalmReview)
        .where(TrendCalmReview.rule == spec.key)
        .order_by(TrendCalmReview.trade_date.desc())
        .limit(1)
    ).first()


def latest_members(session: Session, spec: RuleSpec) -> frozenset[str]:
    """The stocks of a rule's latest review. Empty before its first."""
    row = latest_review(session, spec)
    return frozenset() if row is None else frozenset(m["isin"] for m in row.members["rows"])


def stored_leavers(session: Session, spec: RuleSpec) -> list[StoredLeaver]:
    """Every stock that left a published review while he could hold it for this rule: since it
    joined, some review that listed it was published inside its sizing window, so he could have
    bought it. A review published after its window, such as the starting point, sized nothing.
    """
    found: list[StoredLeaver] = []
    buyable: dict[str, bool] = {}
    for row in stored_reviews(session, spec):
        found += [
            StoredLeaver(_leaver(x), row.trade_date)
            for x in row.leavers["rows"]
            if buyable.get(x["isin"], False)
        ]
        sized = row.published_at.astimezone(IST).date() <= rule.window_ends(row.trade_date)
        buyable = {m["isin"]: buyable.get(m["isin"], False) or sized for m in row.members["rows"]}
    return found


def starting_point(session: Session, spec: RuleSpec) -> TrendCalmReview | None:
    return session.scalars(
        select(TrendCalmReview)
        .where(TrendCalmReview.rule == spec.key, TrendCalmReview.starting_point)
        .limit(1)
    ).first()


def latest_run(session: Session, spec: RuleSpec) -> TrendCalmRun | None:
    return session.scalars(
        select(TrendCalmRun)
        .where(TrendCalmRun.rule == spec.key)
        .order_by(TrendCalmRun.taken_at.desc(), TrendCalmRun.id.desc())
        .limit(1)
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


def _missing(days: Sequence[date], i: int, calendar: Calendar) -> date | None:
    """The first trading session by the market calendar that has no bar around the month
    boundary after session `i`: the month's last session, or the next month's first. A signal
    taken from the bars alone would otherwise be an earlier session when the last one's bar is
    missing. None when both are stored.
    """
    day = days[i]
    following = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    last = calendar.previous_trading_day(following)
    if last != day:
        return last
    first = calendar.next_trading_day(day)
    if i + 1 < len(days) and days[i + 1] != first:
        return first
    return None


def _present(h: rule.History) -> Callable[[int], frozenset[int]]:
    """The stocks, by place, with a close on a session, worked out once per session asked."""
    cache: dict[int, frozenset[int]] = {}

    def present(k: int) -> frozenset[int]:
        if k not in cache:
            cache[k] = frozenset(n for n, close in enumerate(h.close) if close[k] == close[k])
        return cache[k]

    return present


@dataclass(frozen=True)
class Published:
    written: int
    # The review that cannot go on yet, as (signal, trade, the session whose closes it awaits):
    # a due review whose signal session is not whole, or an open one whose trade session is not.
    waiting: tuple[date, date, date] | None


def _publish(
    session: Session,
    h: rule.History,
    found: backtest.Inputs,
    walked: Sequence[Review],
    calendar: Calendar,
    now: datetime,
) -> Published:
    """For the rule of `found`: fill and close each open review whose trade session is whole,
    then store each review due from a whole signal session, each from the stored members of the
    one before. Closing first means a review is never worked out from members still missing
    their entry prices.
    """
    spec = found.spec
    # A partial session heals itself while it is the latest: `daily_bars` reads each target
    # from its last stored bar, so closes that land late arrive on a later hourly run, and the
    # next run here tries again. A bar Upstox skipped before a later stored bar is never read
    # again, so a missing month-end Nifty 50 bar holds the review for good until it is
    # repaired by hand (docs/DEPLOYMENT.md, "When Trend 20 waits for a missing bar").
    present = _present(h)

    def whole(day: date) -> bool:
        at = h.position.get(day)
        return at is not None and rule.whole_session(present, at)

    written = 0
    if not stored_reviews(session, spec):
        start = next(
            (
                done
                for done in reversed(walked)
                if whole(done.signal)
                and whole(done.trade)
                and _missing(h.days, h.position[done.signal], calendar) is None
            ),
            None,
        )
        if start is None:
            return Published(0, None)
        _store(session, spec, start, now, is_open=False, starting_point=True)
        written += 1
    for row in stored_reviews(session, spec):
        if not row.open:
            continue
        if not whole(row.trade_date):
            if row.trade_date > h.days[-1]:
                # Its trade session is still to come: no wait, and nothing after it is due.
                session.flush()
                return Published(written, None)
            # Nothing later is worked out from members still missing their entry prices.
            session.flush()
            return Published(written, (row.signal_date, row.trade_date, row.trade_date))
        at = h.position[row.trade_date]
        rows = []
        for m in row.members["rows"]:
            if m["entry_price"] is None and m["entered"] == row.trade_date.isoformat():
                price = rule.to_price(h.value_at(m["isin"], at))
                m = {**m, "entry_price": None if price is None else str(price)}
            rows.append(m)
        row.members = {**row.members, "rows": rows}
        row.open = False
        written += 1
    session.flush()
    latest = stored_reviews(session, spec)[-1]
    for i, trade in _signals(h.days, calendar):
        if trade <= latest.trade_date or i < rule.YEAR_SESSIONS:
            continue
        gap = _missing(h.days, i, calendar)
        if gap is not None:
            signal = gap if gap.month == h.days[i].month else h.days[i]
            return Published(written, (signal, calendar.next_trading_day(signal), gap))
        if not rule.whole_session(present, i):
            return Published(written, (h.days[i], trade, h.days[i]))
        standing = found.standings.get(i) or rule.boards(h, [i], spec)[i]
        t = h.position.get(trade) if whole(trade) else None
        done = rule.review(
            as_review(latest).members,
            standing,
            h.days[i],
            trade,
            rule.entry_prices(h, t),
            found.sectors,
            rule.prices_on(h),
        )
        latest = _store(session, spec, done, now, is_open=t is None)
        written += 1
        if t is None and trade in h.position:
            # Its trade session is stored but partial: nothing later is worked out from
            # members still missing their entry prices.
            return Published(written, (h.days[i], trade, trade))
    return Published(written, None)


def _restated(session: Session, spec: RuleSpec, walked: Sequence[Review]) -> bool:
    by_trade = {done.trade: done for done in walked}
    for row in reversed(stored_reviews(session, spec)):
        fresh = by_trade.get(row.trade_date)
        if fresh is None:
            continue
        return {m["isin"] for m in row.members["rows"]} != {m.isin for m in fresh.members}
    return False


@dataclass(frozen=True)
class Market:
    """What every rule works from on one session, read once a run."""

    history: rule.History
    nifty: array[float]
    # The eligible stocks' measures at every month-end session.
    measures: Mapping[int, Sequence[Measure]]
    sectors: Mapping[str, str]


def market(session: Session, stocks: Sequence[Stock], last: date) -> Market:
    days, nifty = sessions(session, last)
    h = rule.history(days, bars(session, stocks, days), demergers(session))
    return Market(h, nifty, rule.measures(h, rule.month_ends(days)), sectors(session, stocks))


def inputs(found: Market, spec: RuleSpec) -> backtest.Inputs:
    standings = {i: rule.board(eligible, spec) for i, eligible in found.measures.items()}
    return backtest.Inputs(spec, found.history, found.nifty, standings, found.sectors)


class RuleFailedError(RuntimeError):
    """A rule raised during a run. The rules that did not were stored."""


def take(engine: Engine, now: datetime, specs: Iterable[RuleSpec]) -> int:
    """Run each rule of `specs` on the latest whole session, each on its own (`_take`), from
    one read of the bars. A rule that raises is logged and the rules after it still run; the
    run then fails with every error, so System shows it. Does nothing for a rule once it has a
    run for this session (`_due`).
    """
    with Session(engine) as session:
        stocks = universe(session)
        last = latest_session(session, stocks)
        if last is None:
            return 0
        due = [spec for spec in specs if _due(session, spec, last)]
        if not due:
            return 0
        found = market(session, stocks, last)
    written = 0
    failed: list[tuple[str, Exception]] = []
    for spec in due:
        try:
            written += _take(engine, inputs(found, spec), last, now)
        except Exception as raised:
            log.exception("the %s rule failed on %s", spec.name, last)
            failed.append((spec.name, raised))
    if failed:
        raise RuleFailedError(
            "; ".join(f"{name}: {type(raised).__name__}: {raised}" for name, raised in failed)
        ) from failed[0][1]
    return written


def _due(session: Session, spec: RuleSpec, last: date) -> bool:
    """Whether `spec` has work on session `last`: no run for it and this session, a run that
    left a review waiting for its signal session's closes, or an open review whose trade
    session has come.
    """
    done = _run(session, spec, last)
    unfilled = session.scalar(
        select(TrendCalmReview.id)
        .where(
            TrendCalmReview.rule == spec.key,
            TrendCalmReview.open,
            TrendCalmReview.trade_date <= last,
        )
        .limit(1)
    )
    return done is None or done.record.get("waiting") is not None or unfilled is not None


def _take(engine: Engine, found: backtest.Inputs, last: date, now: datetime) -> int:
    """Publish what is due for one rule and store its run for session `last`. The reviews are
    committed before the record is built, so an error in the record cannot undo a review, and
    the last good run stays.
    """
    spec, h = found.spec, found.history
    walked = rule.walk(h, found.standings, found.sectors, spec)
    with Session(engine) as session:
        session.execute(select(func.pg_advisory_xact_lock(_LOCK)))
        published = _publish(session, h, found, walked, load_calendar(session), now)
        session.commit()
    if not walked:
        return published.written
    figures = backtest.record(found, walked)
    figures["caveats"] = backtest.caveats(figures, spec)
    figures["waiting"] = (
        None
        if published.waiting is None
        else {
            "signal_date": published.waiting[0].isoformat(),
            "trade_date": published.waiting[1].isoformat(),
            "prices_of": published.waiting[2].isoformat(),
        }
    )
    with Session(engine) as session:
        session.execute(select(func.pg_advisory_xact_lock(_LOCK)))
        restated = _restated(session, spec, walked)
        run = _run(session, spec, last)
        if run is None:
            session.add(
                TrendCalmRun(
                    rule=spec.key,
                    taken_at=now,
                    fingerprint=rule.fingerprint(spec),
                    last_session=last,
                    restated=restated,
                    record=figures,
                )
            )
        else:
            run.taken_at, run.restated, run.record = now, restated, figures
        session.flush()
        mine = TrendCalmRun.rule == spec.key
        keep = (
            select(TrendCalmRun.id)
            .where(mine)
            .order_by(TrendCalmRun.taken_at.desc(), TrendCalmRun.id.desc())
        )
        kept = list(session.scalars(keep.limit(RUNS_KEPT)))
        removed = session.scalars(
            delete(TrendCalmRun)
            .where(mine, TrendCalmRun.id.not_in(kept))
            .returning(TrendCalmRun.id)
        ).all()
        session.commit()
    return published.written + 1 + len(removed)


def _run(session: Session, spec: RuleSpec, last: date) -> TrendCalmRun | None:
    return session.scalars(
        select(TrendCalmRun).where(
            TrendCalmRun.rule == spec.key,
            TrendCalmRun.fingerprint == rule.fingerprint(spec),
            TrendCalmRun.last_session == last,
        )
    ).first()


def trendcalm(context: JobContext) -> int:
    """Every rule in `rule.RULES`. Commits its own work on `context.engine`: see `take`."""
    return take(context.engine, context.started_at, rule.RULES.values())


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


def oil_reading(session: Session) -> oil.Oil | None:
    """Brent in rupees against a year earlier, from FRED's two series as last revised."""

    def averages(code: str) -> dict[date, Decimal]:
        series = session.scalar(
            select(MacroSeries.id).where(
                MacroSeries.source == Source.FRED, MacroSeries.code == code
            )
        )
        return {} if series is None else latest_values(session, series)

    return oil.reading(averages(oil.BRENT), averages(oil.RUPEES_PER_DOLLAR))


def own_lots(
    session: Session, broker: BrokerBook | None, ids: Mapping[str, int], today: date
) -> dict[str, tuple[OwnLot, ...]]:
    """His open lots of each stock in `ids` (instrument id by ISIN), for the stocks whose
    imported trades account for exactly the shares Groww shows. A stock is left out, its buy
    dates and prices not known, when it has no imported trades, a count that differs, or a
    ledger that does not add up; when a split or bonus waits to be confirmed, since its
    prices and its lots are then on different bases; when a lot became his after Groww's
    sync; and when a lot came from a split, a bonus or a demerger, since a bonus share's year
    runs from its allotment, which the ledger does not hold.
    """
    if broker is None or not ids:
        return {}
    traded = {
        h.instrument_id
        for h in holdings(session)
        if isinstance(h, InstrumentHolding) and h.account_id == broker.account.id
    }
    found = {}
    for isin, instrument_id in ids.items():
        if instrument_id not in traded:
            continue
        book = book_of(session, InstrumentHolding(broker.account.id, instrument_id))
        if check(broker, instrument_id, book).status is not Reconciliation.RECONCILED:
            continue
        if pending(session, instrument_id, accounts=[broker.account.id], today=today):
            continue
        held = [lot for lot in book.lots if lot.remaining_quantity > 0]
        if any(
            lot.available_from > broker.as_of or not isinstance(lot.origin, FromTransaction)
            for lot in held
        ):
            continue
        found[isin] = tuple(
            OwnLot(lot.acquired_on, lot.remaining_quantity, lot.unit_cost) for lot in held
        )
    return found
