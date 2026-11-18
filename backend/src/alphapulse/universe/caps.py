"""AMFI market-cap lists as AlphaPulse captured them, and the list in use at any moment.

The only writer of `cap_list`, `cap_list_entry` and `cap_list_capture`. It writes nothing
else: instruments, index membership, sectors and the audit log stay as the index import left
them. Lists are joined to instruments by exact ISIN only when read, so the lists and the index
file can be loaded in either order.

The list in use at a moment is the one for the latest six-month period among those captured by
then, and within a period the latest capture. So a list for an older period stays history, and
a corrected or reverted file for the current period takes over. Capture times come from one
clock read made while holding the import lock, so the later of two imports gets the later
time, as long as the wall clock does not run backwards.
"""

import hashlib
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Row, Select, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST, Clock
from alphapulse.models import CapList, CapListCapture, CapListEntry, IndexMembership, Instrument
from alphapulse.models.enums import CapCategory, Source
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore
from alphapulse.universe.amfi_caps import CapFileError, read_cap_file
from alphapulse.universe.importer import NIFTY_500

# Its own lock: nothing here is written by the index import, so the two never wait on each other.
_LOCK_KEY = int.from_bytes(
    hashlib.blake2b(b"alphapulse.amfi_cap_lists", digest_size=8).digest(), "big", signed=True
)
DEFAULT_FILE_NAME = "amfi-market-cap.xlsx"


class CaptureOutcome(StrEnum):
    # These bytes were already the latest capture for their period. Nothing was written.
    UNCHANGED = "unchanged"
    # Captured, and the list in use now.
    IN_USE = "in_use"
    # Captured as history: a list for a later period stays in use.
    HISTORY = "history"


@dataclass(frozen=True)
class Capture:
    id: int
    list_id: int
    period_end: date
    entries: int
    captured_at: datetime
    # The file as this upload stored it.
    raw_artifact_id: int


@dataclass(frozen=True)
class MemberCounts:
    """How an index's current members fall on one list."""

    members: int
    large: int
    mid: int
    small: int
    not_in_list: int


@dataclass(frozen=True)
class CapImport:
    outcome: CaptureOutcome
    # The capture of the uploaded file: this upload's, or for UNCHANGED the earlier one.
    uploaded: Capture
    in_use: Capture
    members: MemberCounts


@dataclass(frozen=True)
class Listed:
    rank: int
    category: CapCategory
    average_crore: Decimal
    company_name: str


class Unlisted(StrEnum):
    # A list is in use and this ISIN is not on it.
    NOT_IN_LIST = "not_in_list"
    # No list had been captured by then.
    NOT_LOADED = "not_loaded"


type CapState = Listed | Unlisted


@dataclass(frozen=True)
class CapClasses:
    in_use: Capture | None
    listed: Mapping[str, Listed] = field(default_factory=dict)

    def state(self, isin: str) -> CapState:
        if self.in_use is None:
            return Unlisted.NOT_LOADED
        return self.listed.get(isin, Unlisted.NOT_IN_LIST)


def stored_name(file_name: str) -> str:
    """The upload's own file name without any folder or control characters."""
    name = re.split(r"[\\/]", file_name)[-1]
    name = "".join(character for character in name if character.isprintable()).strip()
    return name[:255] or DEFAULT_FILE_NAME


def import_cap_file(
    session: Session, store: RawStore, *, file_name: str, content: bytes, clock: Clock
) -> CapImport:
    """Capture one AMFI file in the caller's transaction, all of it or none.

    Imports wait for each other until the earlier one's transaction ends, and only then read
    the clock. Raises CapFileError for a file AMFI's layout does not match or whose period has
    not ended yet.
    """
    parsed = read_cap_file(content)
    sha256 = hashlib.sha256(content).hexdigest()
    session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))
    now = clock()
    today = now.astimezone(IST).date()
    if parsed.period_end > today:
        raise CapFileError(
            f"the file covers six months ending {parsed.period_end:%d %b %Y}, after today "
            f"({today:%d %b %Y} in IST)"
        )
    latest = session.execute(
        _captures()
        .where(CapList.period_end == parsed.period_end)
        .order_by(CapListCapture.captured_at.desc(), CapListCapture.id.desc())
        .limit(1)
    ).one_or_none()
    if latest is not None and latest.sha256 == sha256:
        uploaded = _capture(latest)
        in_use = selected(session, at=now) or uploaded
        return CapImport(
            CaptureOutcome.UNCHANGED, uploaded, in_use, member_counts(session, in_use.list_id)
        )

    artifact = store.put(
        session,
        source=Source.AMFI,
        name=stored_name(file_name),
        content=content,
        content_type=XLSX_MEDIA_TYPE,
        fetched_at=now,
    )
    list_id = session.scalar(select(CapList.id).where(CapList.sha256 == sha256))
    if list_id is None:
        record = CapList(sha256=sha256, period_end=parsed.period_end, entries=len(parsed.entries))
        session.add(record)
        session.flush()
        list_id = record.id
        session.execute(
            insert(CapListEntry),
            [
                {
                    "list_id": list_id,
                    "isin": entry.isin,
                    "rank": entry.rank,
                    "company_name": entry.company_name,
                    "category": entry.category,
                    "average_crore": entry.average_crore,
                }
                for entry in parsed.entries
            ],
        )
    if artifact.sha256 != sha256:
        raise RuntimeError(
            f"raw artifact {artifact.id} holds {artifact.sha256}, not the list's file {sha256}"
        )
    capture = CapListCapture(list_id=list_id, raw_artifact_id=artifact.id, captured_at=now)
    session.add(capture)
    session.flush()
    uploaded = Capture(
        capture.id, list_id, parsed.period_end, len(parsed.entries), now, artifact.id
    )
    in_use = selected(session, at=now) or uploaded
    outcome = CaptureOutcome.IN_USE if in_use.id == capture.id else CaptureOutcome.HISTORY
    return CapImport(outcome, uploaded, in_use, member_counts(session, in_use.list_id))


def _captures() -> Select[CapListCapture, str, date, int]:
    return select(CapListCapture, CapList.sha256, CapList.period_end, CapList.entries).join(
        CapList, CapList.id == CapListCapture.list_id
    )


def _capture(row: Row[CapListCapture, str, date, int]) -> Capture:
    capture, _sha256, period_end, entries = row
    return Capture(
        capture.id,
        capture.list_id,
        period_end,
        entries,
        capture.captured_at,
        capture.raw_artifact_id,
    )


def selected(session: Session, *, at: datetime) -> Capture | None:
    """The capture in use at `at`: of those made by then, the latest period's latest capture."""
    found = session.execute(
        _captures()
        .where(CapListCapture.captured_at <= at)
        .order_by(
            CapList.period_end.desc(), CapListCapture.captured_at.desc(), CapListCapture.id.desc()
        )
        .limit(1)
    ).one_or_none()
    return _capture(found) if found is not None else None


def captures(session: Session, *, limit: int) -> list[Capture]:
    """The latest captures, newest first."""
    rows = session.execute(
        _captures()
        .order_by(CapListCapture.captured_at.desc(), CapListCapture.id.desc())
        .limit(limit)
    )
    return [_capture(row) for row in rows]


def cap_classes(session: Session, *, at: datetime, isins: Collection[str]) -> CapClasses:
    """Each ISIN's place on the list in use at `at`, matched exactly. An ISIN that changed, as
    TD Power's did, is not on a list that has only the old one.
    """
    in_use = selected(session, at=at)
    if in_use is None or not isins:
        return CapClasses(in_use)
    entries = session.scalars(
        select(CapListEntry).where(
            CapListEntry.list_id == in_use.list_id, CapListEntry.isin.in_(isins)
        )
    )
    return CapClasses(
        in_use,
        {
            entry.isin: Listed(entry.rank, entry.category, entry.average_crore, entry.company_name)
            for entry in entries
        },
    )


def member_counts(session: Session, list_id: int, index_code: str = NIFTY_500) -> MemberCounts:
    members = (
        select(Instrument.isin)
        .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
        .where(IndexMembership.index_code == index_code, IndexMembership.valid_to.is_(None))
    )
    total = session.scalar(select(func.count()).select_from(members.subquery())) or 0
    by_category: dict[CapCategory, int] = {
        category: count
        for category, count in session.execute(
            select(CapListEntry.category, func.count())
            .where(CapListEntry.list_id == list_id, CapListEntry.isin.in_(members))
            .group_by(CapListEntry.category)
        ).all()
    }
    listed = sum(by_category.values())
    return MemberCounts(
        members=total,
        large=by_category.get(CapCategory.LARGE, 0),
        mid=by_category.get(CapCategory.MID, 0),
        small=by_category.get(CapCategory.SMALL, 0),
        not_in_list=total - listed,
    )
