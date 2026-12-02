"""Every query behind the fund picks: the stored month, his Groww holdings, closes, the fund
month's price range, news and sector readings, put together for `picks.method`. A fixed number
of queries whatever the portfolio's size.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import BrokerBook, broker_book
from alphapulse.models import (
    FundChangeMonth,
    FundChangeStock,
    FundMonth,
    FundSchemeChange,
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
from alphapulse.models.enums import (
    AssetClass,
    NewsSource,
    SchemeChangeStatus,
    SectorStage,
    Timeframe,
)
from alphapulse.picks import conviction, method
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


def disclosure_month(row: FundMonth) -> Month:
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
    return None if row is None else disclosure_month(row)


def current_month_hash(session: Session) -> tuple[date, str] | None:
    """The current month and its file's hash, read from the database, not the session."""
    row = session.execute(
        _usable()
        .with_only_columns(FundMonth.month, FundMonth.file_sha256)
        .order_by(FundMonth.month.desc())
        .limit(1)
    ).first()
    return None if row is None else (row.month, row.file_sha256)


def consensus_stock(
    row: FundStock, instrument_id: int | None = None, symbol: str | None = None
) -> method.Stock:
    return method.Stock(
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


def consensus_of(session: Session, month: Month) -> Consensus:
    rows = session.execute(
        select(FundStock, Instrument.id, Instrument.symbol)
        .outerjoin(Instrument, Instrument.isin == FundStock.isin)
        .where(FundStock.month == month.month)
    ).all()
    return method.consensus(
        month,
        (consensus_stock(row, instrument_id, symbol) for row, instrument_id, symbol in rows),
    )


@dataclass(frozen=True)
class StockBook:
    as_of: date | None
    # Stocks, without their close yet.
    stocks: tuple[Held, ...]
    left_alone: tuple[str, ...]


def stock_book(session: Session, broker: BrokerBook | None) -> StockBook:
    """His holdings at Groww's latest sync, `broker`. Mutual fund units are not in the rule."""
    if broker is None:
        return StockBook(None, (), ())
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
    return StockBook(broker.as_of, tuple(stocks), tuple(sorted(left_alone)))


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


def context_of(
    session: Session, ids: Collection[int], month: date, now: datetime, *, details: bool = True
) -> Context:
    """The closes, and with `details` the month's ranges, the news and the sectors."""
    if not details:
        return Context(_closes(session, ids, now), {}, {}, {})
    return Context(
        _closes(session, ids, now),
        _month_ranges(session, ids, month),
        _news(session, ids, now),
        _sectors(session, ids),
    )


def listed_ids(consensus: Consensus, depth: int = method.LIST_SIZE) -> set[int]:
    return {
        r.stock.instrument_id for r in consensus.ranked[:depth] if r.stock.instrument_id is not None
    }


def priced(stocks: Sequence[Held], closes: Mapping[int, Close]) -> list[Held]:
    return [replace(h, close=closes.get(h.instrument_id)) for h in stocks]


def today(session: Session, now: datetime) -> Today | None:
    """None when no usable month is stored."""
    month = current_month(session)
    if month is None:
        return None
    consensus = consensus_of(session, month)
    book = stock_book(session, broker_book(session))
    ids = listed_ids(consensus) | {h.instrument_id for h in book.stocks}
    context = context_of(session, ids, month.month, now)
    advice = method.advise(consensus, priced(book.stocks, context.closes), context.closes)
    return Today(consensus, advice, book.as_of, book.left_alone, context)


def fund_picks(session: Session, now: datetime, month: date | None = None) -> FundPicks | None:
    """The current month, or the stored `month` asked for. None when there is none."""
    stored = [
        disclosure_month(row)
        for row in session.scalars(select(FundMonth).order_by(FundMonth.month.desc()))
    ]
    current = next((m for m in stored if m.usable), None)
    chosen = current if month is None else next((m for m in stored if m.month == month), None)
    if chosen is None:
        return None
    newest = stored[0]
    newer = newest if current is None or newest.month > current.month else None
    consensus = consensus_of(session, chosen)
    book = stock_book(session, broker_book(session))
    return FundPicks(
        consensus,
        newer,
        tuple(m.month for m in stored),
        frozenset(h.isin for h in book.stocks),
        context_of(session, listed_ids(consensus), chosen.month, now),
    )


def listed_isins(session: Session) -> set[str]:
    """ISINs of the current month's stocks down to the exit rank. The funds' list is the same
    whoever reads it, so it says nothing of his holdings.
    """
    month = current_month(session)
    if month is None:
        return set()
    return {r.stock.isin for r in consensus_of(session, month).ranked[: method.EXIT_RANK]}


def book_isins(session: Session) -> set[str]:
    """ISINs of every stock in Groww's latest holdings."""
    return {h.isin for h in stock_book(session, broker_book(session)).stocks}


def pick_isins(session: Session) -> list[str]:
    """`listed_isins` and `book_isins`: the names whose prices and news the picks need."""
    return sorted(listed_isins(session) | book_isins(session))


@dataclass(frozen=True)
class ChangeMonth:
    month: date
    previous_month: date
    schemes_compared: int
    schemes_expected: int
    amcs_not_compared: tuple[str, ...]
    imported_at: datetime


@dataclass(frozen=True)
class Conviction:
    month: ChangeMonth
    stocks: tuple[conviction.Running, ...]
    held: frozenset[str]


@dataclass(frozen=True)
class ConvictionStock:
    month: ChangeMonth
    stock: conviction.Stock
    schemes: tuple[conviction.SchemeLine, ...]


def change_month(session: Session, month: date | None = None) -> ChangeMonth | None:
    query = select(FundChangeMonth).order_by(FundChangeMonth.month.desc()).limit(1)
    if month is not None:
        query = query.where(FundChangeMonth.month == month)
    row = session.scalars(query).first()
    if row is None:
        return None
    return ChangeMonth(
        row.month,
        row.previous_month,
        row.schemes_compared,
        row.schemes_expected,
        tuple(row.amcs_not_compared),
        row.imported_at,
    )


def scheme_change(row: FundSchemeChange) -> conviction.SchemeChange:
    return conviction.SchemeChange(
        isin=row.isin,
        category=row.category,
        scheme=row.scheme,
        amc=row.amc,
        diversified=row.diversified,
        status=row.status,
        previous_weight_pct=row.previous_weight_pct,
        weight_pct=row.weight_pct,
        shares_change_pct=row.shares_change_pct,
    )


def change_stock(row: FundChangeStock) -> conviction.Stock:
    return conviction.Stock(row.isin, row.name, row.industry, row.foreign)


def _tallies(session: Session, month: date) -> dict[str, conviction.Tally]:
    status = FundSchemeChange.status
    rows = session.execute(
        select(
            FundSchemeChange.isin,
            func.count().filter(status != SchemeChangeStatus.ADDED),
            func.count().filter(
                status.in_([SchemeChangeStatus.REDUCED, SchemeChangeStatus.REMOVED])
            ),
            func.count().filter(status == SchemeChangeStatus.ADDED),
        )
        .where(FundSchemeChange.month == month)
        .group_by(FundSchemeChange.isin)
    )
    return {isin: conviction.Tally(holders, cut, first) for isin, holders, cut, first in rows}


# Two years of stored months is as far back as a streak is followed; a longer one reads "at least".
STREAK_MONTHS = 24


def _earlier_months(session: Session, month: ChangeMonth) -> list[date]:
    """The stored change months before `month` along the `previous_month` chain, newest first,
    at most `STREAK_MONTHS`.
    """
    previous: dict[date, date] = {
        later: earlier
        for later, earlier in session.execute(
            select(FundChangeMonth.month, FundChangeMonth.previous_month).where(
                FundChangeMonth.month < month.month
            )
        )
    }
    chain: list[date] = []
    at = month.previous_month
    while at in previous and len(chain) < STREAK_MONTHS:
        chain.append(at)
        at = previous[at]
    return chain


def _earlier(
    session: Session, month: ChangeMonth, buys: Iterable[conviction.ConvictionBuy]
) -> conviction.Earlier:
    """The earlier months' rows for the bought stocks, one query per month, until no buy's run
    is still going.
    """
    going = {buy.change.key for buy in buys}
    found: list[dict[conviction.SchemeKey, conviction.SchemeChange]] = []
    for earlier in _earlier_months(session, month):
        if not going:
            break
        rows = session.scalars(
            select(FundSchemeChange).where(
                FundSchemeChange.month == earlier,
                FundSchemeChange.isin.in_({isin for isin, _, _ in going}),
            )
        )
        changes = {change.key: change for change in map(scheme_change, rows)}
        found.append(changes)
        going = {
            key
            for key in going
            if key in changes and conviction.conviction_buy(changes[key]) is not None
        }
    return found


def fund_conviction(session: Session, month: date | None = None) -> Conviction | None:
    """The stocks fund managers kept buying in the newest stored change month, or in `month`.
    None when that month is not stored.
    """
    found = change_month(session, month)
    if found is None:
        return None
    increased = session.scalars(
        select(FundSchemeChange).where(
            FundSchemeChange.month == found.month,
            FundSchemeChange.status == SchemeChangeStatus.INCREASED,
        )
    )
    stocks = {
        row.isin: change_stock(row)
        for row in session.scalars(
            select(FundChangeStock).where(FundChangeStock.month == found.month)
        )
    }
    listed = conviction.conviction_list(
        stocks, (scheme_change(row) for row in increased), _tallies(session, found.month)
    )
    earlier = _earlier(session, found, (buy for stock in listed for buy in stock.buys))
    return Conviction(
        found,
        tuple(conviction.running(stock, earlier) for stock in listed),
        frozenset(book_isins(session)),
    )


def conviction_stock(session: Session, month: ChangeMonth, isin: str) -> ConvictionStock | None:
    """Every compared scheme's change in one stock. None when no compared scheme held it."""
    stock = session.get(FundChangeStock, (month.month, isin))
    if stock is None:
        return None
    changes = [
        scheme_change(row)
        for row in session.scalars(
            select(FundSchemeChange).where(
                FundSchemeChange.month == month.month, FundSchemeChange.isin == isin
            )
        )
    ]
    buys = (buy for buy in map(conviction.conviction_buy, changes) if buy is not None)
    return ConvictionStock(
        month,
        change_stock(stock),
        conviction.stock_schemes(changes, _earlier(session, month, buys)),
    )
