from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import WatchlistBook, WatchlistOrigin

# The plan's cap on watched names: the feed's 100 live symbols less up to 50 holdings.
WATCHLIST_CAP = 50
WATCHLIST_NOTE_LENGTH = 500


class WatchlistEntry(Base):
    """A name Kushagra watches, one row per instrument. Removing it sets `removed_at` and a
    re-add clears it, so the row stays; every add, edit and removal is in `audit_log`.
    """

    __tablename__ = "watchlist_entry"
    __table_args__ = (
        CheckConstraint("note <> '' AND note = btrim(note)", name="note_trimmed"),
        CheckConstraint("removed_at >= added_at", name="removed_after_added"),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    book: Mapped[WatchlistBook]
    origin: Mapped[WatchlistOrigin]
    added_at: Mapped[datetime]
    note: Mapped[str | None] = mapped_column(String(WATCHLIST_NOTE_LENGTH))
    removed_at: Mapped[datetime | None]
