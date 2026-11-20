"""Adding, editing and removing watched names.

Each write runs in the caller's transaction, is audited with before and after under the entity
type `watchlist_entry`, and writes nothing when the values are the ones already stored. A name
moved to watchlist on the candidate board joins with origin candidate in the same transaction
(`decisions.move` calls `join_from_candidate`), and leaves when it moves out.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from alphapulse.instruments import listings
from alphapulse.models import AuditLog, Instrument, PriceBar, WatchlistEntry
from alphapulse.models.enums import AssetClass, Timeframe, WatchlistBook, WatchlistOrigin
from alphapulse.models.rules import WATCHLIST_CAP, WATCHLIST_NOTE_LENGTH

BOOK_NAMES: Mapping[WatchlistBook, str] = {
    WatchlistBook.LONG_TERM: "long-term",
    WatchlistBook.SHORT_TERM: "short-term",
}


class InvalidEntryError(ValueError):
    """The request itself is wrong, whatever is on the watchlist."""


class WatchlistRefusedError(ValueError):
    """What is on the watchlist does not allow the change."""


class NotWatchedError(LookupError):
    """The name is not on the watchlist."""


class UnknownInstrumentError(LookupError):
    """No instrument has the ISIN, and Upstox lists no share with it."""


BARS_NEXT_RUN = "Bars arrive with the next daily bars run."


def parse_note(text: str | None) -> str | None:
    """A note trimmed, None when blank."""
    note = (text or "").strip()
    if len(note) > WATCHLIST_NOTE_LENGTH:
        raise InvalidEntryError(
            f"The note is {len(note):,} characters. Keep it to {WATCHLIST_NOTE_LENGTH:,}."
        )
    return note or None


def label(instrument: Instrument) -> str:
    return instrument.symbol or instrument.name


def watched(session: Session, instrument: Instrument) -> WatchlistEntry | None:
    """The instrument's entry while it is on the watchlist."""
    row = session.get(WatchlistEntry, instrument.id)
    return row if row is not None and row.removed_at is None else None


def watched_count(session: Session) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(WatchlistEntry)
            .where(WatchlistEntry.removed_at.is_(None))
        )
        or 0
    )


def has_daily_bars(session: Session, instrument_id: int) -> bool:
    return bool(
        session.scalar(
            select(
                exists().where(
                    PriceBar.instrument_id == instrument_id, PriceBar.timeframe == Timeframe.DAY
                )
            )
        )
    )


def bars_fetchable(session: Session, instrument: Instrument) -> bool:
    """Whether the daily bars job can fetch the instrument once it is watched: it is in
    Upstox's latest instruments file.
    """
    return listings.listed(session, instrument.isin) is not None


def instrument_to_watch(session: Session, isin: str) -> Instrument:
    """The instrument with the ISIN, or a new equity instrument for a share Upstox lists. A
    fund unit is not made here, because its asset class is Kushagra's to give: he tracks it as
    a gold or silver ETF first.
    """
    found = listings.by_isin(session, isin)
    if found is not None:
        return found
    listing = listings.listed(session, isin)
    if listing is None:
        raise UnknownInstrumentError(
            f"No instrument has the ISIN {isin}, and Upstox's latest instruments file does not "
            "list it."
        )
    if not listings.is_share(listing):
        hint = (
            " Track it in Settings as a gold or silver ETF first."
            if listings.is_fund_unit(isin)
            else ""
        )
        raise InvalidEntryError(
            f"{listing.trading_symbol} is not a listed share, REIT or InvIT, so it cannot be "
            f"watched as one.{hint}"
        )
    return listings.from_listing(session, isin, listing, AssetClass.EQUITY)


def _json(row: WatchlistEntry) -> dict[str, Any]:
    return {
        "watched": row.removed_at is None,
        "book": row.book.value,
        "origin": row.origin.value,
        "note": row.note,
    }


def _audit(
    session: Session,
    instrument: Instrument,
    action: str,
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any],
    now: datetime,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="watchlist_entry",
            entity_id=instrument.isin,
            before=None if before is None else dict(before),
            after=dict(after),
        )
    )


def _make_room(session: Session, instrument: Instrument) -> None:
    if watched_count(session) >= WATCHLIST_CAP:
        raise WatchlistRefusedError(
            f"The watchlist holds {WATCHLIST_CAP} names, the plan's cap: the live feed follows "
            f"up to 50 holdings and 50 watched names. Remove one before adding "
            f"{label(instrument)}."
        )


def _place(
    session: Session,
    instrument: Instrument,
    book: WatchlistBook,
    origin: WatchlistOrigin,
    note: str | None,
    now: datetime,
) -> WatchlistEntry:
    _make_room(session, instrument)
    row = session.get(WatchlistEntry, instrument.id)
    before = None if row is None else _json(row)
    if row is None:
        row = WatchlistEntry(instrument_id=instrument.id)
        session.add(row)
    row.book, row.origin, row.note, row.added_at, row.removed_at = book, origin, note, now, None
    _audit(session, instrument, "watchlist_add", before, _json(row), now)
    session.flush()
    return row


def add_manual(
    session: Session,
    instrument: Instrument,
    book: WatchlistBook,
    note: str | None,
    *,
    now: datetime,
) -> WatchlistEntry:
    """Watch any instrument with stored daily bars or that Upstox lists, up to the cap. A
    watched name the daily bars job has not fetched yet gets its bars on its next run. A name
    removed before joins again as a new entry with the book and note given.
    """
    text = parse_note(note)
    row = watched(session, instrument)
    if row is not None:
        raise WatchlistRefusedError(
            f"{label(instrument)} is already on the watchlist, in the {BOOK_NAMES[row.book]} book."
        )
    if not has_daily_bars(session, instrument.id) and not bars_fetchable(session, instrument):
        raise InvalidEntryError(
            f"{label(instrument)} has no daily bars stored and is not in Upstox's latest "
            "instruments file, so the daily bars job cannot fetch any."
        )
    return _place(session, instrument, book, WatchlistOrigin.MANUAL, text, now)


def join_from_candidate(session: Session, instrument: Instrument, *, now: datetime) -> None:
    """A candidate moved to watchlist joins the long-term book, up to the cap. One already
    watched by hand keeps its book and note and takes origin candidate, so it leaves when the
    candidate moves out of watchlist.
    """
    row = watched(session, instrument)
    if row is None:
        _place(session, instrument, WatchlistBook.LONG_TERM, WatchlistOrigin.CANDIDATE, None, now)
    elif row.origin != WatchlistOrigin.CANDIDATE:
        before = _json(row)
        row.origin = WatchlistOrigin.CANDIDATE
        _audit(session, instrument, "watchlist_edit", before, _json(row), now)
        session.flush()


def leave_from_candidate(session: Session, instrument: Instrument, *, now: datetime) -> None:
    """A candidate moved out of watchlist leaves it."""
    row = watched(session, instrument)
    if row is not None:
        _take_off(session, instrument, row, now)


def edit(
    session: Session,
    instrument: Instrument,
    *,
    book: WatchlistBook | None = None,
    note: str | None = None,
    set_note: bool = False,
    now: datetime,
) -> bool:
    """Change a watched name's book, and its note when `set_note` (a blank note clears it).
    The same values again change nothing. Returns whether anything changed.
    """
    row = watched(session, instrument)
    if row is None:
        raise NotWatchedError(f"{label(instrument)} is not on the watchlist.")
    new_book = row.book if book is None else book
    new_note = parse_note(note) if set_note else row.note
    if (new_book, new_note) == (row.book, row.note):
        return False
    before = _json(row)
    row.book, row.note = new_book, new_note
    _audit(session, instrument, "watchlist_edit", before, _json(row), now)
    session.flush()
    return True


def remove(session: Session, instrument: Instrument, *, now: datetime) -> None:
    """Take a name added by hand off the watchlist. The row stays with `removed_at` set."""
    row = watched(session, instrument)
    if row is None:
        raise NotWatchedError(f"{label(instrument)} is not on the watchlist.")
    if row.origin == WatchlistOrigin.CANDIDATE:
        raise WatchlistRefusedError(
            f"{label(instrument)} joined from the candidate board. Move it to candidate or "
            "rejected there, which takes it off the watchlist."
        )
    _take_off(session, instrument, row, now)


def _take_off(session: Session, instrument: Instrument, row: WatchlistEntry, now: datetime) -> None:
    before = _json(row)
    row.removed_at = now
    _audit(session, instrument, "watchlist_remove", before, _json(row), now)
    session.flush()
