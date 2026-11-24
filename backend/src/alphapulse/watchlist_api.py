"""What the Watchlist screen reads and changes: the watched names by book with their end-of-day
readings, the instruments that can be added, and manual adds, edits and removals.
"""

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import exists, select

from alphapulse.auth_api import BookVisible
from alphapulse.clock import IST
from alphapulse.http_body import problems
from alphapulse.instruments import listings
from alphapulse.maths import Working
from alphapulse.models import (
    Candidate,
    Instrument,
    InstrumentSector,
    PriceBar,
    Sector,
    UpstoxInstrument,
    WatchlistEntry,
)
from alphapulse.models.enums import (
    AssetClass,
    CandidateState,
    Timeframe,
    UpstoxSegment,
    WatchlistBook,
    WatchlistOrigin,
)
from alphapulse.models.rules import WATCHLIST_CAP
from alphapulse.scoring.sector_index import STALE_DAYS
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.watchlist import entries
from alphapulse.watchlist.entries import (
    InvalidEntryError,
    NotWatchedError,
    UnknownInstrumentError,
    WatchlistRefusedError,
)
from alphapulse.watchlist.readings import Change, Indicator, Reading, readings

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])

# Longer than a note may be after trimming, so a refusal can say how long it was.
NoteText = Annotated[str, StringConstraints(max_length=4000)]


class SeedOut(BaseModel):
    first_day: date
    last_day: date
    description: str


class StepOut(BaseModel):
    day: date
    outputs: dict[str, Exact | None]
    inputs: dict[str, Exact] = Field(description="Every input the step used, by name.")


class WorkingOut(BaseModel):
    indicator: str
    formula: str
    parameters: dict[str, int]
    sessions: int = Field(description="Stored sessions the indicator read, the whole history.")
    first_day: date = Field(description="The first stored session it read.")
    seed: SeedOut | None
    first_value_day: date
    steps: list[StepOut] = Field(description="The last few sessions, oldest first.")


class IndicatorOut(BaseModel):
    value: Exact | None
    relative: Exact | None = Field(
        description="ATR as a percent of the close, or the close above (+) or below (-) the "
        "EMA in percent. Null for RSI."
    )
    reason: str | None = Field(description="Why there is no value.")
    working: WorkingOut | None


class ChangeOut(BaseModel):
    percent: Exact | None
    wanted: date = Field(description="The day the change is measured from.")
    base_day: date | None = Field(description="The session whose close it is measured from.")
    base_close: Exact | None
    reason: str | None = Field(description="Why there is no change.")


class RangeOut(BaseModel):
    since: date = Field(description="The window is the sessions after this day.")
    sessions: int
    partial: bool = Field(description="The stored history starts after `since`.")
    high: Exact
    high_day: date
    low: Exact
    low_day: date
    from_high: Exact = Field(description="Percent, at most 0.")
    from_low: Exact = Field(description="Percent, at least 0.")


class PricesOut(BaseModel):
    close: Exact
    day: date = Field(description="The IST session of the latest stored close.")
    first_day: date
    sessions: int
    stale: str | None = Field(
        description=f"Why the latest close is more than {STALE_DAYS} days old. Null when fresh."
    )
    change_1d: ChangeOut
    change_1m: ChangeOut
    change_3m: ChangeOut
    range_52w: RangeOut
    rsi_14: IndicatorOut
    atr_14: IndicatorOut
    ema_50: IndicatorOut
    ema_200: IndicatorOut


class WatchlistRowOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    asset_class: AssetClass
    sector_code: str | None
    sector_name: str | None
    book: WatchlistBook
    origin: WatchlistOrigin
    added_at: IstDatetime
    note: str | None
    candidate_state: CandidateState | None = Field(
        description="Its state on the candidate board. Null when research never started."
    )
    prices: PricesOut | None
    missing: str | None = Field(description="Why there are no prices.")


class WatchlistBookOut(BaseModel):
    book: WatchlistBook
    rows: list[WatchlistRowOut]


class WatchlistOut(BaseModel):
    as_of: date = Field(description="Today in IST. Readings use the bars stored up to it.")
    cap: int
    watched: int
    books: list[WatchlistBookOut] = Field(description="Both books, long-term first.")


class WatchlistEntryOut(BaseModel):
    isin: str
    book: WatchlistBook
    origin: WatchlistOrigin
    added_at: IstDatetime
    note: str | None
    removed_at: IstDatetime | None


class WatchableOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    asset_class: AssetClass
    sector_name: str | None
    watched: bool
    has_bars: bool | None = Field(
        description="Daily bars are stored. Without them a watched name gets its bars on the "
        "next daily bars run. Null while the portfolio is locked, because bars are stored for "
        "every name he holds."
    )


class WatchlistAddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    isin: Annotated[str, StringConstraints(max_length=12)]
    book: WatchlistBook
    note: NoteText | None = Field(default=None, description="Trimmed, up to 500 characters.")


class WatchlistEditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    book: WatchlistBook | None = Field(default=None, description="Unchanged when not given.")
    note: NoteText | None = Field(
        default=None, description="Unchanged when not given; blank or null clears it."
    )


def _working(working: Working | None, days: Sequence[date]) -> WorkingOut | None:
    if working is None:
        return None
    seed = working.seed
    return WorkingOut(
        indicator=working.indicator,
        formula=working.formula,
        parameters=dict(working.parameters),
        sessions=len(days),
        first_day=days[0],
        seed=None
        if seed is None
        else SeedOut(
            first_day=days[seed.first_bar],
            last_day=days[seed.last_bar],
            description=seed.description,
        ),
        first_value_day=days[working.first_value_bar],
        steps=[
            StepOut(day=days[step.bar], outputs=dict(step.outputs), inputs=dict(step.inputs))
            for step in working.steps
        ],
    )


def _indicator(indicator: Indicator, days: Sequence[date]) -> IndicatorOut:
    return IndicatorOut(
        value=indicator.value,
        relative=indicator.relative,
        reason=indicator.reason,
        working=_working(indicator.working, days),
    )


def _change(change: Change) -> ChangeOut:
    return ChangeOut(
        percent=change.percent,
        wanted=change.wanted,
        base_day=None if change.base is None else change.base.day,
        base_close=None if change.base is None else change.base.close,
        reason=change.reason,
    )


def _stale(reading: Reading, today: date) -> str | None:
    if reading.latest.day >= today - timedelta(days=STALE_DAYS):
        return None
    day = reading.latest.day
    return (
        f"The latest stored close is from {day.day} {day:%b %Y}. The daily bars job fetches "
        "every watched name Upstox lists, so Upstox has sent no newer bar or the job has not "
        "run since."
    )


def _missing(db: Db, instrument: Instrument) -> str:
    if entries.bars_fetchable(db, instrument):
        return entries.BARS_NEXT_RUN
    return (
        f"No daily bars are stored for {entries.label(instrument)}, and it is not in Upstox's "
        "latest instruments file, so the daily bars job cannot fetch any."
    )


def _prices(reading: Reading, today: date) -> PricesOut:
    days, span = reading.days, reading.range_52w
    return PricesOut(
        close=reading.latest.close,
        day=reading.latest.day,
        first_day=days[0],
        sessions=len(days),
        stale=_stale(reading, today),
        change_1d=_change(reading.change_1d),
        change_1m=_change(reading.change_1m),
        change_3m=_change(reading.change_3m),
        range_52w=RangeOut(
            since=span.since,
            sessions=span.sessions,
            partial=span.partial,
            high=span.high.high,
            high_day=span.high.day,
            low=span.low.low,
            low_day=span.low.day,
            from_high=span.from_high,
            from_low=span.from_low,
        ),
        rsi_14=_indicator(reading.rsi, days),
        atr_14=_indicator(reading.atr, days),
        ema_50=_indicator(reading.ema[50], days),
        ema_200=_indicator(reading.ema[200], days),
    )


def _entry_out(isin: str, row: WatchlistEntry) -> WatchlistEntryOut:
    return WatchlistEntryOut(
        isin=isin,
        book=row.book,
        origin=row.origin,
        added_at=row.added_at,
        note=row.note,
        removed_at=row.removed_at,
    )


def _instrument(db: Db, isin: str) -> Instrument:
    found = db.scalars(select(Instrument).where(Instrument.isin == isin)).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No instrument has the ISIN {isin}.")
    return found


@router.get("")
def get_watchlist(db: Db, now: Now) -> WatchlistOut:
    """Every watched name by book, with its end-of-day reading from the daily bars stored up
    to today, computed when read.
    """
    today = now.astimezone(IST).date()
    found = db.execute(
        select(WatchlistEntry, Instrument, Sector, Candidate.state)
        .join(Instrument, Instrument.id == WatchlistEntry.instrument_id)
        .outerjoin(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .outerjoin(Sector, Sector.code == InstrumentSector.sector_code)
        .outerjoin(Candidate, Candidate.instrument_id == Instrument.id)
        .where(WatchlistEntry.removed_at.is_(None))
        .order_by(Instrument.symbol, Instrument.name)
    ).all()
    read = readings(db, [entry.instrument_id for entry, *_ in found], today)
    books: dict[WatchlistBook, list[WatchlistRowOut]] = {book: [] for book in WatchlistBook}
    for entry, instrument, sector, candidate_state in found:
        reading = read[entry.instrument_id]
        books[entry.book].append(
            WatchlistRowOut(
                isin=instrument.isin,
                symbol=instrument.symbol,
                name=instrument.name,
                asset_class=instrument.asset_class,
                sector_code=None if sector is None else sector.code,
                sector_name=None if sector is None else sector.name,
                book=entry.book,
                origin=entry.origin,
                added_at=entry.added_at,
                note=entry.note,
                candidate_state=candidate_state,
                prices=None if reading is None else _prices(reading, today),
                missing=None if reading is not None else _missing(db, instrument),
            )
        )
    return WatchlistOut(
        as_of=today,
        cap=WATCHLIST_CAP,
        watched=len(found),
        books=[WatchlistBookOut(book=book, rows=rows) for book, rows in books.items()],
    )


@router.get("/instruments")
def get_watchable(db: Db, book_visible: BookVisible) -> list[WatchableOut]:
    """What a manual add takes, and whether each is watched now: every instrument with stored
    daily bars or in Upstox's latest instruments file, and every share, REIT or InvIT Upstox
    lists that has no instrument yet. A fund unit is here only once tracked as a gold or silver
    ETF, which gives it an instrument. While the portfolio is locked, only what Upstox lists,
    and without `has_bars`.
    """
    has_bars = exists().where(
        PriceBar.instrument_id == Instrument.id, PriceBar.timeframe == Timeframe.DAY
    )
    on_upstox = exists().where(
        UpstoxInstrument.isin == Instrument.isin,
        UpstoxInstrument.segment == UpstoxSegment.NSE_EQ,
        UpstoxInstrument.removed_on.is_(None),
    )
    found = db.execute(
        select(
            Instrument,
            Sector.name,
            WatchlistEntry.removed_at,
            WatchlistEntry.instrument_id,
            has_bars,
        )
        .outerjoin(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .outerjoin(Sector, Sector.code == InstrumentSector.sector_code)
        .outerjoin(WatchlistEntry, WatchlistEntry.instrument_id == Instrument.id)
        .where(has_bars | on_upstox if book_visible else on_upstox)
    ).all()
    rows = [
        WatchableOut(
            isin=instrument.isin,
            symbol=instrument.symbol,
            name=instrument.name,
            asset_class=instrument.asset_class,
            sector_name=sector_name,
            watched=entry_id is not None and removed_at is None,
            has_bars=bars if book_visible else None,
        )
        for instrument, sector_name, removed_at, entry_id, bars in found
    ]
    shares = db.scalars(
        select(UpstoxInstrument).where(
            UpstoxInstrument.segment == UpstoxSegment.NSE_EQ,
            UpstoxInstrument.removed_on.is_(None),
            UpstoxInstrument.isin.like(f"{listings.COMPANY_PREFIX}%"),
            UpstoxInstrument.series.in_(listings.SHARE_SERIES),
            ~exists().where(Instrument.isin == UpstoxInstrument.isin),
        )
    )
    rows += [
        WatchableOut(
            isin=listing.isin or "",
            symbol=listing.trading_symbol,
            name=listing.name,
            asset_class=AssetClass.EQUITY,
            sector_name=None,
            watched=False,
            has_bars=False if book_visible else None,
        )
        for listing in shares
    ]
    return sorted(rows, key=lambda row: (row.symbol or "", row.name))


@router.post("", responses=problems(404, 409, 422))
def add_entry(body: WatchlistAddIn, db: Db, now: Now) -> WatchlistEntryOut:
    """Watch an instrument with stored daily bars, or any share, REIT, InvIT or tracked ETF
    Upstox lists, in a book, with an optional note. A name without bars gets them on the next
    daily bars run. The watchlist holds at most 50 names.
    """
    try:
        instrument = entries.instrument_to_watch(db, body.isin)
        row = entries.add_manual(db, instrument, body.book, body.note, now=now)
    except UnknownInstrumentError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except WatchlistRefusedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except InvalidEntryError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _entry_out(instrument.isin, row)


@router.patch("/{isin}", responses=problems(404, 422))
def edit_entry(isin: str, body: WatchlistEditIn, db: Db, now: Now) -> WatchlistEntryOut:
    """Change a watched name's book or note. The same values again change nothing."""
    instrument = _instrument(db, isin)
    try:
        entries.edit(
            db,
            instrument,
            book=body.book,
            note=body.note,
            set_note="note" in body.model_fields_set,
            now=now,
        )
    except NotWatchedError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except InvalidEntryError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _entry_out(instrument.isin, db.get_one(WatchlistEntry, instrument.id))


@router.delete("/{isin}", responses=problems(404, 409))
def remove_entry(isin: str, db: Db, now: Now) -> WatchlistEntryOut:
    """Take a name added by hand off the watchlist. A name that joined from the candidate board
    leaves when it moves out of watchlist there.
    """
    instrument = _instrument(db, isin)
    try:
        entries.remove(db, instrument, now=now)
    except NotWatchedError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except WatchlistRefusedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    db.commit()
    return _entry_out(instrument.isin, db.get_one(WatchlistEntry, instrument.id))
