import hashlib
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from conftest import FakeClock
from pdf_files import Page, lines, pdf
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.db import Base
from alphapulse.documents import library
from alphapulse.documents.library import Added, AddOutcome, Correction, Details
from alphapulse.documents.pdf_text import PdfReadError, PdfText, Refusal, read_pdf
from alphapulse.models import AuditLog, DocumentPage, DocumentParse, RawArtifact, SourceDocument
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore

START = datetime(2026, 11, 18, 4, 30, tzinfo=UTC)
IMF = Details("International Monetary Fund", "World Economic Outlook, October 2026", None)
BUDGET = Details("Ministry of Finance", "Budget at a Glance 2026-2027", date(2026, 2, 1))
REPORT = pdf(
    [
        Page(lines("Page one says this.")),
        Page(),
        Page(lines("The mani-", "festation went on.", "Range 1-", "2 crore.")),
    ]
)
OTHER = pdf([Page(lines("A different file."))])
TABLES = ("source_document", "document_parse", "document_page", "raw_artifact", "audit_log")


@pytest.fixture
def engine(clean_ops: Engine) -> Engine:
    return clean_ops


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


@pytest.fixture
def read(tmp_path: Path) -> Callable[[bytes], PdfText]:
    return partial(read_pdf, scratch=tmp_path / "scratch")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(START)


def instant(content: bytes) -> PdfText:
    """A reader for tests about transactions, where the text does not matter."""
    return PdfText("pdf-text/1; instant", (f"{len(content)} bytes",))


def add(
    engine: Engine,
    store: RawStore,
    clock: FakeClock,
    read: Callable[[bytes], PdfText],
    content: bytes,
    *,
    name: str = "report.pdf",
    details: Details = IMF,
) -> Added:
    with Session(engine) as session:
        added = library.add_document(
            session, store, file_name=name, content=content, details=details, clock=clock, read=read
        )
        session.commit()
    return added


def snapshot(engine: Engine) -> dict[str, list[tuple[object, ...]]]:
    """Every row of the library's tables, the raw store's and the audit log."""
    with engine.connect() as connection:
        return {
            name: [tuple(row) for row in connection.execute(select(table).order_by(*table.c))]
            for name in TABLES
            for table in [Base.metadata.tables[name]]
        }


def test_adds_every_physical_page_exactly_with_the_parser_and_the_file(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    added = add(engine, store, clock, read, REPORT, name="weo/ch1.pdf", details=BUDGET)

    assert added.outcome is AddOutcome.ADDED
    with Session(engine) as session:
        document = library.document(session, added.document_id)
        assert document is not None
        pages = [library.page(session, document.parse.id, number) for number in (1, 2, 3, 4)]
        artifact = session.get_one(RawArtifact, document.file.artifact_id)
    sha256 = hashlib.sha256(REPORT).hexdigest()
    assert document.details == BUDGET
    assert document.uploaded_at == START
    assert document.file == library.StoredFile(artifact.id, "ch1.pdf", len(REPORT), sha256)
    assert document.parse.parser.startswith("pdf-text/1; pypdfium2 5.15.2; PDFium ")
    assert (document.parse.parsed_at, document.parse.page_count) == (START, 3)
    assert document.parse.pages_without_text == 1
    assert [found and found.text for found in pages] == [
        "Page one says this.",
        "",
        "The mani\x02festation went on.\r\nRange 1-\r\n2 crore.",
        None,
    ]
    assert {found.document_id for found in pages if found} == {added.document_id}
    assert (artifact.source, artifact.content_type, artifact.sha256) == (
        Source.MANUAL,
        "application/pdf",
        sha256,
    )
    assert artifact.fetched_at == START
    assert store.read(sha256) == REPORT


def test_the_same_bytes_renamed_are_the_document_already_there_and_write_nothing(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    first = add(engine, store, clock, read, REPORT, name="weo.pdf")
    before = snapshot(engine)

    repeat = add(engine, store, clock, read, REPORT, name="renamed copy.pdf", details=BUDGET)

    assert repeat == Added(AddOutcome.ALREADY_IN_LIBRARY, first.document_id)
    assert snapshot(engine) == before


def test_different_bytes_with_the_same_name_and_details_are_separate_documents(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    first = add(engine, store, clock, read, REPORT)
    second = add(engine, store, clock, read, OTHER)

    assert second.outcome is AddOutcome.ADDED
    assert second.document_id != first.document_id
    with Session(engine) as session:
        listed = library.documents(session, limit=10)
    assert [(item.id, item.details, item.file.name) for item in listed] == [
        (second.document_id, IMF, "report.pdf"),
        (first.document_id, IMF, "report.pdf"),
    ]
    assert listed[0].file.sha256 != listed[1].file.sha256


def test_a_refused_file_writes_nothing_and_leaves_no_transaction_open(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    with Session(engine) as session, pytest.raises(PdfReadError) as refused:
        try:
            library.add_document(
                session,
                store,
                file_name="locked.pdf",
                content=pdf([Page(lines("Locked."))], encrypted=True),
                details=IMF,
                clock=clock,
                read=read,
            )
        finally:
            assert not session.in_transaction()

    assert refused.value.reason is Refusal.ENCRYPTED
    assert snapshot(engine) == {table: [] for table in TABLES}
    assert not store.root.exists()


def test_a_session_with_a_transaction_open_is_refused_before_the_parse(
    engine: Engine, store: RawStore, clock: FakeClock
) -> None:
    parsed: list[bytes] = []

    def reader(content: bytes) -> PdfText:
        parsed.append(content)
        return instant(content)

    with Session(engine) as session:
        session.add(AuditLog(actor="user", action="mine", entity_type="test", after={"a": 1}))
        session.flush()
        with pytest.raises(RuntimeError, match="opens its own transaction"):
            library.add_document(
                session,
                store,
                file_name="r.pdf",
                content=REPORT,
                details=IMF,
                clock=clock,
                read=reader,
            )
        session.commit()

    assert parsed == []
    with Session(engine) as session:
        assert session.scalars(select(AuditLog.action)).all() == ["mine"]
        assert session.scalar(select(func.count()).select_from(SourceDocument)) == 0


@pytest.fixture
def opened(engine: Engine) -> Iterator[Callable[[], Session]]:
    sessions: list[Session] = []

    def open_session() -> Session:
        sessions.append(Session(engine))
        return sessions[-1]

    yield open_session
    for session in sessions:
        session.close()


def in_thread[T](work: Callable[[], T]) -> tuple[threading.Thread, list[T]]:
    results: list[T] = []
    thread = threading.Thread(target=lambda: results.append(work()))
    thread.start()
    return thread, results


def test_the_second_of_two_identical_imports_waits_and_finds_the_first(
    engine: Engine, store: RawStore, clock: FakeClock, opened: Callable[[], Session]
) -> None:
    first, second = opened(), opened()
    winner = library.add_document(
        first, store, file_name="a.pdf", content=REPORT, details=IMF, clock=clock, read=instant
    )
    thread, results = in_thread(
        lambda: library.add_document(
            second,
            store,
            file_name="b.pdf",
            content=REPORT,
            details=BUDGET,
            clock=clock,
            read=instant,
        )
    )
    time.sleep(0.5)
    assert thread.is_alive(), "the second import did not wait for the first"

    first.commit()
    thread.join(10)
    second.commit()

    assert results == [Added(AddOutcome.ALREADY_IN_LIBRARY, winner.document_id)]
    rows = snapshot(engine)
    assert (len(rows["source_document"]), len(rows["raw_artifact"])) == (1, 1)


def test_imports_of_different_files_do_not_wait_for_each_other(
    engine: Engine, store: RawStore, clock: FakeClock, opened: Callable[[], Session]
) -> None:
    first, second = opened(), opened()
    library.add_document(
        first, store, file_name="a.pdf", content=REPORT, details=IMF, clock=clock, read=instant
    )
    thread, results = in_thread(
        lambda: library.add_document(
            second, store, file_name="b.pdf", content=OTHER, details=IMF, clock=clock, read=instant
        )
    )
    thread.join(5)
    assert not thread.is_alive(), "an unrelated import waited"

    second.commit()
    first.commit()

    assert [result.outcome for result in results] == [AddOutcome.ADDED]
    assert len(snapshot(engine)["source_document"]) == 2


CORRECTED = Details(
    "IMF Research Department", "World Economic Outlook, Oct 2026", date(2026, 10, 13)
)


def audits(engine: Engine) -> list[tuple[str, str, str, str | None, object, object]]:
    with Session(engine) as session:
        rows = session.scalars(select(AuditLog).order_by(AuditLog.id))
        return [
            (row.actor, row.action, row.entity_type, row.entity_id, row.before, row.after)
            for row in rows
        ]


def test_a_correction_changes_only_the_details_and_audits_them(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    added = add(engine, store, clock, read, REPORT)
    before = snapshot(engine)
    now = START + timedelta(hours=1)

    with Session(engine) as session:
        assert library.correct_details(session, added.document_id, CORRECTED, now=now) is (
            Correction.CORRECTED
        )
        session.commit()

    after = snapshot(engine)
    for table in ("document_parse", "document_page", "raw_artifact"):
        assert after[table] == before[table]
    with Session(engine) as session:
        document = library.document(session, added.document_id)
    assert document is not None
    assert document.details == CORRECTED
    assert document.file.sha256 == hashlib.sha256(REPORT).hexdigest()
    assert audits(engine) == [
        (
            "user",
            "correct_document_details",
            "source_document",
            str(added.document_id),
            {"publisher": IMF.publisher, "title": IMF.title, "published_on": None},
            {
                "publisher": CORRECTED.publisher,
                "title": CORRECTED.title,
                "published_on": "2026-10-13",
            },
        )
    ]


def test_the_same_details_again_write_nothing(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    added = add(engine, store, clock, read, REPORT)
    before = snapshot(engine)

    with Session(engine) as session:
        assert library.correct_details(session, added.document_id, IMF, now=START) is (
            Correction.UNCHANGED
        )
        assert library.correct_details(session, added.document_id + 1, IMF, now=START) is (
            Correction.NOT_FOUND
        )
        session.commit()

    assert snapshot(engine) == before


def test_a_later_correction_waits_and_audits_what_it_replaced(
    engine: Engine,
    store: RawStore,
    clock: FakeClock,
    read: Callable[[bytes], PdfText],
    opened: Callable[[], Session],
) -> None:
    added = add(engine, store, clock, read, REPORT)
    last = Details("Someone else", "Another title", None)
    first, second = opened(), opened()
    library.correct_details(first, added.document_id, CORRECTED, now=START)
    thread, results = in_thread(
        lambda: library.correct_details(second, added.document_id, last, now=START)
    )
    time.sleep(0.5)
    assert thread.is_alive(), "the later correction did not wait"

    first.commit()
    thread.join(10)
    second.commit()

    assert results == [Correction.CORRECTED]
    assert [(before, after) for *_, before, after in audits(engine)] == [
        (IMF.as_json(), CORRECTED.as_json()),
        (CORRECTED.as_json(), last.as_json()),
    ]
    with Session(engine) as session:
        document = library.document(session, added.document_id)
    assert document is not None
    assert document.details == last


def test_lists_newest_upload_first_and_pages_on_from_a_document(
    engine: Engine, store: RawStore, read: Callable[[bytes], PdfText]
) -> None:
    files = [pdf([Page(lines(f"File {number}."))]) for number in range(3)]
    times = [START, START + timedelta(hours=2), START + timedelta(hours=1)]
    ids = [
        add(engine, store, FakeClock(at), read, content).document_id
        for content, at in zip(files, times, strict=True)
    ]

    with Session(engine) as session:
        first = library.documents(session, limit=2)
        rest = library.documents(session, limit=2, before=first[-1].id)
        with pytest.raises(LookupError):
            library.documents(session, limit=2, before=max(ids) + 1)

    assert [item.id for item in first] == [ids[1], ids[2]]
    assert [item.id for item in rest] == [ids[0]]


def test_a_page_belongs_to_its_parse_and_its_document(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    one = add(engine, store, clock, read, REPORT)
    two = add(engine, store, clock, read, OTHER)

    with Session(engine) as session:
        first, second = (library.document(session, added.document_id) for added in (one, two))
        assert first is not None and second is not None
        page = library.page(session, second.parse.id, 1)
        missing = library.page(session, second.parse.id, 2)
        unknown = library.page(session, first.parse.id + second.parse.id, 1)

    assert page == library.PageText(second.parse.id, two.document_id, 1, "A different file.")
    assert (missing, unknown) == (None, None)


def test_the_stored_file_is_the_added_bytes(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    added = add(engine, store, clock, read, REPORT, name="report.pdf")
    add(engine, store, clock, read, REPORT, name="renamed.pdf")

    with Session(engine) as session:
        found = library.stored_file(session, added.document_id)
        missing = library.stored_file(session, added.document_id + 1)

    assert found is not None and missing is None
    assert (found.name, found.size_bytes) == ("report.pdf", len(REPORT))
    assert store.read(found.sha256) == REPORT


def test_a_later_parse_never_replaces_the_one_made_when_the_document_was_added(
    engine: Engine, store: RawStore, clock: FakeClock, read: Callable[[bytes], PdfText]
) -> None:
    added = add(engine, store, clock, read, REPORT)
    with Session(engine) as session:
        first = library.document(session, added.document_id)
        assert first is not None
        later = DocumentParse(
            document_id=added.document_id, parser="pdf-text/2; later", parsed_at=START
        )
        session.add(later)
        session.flush()
        session.add(DocumentPage(parse_id=later.id, page_number=1, text="Read differently."))
        session.commit()
        later_id = later.id

    with Session(engine) as session:
        again = library.document(session, added.document_id)
        assert again is not None
        original = library.page(session, again.parse.id, 1)
        other = library.page(session, later_id, 1)

    assert again.parse == first.parse
    assert original is not None and original.text == "Page one says this."
    assert other == library.PageText(later_id, added.document_id, 1, "Read differently.")
