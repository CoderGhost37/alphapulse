"""Every query behind the fund picks: the stored month, his Groww holdings, closes, the fund
month's price range, news and sector readings, put together for `picks.method`. A fixed number
of queries whatever the portfolio's size.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import broker_book
from alphapulse.models import (
    FundMonth,
    FundStock,
    Instrument,
    InstrumentSector,
    NewsItem,
    NewsItemInstrument,
    PriceBar,
    ResearchRun,
    Sector,
    SectorScore,
)
from alphapulse.models.enums import AssetClass, NewsSource, SectorStage, Timeframe
from alphapulse.picks import method
from alphapulse.picks.method import Advice, Close, Consensus, Held, Month

NEWS_WINDOW = timedelta(days=14)
NEWS_PER_STOCK = 3


@dataclass(frozen=True)
class NewsLine:
    heading: str
    link: str
    published_at: datetime
    source: NewsSource


@dataclass(frozen=True)
class SectorReading:
    code: str
    name: str
    stage: SectorStage | None
    composite: Decimal | None
    run_at: datetime


@dataclass(frozen=True)
class MonthRange:
    """The lowest and highest the stock traded at in the fund month."""

    low: Decimal
    high: Decimal


@dataclass(frozen=True)
class Context:
    """What the app knows beside the rule, by instrument id. Context never changes an action."""

    closes: Mapping[int, Close]
    month_ranges: Mapping[int, MonthRange]
    news: Mapping[int, tuple[NewsLine, ...]]
    sectors: Mapping[int, SectorReading]


@dataclass(frozen=True)
class Today:
    consensus: Consensus
    advice: Advice
    # The IST date of Groww's latest sync, None before the first.
    holdings_as_of: date | None
    # Gold and silver ETFs he holds, which the rule leaves alone.
    left_alone: tuple[str, ...]
    context: Context


@dataclass(frozen=True)
class FundPicks:
    consensus: Consensus
    # The newest stored month when it is later than the current one, so under the floor.
    newer_month: Month | None
    # Every stored month, newest first.
    months: tuple[date, ...]
    held: frozenset[str]
    context: Context


def _month(row: FundMonth) -> Month:
    return Month(
        row.month,
        row.previous_month,
        row.schemes_read,
        row.schemes_expected,
        row.schemes_compared,
        row.imported_at,
        row.file_sha256,
    )


def _usable() -> Select[FundMonth]:
    return select(FundMonth).where(
        FundMonth.schemes_read * 100 >= FundMonth.schemes_expected * method.MIN_COVERAGE_PCT
    )


def current_month(session: Session) -> Month | None:
    """The latest month at or above the coverage floor."""
    row = session.scalars(_usable().order_by(FundMonth.month.desc()).limit(1)).first()
    return None if row is None else _month(row)


def _consensus(session: Session, month: Month) -> Consensus:
    rows = session.execute(
        select(FundStock, Instrument.id, Instrument.symbol)
        .outerjoin(Instrument, Instrument.isin == FundStock.isin)
        .where(FundStock.month == month.month)
    ).all()
    return method.consensus(
        month,
        (
            method.Stock(
                isin=row.isin,
                name=row.name,
                industry=row.industry,
                foreign=row.foreign,
                total_weight_pct=row.total_weight_pct,
                schemes=row.schemes,
                amcs=row.amcs,
                value_crore=row.value_crore,
                share_pct=row.share_pct,
                changes=method.Changes(row.added, row.increased, row.reduced, row.removed),
                previous_total_weight_pct=row.previous_total_weight_pct,
                previous_schemes=row.previous_schemes,
                instrument_id=instrument_id,
                symbol=symbol,
            )
            for row, instrument_id, symbol in rows
        ),
    )


@dataclass(frozen=True)
class _Book:
    as_of: date | None
    # Stocks, without their close yet.
    stocks: tuple[Held, ...]
    left_alone: tuple[str, ...]


def _book(session: Session) -> _Book:
    """His holdings at Groww's latest sync. Mutual fund units are not in the rule."""
    broker = broker_book(session)
    if broker is None:
        return _Book(None, (), ())
    held = [s for s in broker.snapshots.values() if s.quantity > 0]
    instruments = {
        i.id: i
        for i in session.scalars(
            select(Instrument).where(Instrument.id.in_([s.instrument_id for s in held]))
        )
    }
    stocks, left_alone = [], []
    for snapshot in held:
        if snapshot.instrument_id is None:
            continue
        instrument = instruments[snapshot.instrument_id]
        if instrument.asset_class is not AssetClass.EQUITY:
            left_alone.append(instrument.name)
            continue
        stocks.append(
            Held(
                isin=instrument.isin,
                name=instrument.name,
                symbol=instrument.symbol,
                instrument_id=instrument.id,
                quantity=snapshot.quantity,
                average_price=snapshot.average_price,
                close=None,
            )
        )
    stocks.sort(key=lambda h: h.isin)
    return _Book(broker.as_of, tuple(stocks), tuple(sorted(left_alone)))


def _closes(session: Session, ids: Collection[int], now: datetime) -> dict[int, Close]:
    rows = session.execute(
        select(PriceBar.instrument_id, PriceBar.starts_at, PriceBar.close)
        .where(
            PriceBar.instrument_id.in_(ids),
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at <= now,
        )
        .ext(distinct_on(PriceBar.instrument_id))
        .order_by(PriceBar.instrument_id, PriceBar.starts_at.desc())
    )
    return {
        instrument_id: Close(starts_at.astimezone(IST).date(), close)
        for instrument_id, starts_at, close in rows
    }


def _month_ranges(session: Session, ids: Collection[int], month: date) -> dict[int, MonthRange]:
    start = datetime.combine(month, time(), IST)
    end = datetime.combine((month + timedelta(days=32)).replace(day=1), time(), IST)
    rows = session.execute(
        select(PriceBar.instrument_id, func.min(PriceBar.low), func.max(PriceBar.high))
        .where(
            PriceBar.instrument_id.in_(ids),
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at >= start,
            PriceBar.starts_at < end,
        )
        .group_by(PriceBar.instrument_id)
    )
    return {instrument_id: MonthRange(low, high) for instrument_id, low, high in rows}


def _news(session: Session, ids: Collection[int], now: datetime) -> dict[int, tuple[NewsLine, ...]]:
    newest = (
        func.row_number()
        .over(
            partition_by=NewsItemInstrument.instrument_id,
            order_by=(NewsItem.published_at.desc(), NewsItem.id.desc()),
        )
        .label("newest")
    )
    ranked = (
        select(NewsItemInstrument.instrument_id, NewsItem, newest)
        .join(NewsItem, NewsItem.id == NewsItemInstrument.news_item_id)
        .where(
            NewsItemInstrument.instrument_id.in_(ids),
            NewsItem.published_at > now - NEWS_WINDOW,
            NewsItem.published_at <= now,
        )
        .subquery()
    )
    found: dict[int, list[NewsLine]] = {}
    for row in session.execute(
        select(ranked)
        .where(ranked.c.newest <= NEWS_PER_STOCK)
        .order_by(ranked.c.instrument_id, ranked.c.newest)
    ):
        found.setdefault(row.instrument_id, []).append(
            NewsLine(row.heading, row.link, row.published_at, row.source)
        )
    return {instrument_id: tuple(lines) for instrument_id, lines in found.items()}


def _sectors(session: Session, ids: Collection[int]) -> dict[int, SectorReading]:
    latest = select(ResearchRun.id).order_by(ResearchRun.taken_at.desc()).limit(1)
    rows = session.execute(
        select(
            InstrumentSector.instrument_id,
            Sector.code,
            Sector.name,
            SectorScore.stage,
            SectorScore.composite,
            ResearchRun.taken_at,
        )
        .join(Sector, Sector.code == InstrumentSector.sector_code)
        .join(SectorScore, SectorScore.sector_code == Sector.code)
        .join(ResearchRun, ResearchRun.id == SectorScore.run_id)
        .where(
            InstrumentSector.instrument_id.in_(ids),
            SectorScore.run_id == latest.scalar_subquery(),
        )
    )
    return {
        instrument_id: SectorReading(code, name, stage, composite, taken_at)
        for instrument_id, code, name, stage, composite, taken_at in rows
    }


def _context(session: Session, ids: Collection[int], month: date, now: datetime) -> Context:
    return Context(
        _closes(session, ids, now),
        _month_ranges(session, ids, month),
        _news(session, ids, now),
        _sectors(session, ids),
    )


def _pick_ids(consensus: Consensus, depth: int = method.LIST_SIZE) -> set[int]:
    return {
        r.stock.instrument_id for r in consensus.ranked[:depth] if r.stock.instrument_id is not None
    }


def _priced(stocks: Sequence[Held], closes: Mapping[int, Close]) -> list[Held]:
    return [replace(h, close=closes.get(h.instrument_id)) for h in stocks]


def today(session: Session, now: datetime) -> Today | None:
    """None when no usable month is stored."""
    month = current_month(session)
    if month is None:
        return None
    consensus = _consensus(session, month)
    book = _book(session)
    ids = _pick_ids(consensus) | {h.instrument_id for h in book.stocks}
    context = _context(session, ids, month.month, now)
    advice = method.advise(consensus, _priced(book.stocks, context.closes), context.closes)
    return Today(consensus, advice, book.as_of, book.left_alone, context)


def fund_picks(session: Session, now: datetime, month: date | None = None) -> FundPicks | None:
    """The current month, or the stored `month` asked for. None when there is none."""
    stored = [
        _month(row) for row in session.scalars(select(FundMonth).order_by(FundMonth.month.desc()))
    ]
    current = next((m for m in stored if m.usable), None)
    chosen = current if month is None else next((m for m in stored if m.month == month), None)
    if chosen is None:
        return None
    newest = stored[0]
    newer = newest if current is None or newest.month > current.month else None
    consensus = _consensus(session, chosen)
    book = _book(session)
    return FundPicks(
        consensus,
        newer,
        tuple(m.month for m in stored),
        frozenset(h.isin for h in book.stocks),
        _context(session, _pick_ids(consensus), chosen.month, now),
    )


def listed_isins(session: Session) -> set[str]:
    """ISINs of the current month's stocks down to the exit rank. The funds' list is the same
    whoever reads it, so it says nothing of his holdings.
    """
    month = current_month(session)
    if month is None:
        return set()
    return {r.stock.isin for r in _consensus(session, month).ranked[: method.EXIT_RANK]}


def book_isins(session: Session) -> set[str]:
    """ISINs of every stock in Groww's latest holdings."""
    return {h.isin for h in _book(session).stocks}


def pick_isins(session: Session) -> list[str]:
    """`listed_isins` and `book_isins`: the names whose prices and news the picks need."""
    return sorted(listed_isins(session) | book_isins(session))
