"""Capturing AMFI market-cap lists: what each upload writes, which list is in use at a moment,
how members join on ISIN, and that nothing outside the cap tables changes.
"""

import hashlib
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from amfi_workbook import DEC_2025, JUN_2026, book, workbook
from conftest import FakeClock, host_limit
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from alphapulse.db import Base
from alphapulse.models import (
    CapList,
    CapListCapture,
    CapListEntry,
    Instrument,
    InstrumentSector,
    RawArtifact,
)
from alphapulse.models.enums import CapCategory, SectorBasis, Source
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore, StoredArtifact
from alphapulse.universe.amfi_caps import CapFileError
from alphapulse.universe.caps import (
    CapImport,
    CaptureOutcome,
    Listed,
    MemberCounts,
    Unlisted,
    cap_classes,
    captures,
    import_cap_file,
    selected,
    stored_name,
)
from alphapulse.universe.importer import NIFTY_500, import_constituents

NIFTY_FILE = (Path(__file__).parent / "fixtures" / "universe" / "ind_nifty500list.csv").read_bytes()
NOW = datetime(2026, 11, 18, 4, 0, tzinfo=UTC)
JUN_BOOK = book(JUN_2026)
JUN = workbook(JUN_BOOK)
# The same period with HDFC Bank's average corrected.
JUN_CORRECTED = workbook(JUN_BOOK.with_row(replace(JUN_BOOK.row(2), average="1286453.25")))
DEC = workbook(book(DEC_2025))
HDFC_BANK, TD_POWER = "INE040A01034", "INE419M01035"
# Nifty 500 members among the fixture's real June rows: Reliance, HDFC Bank, Bharti Airtel,
# Cipla and GAIL (large); Bosch, Siemens Energy, Embassy REIT, Bagmane REIT, Godfrey Phillips
# and Godrej Industries (mid); Navin Fluorine, Tata Investment and Brookfield REIT (small).
JUN_MEMBERS = MemberCounts(members=500, large=5, mid=6, small=3, not_in_list=486)
CAP_TABLES = ("cap_list", "cap_list_entry", "cap_list_capture", "raw_artifact")
OTHER_TABLES = (
    "instrument",
    "index_import",
    "index_membership",
    "sector",
    "instrument_sector",
    "audit_log",
)


@pytest.fixture
def session(clean_ops: Engine) -> Iterator[Session]:
    with Session(clean_ops) as session:
        yield session


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path)


def capture(
    session: Session, store: RawStore, content: bytes, clock: FakeClock, name: str = "a.xlsx"
) -> CapImport:
    result = import_cap_file(session, store, file_name=name, content=content, clock=clock)
    session.commit()
    return result


def load_nifty(session: Session, store: RawStore) -> None:
    import_constituents(
        session,
        store,
        index_code=NIFTY_500,
        as_of=date(2026, 11, 17),
        file_name="ind_nifty500list.csv",
        content=NIFTY_FILE,
        now=NOW,
    )
    session.commit()


def counts(session: Session) -> dict[str, int]:
    return {
        table: session.scalar(select(func.count()).select_from(Base.metadata.tables[table])) or 0
        for table in CAP_TABLES
    }


def nifty_members(session: Session) -> list[str]:
    return list(session.scalars(select(Instrument.isin)))


def average_at(session: Session, at: datetime, isin: str = HDFC_BANK) -> Decimal | Unlisted:
    state = cap_classes(session, at=at, isins=[isin]).state(isin)
    return state.average_crore if isinstance(state, Listed) else state


def test_a_first_file_is_stored_as_uploaded_and_in_use(session: Session, store: RawStore) -> None:
    result = capture(
        session, store, JUN, FakeClock(NOW), "AverageMarketCapitalization30Jun2026.xlsx"
    )

    assert result.outcome is CaptureOutcome.IN_USE
    assert result.uploaded == result.in_use
    assert (result.in_use.period_end, result.in_use.entries) == (date(2026, 6, 30), 5427)
    assert result.in_use.captured_at == NOW
    artifact = session.get_one(RawArtifact, result.in_use.raw_artifact_id)
    sha256 = hashlib.sha256(JUN).hexdigest()
    assert (artifact.source, artifact.name, artifact.sha256, artifact.content_type) == (
        Source.AMFI,
        "AverageMarketCapitalization30Jun2026.xlsx",
        sha256,
        XLSX_MEDIA_TYPE,
    )
    assert store.read(sha256) == JUN
    assert session.scalar(select(CapList.sha256)) == sha256
    assert counts(session) == {
        "cap_list": 1,
        "cap_list_entry": 5427,
        "cap_list_capture": 1,
        "raw_artifact": 1,
    }


def test_every_entry_is_stored_with_its_exact_average(session: Session, store: RawStore) -> None:
    capture(session, store, JUN, FakeClock(NOW))

    stored = {
        entry.rank: entry
        for entry in session.scalars(select(CapListEntry).where(CapListEntry.rank.in_([1, 5427])))
    }
    assert (stored[1].isin, stored[1].category, stored[1].company_name) == (
        "INE002A01018",
        CapCategory.LARGE,
        "Reliance Industries Ltd",
    )
    assert stored[1].average_crore == Decimal("1873286.7750478899")
    assert stored[5427].average_crore == Decimal("0.024500000000000001")


@pytest.mark.parametrize("nifty_first", [True, False], ids=["nifty-first", "amfi-first"])
def test_members_join_on_exact_isin_whichever_file_comes_first(
    session: Session, store: RawStore, nifty_first: bool
) -> None:
    clock = FakeClock(NOW)
    if nifty_first:
        load_nifty(session, store)
    result = capture(session, store, JUN, clock)
    if not nifty_first:
        assert result.members == MemberCounts(0, 0, 0, 0, 0)
        load_nifty(session, store)

    classes = cap_classes(session, at=clock.now, isins=nifty_members(session))

    assert classes.state(HDFC_BANK) == Listed(
        2, CapCategory.LARGE, Decimal("1286453.2326860451"), "HDFC Bank Ltd."
    )
    assert classes.state(TD_POWER) is Unlisted.NOT_IN_LIST
    states = [classes.state(isin) for isin in nifty_members(session)]
    listed = [state.category for state in states if isinstance(state, Listed)]
    assert (
        MemberCounts(
            members=len(states),
            large=listed.count(CapCategory.LARGE),
            mid=listed.count(CapCategory.MID),
            small=listed.count(CapCategory.SMALL),
            not_in_list=states.count(Unlisted.NOT_IN_LIST),
        )
        == JUN_MEMBERS
    )
    if nifty_first:
        assert result.members == JUN_MEMBERS


def test_before_any_list_every_member_is_not_loaded(session: Session, store: RawStore) -> None:
    load_nifty(session, store)
    capture(session, store, JUN, FakeClock(NOW))

    earlier = NOW - timedelta(microseconds=1)
    assert average_at(session, earlier) is Unlisted.NOT_LOADED
    assert average_at(session, NOW) == Decimal("1286453.2326860451")


def test_a_repeat_under_another_name_writes_nothing(session: Session, store: RawStore) -> None:
    clock = FakeClock(NOW)
    first = capture(session, store, JUN, clock, "a.xlsx")
    before = counts(session)

    repeat = capture(session, store, JUN, clock, "copy of a.xlsx")

    assert repeat.outcome is CaptureOutcome.UNCHANGED
    assert repeat.uploaded == repeat.in_use == first.in_use
    assert counts(session) == before
    assert session.scalars(select(RawArtifact.name)).all() == ["a.xlsx"]


@pytest.mark.parametrize("third_name", ["a.xlsx", "a again.xlsx"], ids=["same-name", "renamed"])
def test_a_correction_and_a_reversion_each_take_over_their_period(
    session: Session, store: RawStore, third_name: str
) -> None:
    clock = FakeClock(NOW, step=timedelta(hours=1))
    a = capture(session, store, JUN, clock, "a.xlsx")
    b = capture(session, store, JUN_CORRECTED, clock, "b.xlsx")
    again = capture(session, store, JUN, clock, third_name)

    assert [r.outcome for r in (a, b, again)] == [CaptureOutcome.IN_USE] * 3
    assert again.in_use.list_id == a.in_use.list_id != b.in_use.list_id
    assert again.in_use.captured_at == NOW + timedelta(hours=2)
    assert counts(session) == {
        "cap_list": 2,
        "cap_list_entry": 2 * 5427,
        "cap_list_capture": 3,
        "raw_artifact": 2 if third_name == "a.xlsx" else 3,
    }
    # The raw store keeps the first fetch of identical bytes, which is not when they came back.
    third = session.get_one(RawArtifact, again.in_use.raw_artifact_id)
    assert third.fetched_at == (NOW if third_name == "a.xlsx" else NOW + timedelta(hours=2))
    assert [average_at(session, c.in_use.captured_at) for c in (a, b, again)] == [
        Decimal("1286453.2326860451"),
        Decimal("1286453.25"),
        Decimal("1286453.2326860451"),
    ]


def test_an_older_period_is_kept_as_history(session: Session, store: RawStore) -> None:
    clock = FakeClock(NOW, step=timedelta(hours=1))
    june = capture(session, store, JUN, clock, "jun.xlsx")

    december = capture(session, store, DEC, clock, "dec.xlsx")
    repeat = capture(session, store, DEC, clock, "dec.xlsx")

    assert december.outcome is CaptureOutcome.HISTORY
    assert december.uploaded.period_end == date(2025, 12, 31)
    assert december.in_use == june.in_use
    assert repeat.outcome is CaptureOutcome.UNCHANGED
    assert repeat.uploaded == december.uploaded
    assert selected(session, at=clock.now) == june.in_use
    assert [c.period_end for c in captures(session, limit=10)] == [
        date(2025, 12, 31),
        date(2026, 6, 30),
    ]


def test_a_later_period_takes_over_from_an_earlier_one(session: Session, store: RawStore) -> None:
    clock = FakeClock(NOW, step=timedelta(hours=1))
    december = capture(session, store, DEC, clock, "dec.xlsx")
    june = capture(session, store, JUN, clock, "jun.xlsx")

    assert (december.outcome, june.outcome) == (CaptureOutcome.IN_USE, CaptureOutcome.IN_USE)
    assert average_at(session, december.in_use.captured_at) is Unlisted.NOT_IN_LIST
    assert average_at(session, june.in_use.captured_at) == Decimal("1286453.2326860451")
    assert [c.id for c in captures(session, limit=1)] == [june.in_use.id]


@pytest.mark.parametrize(
    ("at", "accepted"),
    [
        (datetime(2026, 6, 29, 18, 29, 59, tzinfo=UTC), False),
        (datetime(2026, 6, 29, 18, 30, tzinfo=UTC), True),
    ],
    ids=["23:59-ist-the-day-before", "midnight-ist-on-the-day"],
)
def test_a_period_that_has_not_ended_in_ist_is_refused(
    session: Session, store: RawStore, tmp_path: Path, at: datetime, accepted: bool
) -> None:
    if accepted:
        assert capture(session, store, JUN, FakeClock(at)).outcome is CaptureOutcome.IN_USE
        return
    with pytest.raises(CapFileError, match=r"ending 30 Jun 2026, after today \(29 Jun 2026"):
        capture(session, store, JUN, FakeClock(at))
    session.rollback()
    assert counts(session) == dict.fromkeys(CAP_TABLES, 0)
    assert list(tmp_path.iterdir()) == []


def test_a_refused_file_writes_nothing(session: Session, store: RawStore, tmp_path: Path) -> None:
    with pytest.raises(CapFileError, match="the workbook is not a ZIP file"):
        capture(session, store, b"Sr. No.,Company name\n", FakeClock(NOW))

    assert counts(session) == dict.fromkeys(CAP_TABLES, 0)
    assert list(tmp_path.iterdir()) == []


class AlteringStore(RawStore):
    """Stores other bytes than it was given, as a store that redacted would."""

    def put(
        self,
        session: Session,
        *,
        source: Source,
        name: str,
        content: bytes,
        content_type: str,
        fetched_at: datetime,
    ) -> StoredArtifact:
        return super().put(
            session,
            source=source,
            name=name,
            content=content + b"\0",
            content_type=content_type,
            fetched_at=fetched_at,
        )


def test_a_capture_never_points_at_other_bytes_than_its_list(
    session: Session, tmp_path: Path
) -> None:
    with pytest.raises(RuntimeError, match="not the list's file"):
        capture(session, AlteringStore(tmp_path), JUN, FakeClock(NOW))

    session.rollback()
    assert counts(session) == dict.fromkeys(CAP_TABLES, 0)


def snapshot(session: Session) -> dict[str, list[tuple[object, ...]]]:
    tables = [Base.metadata.tables[name] for name in OTHER_TABLES]
    return {
        table.name: [
            tuple(row)
            for row in session.execute(select(table).order_by(*table.primary_key.columns))
        ]
        for table in tables
    }


def test_nothing_outside_the_cap_tables_changes(session: Session, store: RawStore) -> None:
    load_nifty(session, store)
    bse = session.scalars(select(Instrument).where(Instrument.isin == "INE118H01025")).one()
    placement = session.get_one(InstrumentSector, bse.id)
    placement.sector_code, placement.basis = "capital_markets", SectorBasis.MANUAL
    session.commit()
    before = snapshot(session)
    clock = FakeClock(NOW, step=timedelta(hours=1))

    for content, name in ((JUN, "a.xlsx"), (DEC, "b.xlsx"), (JUN_CORRECTED, "c.xlsx")):
        capture(session, store, content, clock, name)
    capture(session, store, JUN, clock, "a renamed.xlsx")

    after = snapshot(session)
    assert after == before
    assert len(after["instrument"]) == 500
    assert session.get_one(InstrumentSector, bse.id).basis is SectorBasis.MANUAL


def waiting_for_advisory_lock(engine: Engine) -> bool:
    with engine.connect() as connection:
        waiting = connection.scalar(
            text(
                "SELECT count(*) FROM pg_locks JOIN pg_database ON pg_database.oid = database "
                "WHERE datname = current_database() AND locktype = 'advisory' AND NOT granted"
            )
        )
    return bool(waiting)


def wait_until_blocked(engine: Engine) -> None:
    deadline = time.monotonic() + host_limit(30)
    while not waiting_for_advisory_lock(engine):
        assert time.monotonic() < deadline, "the second import never waited for the first"
        time.sleep(0.01)


def test_the_later_import_reads_the_clock_only_after_the_first_commits(
    clean_ops: Engine, store: RawStore
) -> None:
    clock = FakeClock(NOW)

    def correction() -> CapImport:
        with Session(clean_ops) as other:
            return capture(other, store, JUN_CORRECTED, clock, "b.xlsx")

    # The session closes first on failure, so the waiting import is not left blocked on it.
    with ThreadPoolExecutor(1) as pool, Session(clean_ops) as first:
        original = import_cap_file(first, store, file_name="a.xlsx", content=JUN, clock=clock)
        second = pool.submit(correction)
        wait_until_blocked(clean_ops)
        assert clock.now == NOW + timedelta(seconds=1), "the waiting import read the clock"
        first.commit()
        corrected = second.result(timeout=host_limit(60))

    assert corrected.outcome is CaptureOutcome.IN_USE
    assert corrected.uploaded.captured_at > original.uploaded.captured_at
    with Session(clean_ops) as session:
        assert selected(session, at=clock.now) == corrected.uploaded


def test_identical_uploads_at_once_capture_the_file_once(
    clean_ops: Engine, store: RawStore
) -> None:
    clock = FakeClock(NOW)

    def same_file_again() -> CapImport:
        with Session(clean_ops) as other:
            return capture(other, store, JUN, clock, "copy.xlsx")

    with ThreadPoolExecutor(1) as pool, Session(clean_ops) as first:
        original = import_cap_file(first, store, file_name="a.xlsx", content=JUN, clock=clock)
        second = pool.submit(same_file_again)
        wait_until_blocked(clean_ops)
        first.commit()
        repeat = second.result(timeout=host_limit(60))

    assert repeat.outcome is CaptureOutcome.UNCHANGED
    assert repeat.uploaded == original.uploaded
    with Session(clean_ops) as session:
        assert session.scalar(select(func.count()).select_from(CapListCapture)) == 1
        assert session.scalars(select(RawArtifact.name)).all() == ["a.xlsx"]


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("AverageMarketCapitalization30Jun2026.xlsx", "AverageMarketCapitalization30Jun2026.xlsx"),
        ("C:\\Users\\me\\Downloads\\amfi.xlsx", "amfi.xlsx"),
        ("../../etc/amfi.xlsx", "amfi.xlsx"),
        ("amfi\n\x1b[31m.xlsx ", "amfi[31m.xlsx"),
        ("folder/", "amfi-market-cap.xlsx"),
        ("x" * 300, "x" * 255),
    ],
)
def test_the_stored_name_is_the_uploads_own_file_name(given: str, kept: str) -> None:
    assert stored_name(given) == kept
