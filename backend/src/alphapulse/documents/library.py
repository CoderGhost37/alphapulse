"""The Sources library: uploaded PDFs, the parse made when each was added, and its page text.

The only writer of `source_document`, `document_parse` and `document_page`. A document is its
exact bytes: the same bytes under any name are the same document, and different bytes with the
same name or title are different documents. Bytes, hash, parse and page text have no update
path. Only the publisher, title and publication date Kushagra supplied can be corrected, and
each correction is in `audit_log`.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import Clock
from alphapulse.documents.pdf_text import PdfText
from alphapulse.models import AuditLog, DocumentPage, DocumentParse, RawArtifact, SourceDocument
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore

PDF_MEDIA_TYPE = "application/pdf"
DEFAULT_FILE_NAME = "document.pdf"
# A page holding only spaces, line breaks and control characters, such as PDFium's U+0002.
_NO_VISIBLE_TEXT = r"^[[:space:][:cntrl:]]*$"


@dataclass(frozen=True)
class Details:
    """What Kushagra supplied about a document. None for `published_on` makes no claim."""

    publisher: str
    title: str
    published_on: date | None

    def as_json(self) -> dict[str, Any]:
        return {
            "publisher": self.publisher,
            "title": self.title,
            "published_on": self.published_on.isoformat() if self.published_on else None,
        }


class AddOutcome(StrEnum):
    ADDED = "added"
    # The same bytes were already in the library. Nothing was written.
    ALREADY_IN_LIBRARY = "already_in_library"


@dataclass(frozen=True)
class Added:
    outcome: AddOutcome
    document_id: int


class Correction(StrEnum):
    NOT_FOUND = "not_found"
    UNCHANGED = "unchanged"
    CORRECTED = "corrected"


@dataclass(frozen=True)
class StoredFile:
    artifact_id: int
    name: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class ParseSummary:
    id: int
    parser: str
    parsed_at: datetime
    page_count: int
    pages_without_text: int


@dataclass(frozen=True)
class Document:
    id: int
    details: Details
    uploaded_at: datetime
    # Kushagra marked it as public and safe to send to OpenAI.
    may_send: bool
    file: StoredFile
    # The parse made when the document was added. Later parses never replace it here.
    parse: ParseSummary


@dataclass(frozen=True)
class PageText:
    parse_id: int
    document_id: int
    number: int
    text: str


def stored_name(file_name: str) -> str:
    """The upload's own file name without any folder or control characters."""
    name = re.split(r"[\\/]", file_name)[-1]
    name = "".join(character for character in name if character.isprintable()).strip()
    return name[:255] or DEFAULT_FILE_NAME


def _lock_key(sha256: str) -> int:
    digest = hashlib.blake2b(f"alphapulse.source_document:{sha256}".encode(), digest_size=8)
    return int.from_bytes(digest.digest(), "big", signed=True)


def add_document(
    session: Session,
    store: RawStore,
    *,
    file_name: str,
    content: bytes,
    details: Details,
    clock: Clock,
    read: Callable[[bytes], PdfText],
) -> Added:
    """Add a PDF in a transaction this call opens and the caller commits, all of it or none.

    The parse runs first, so no transaction or lock is held while it does, and a refusal
    (PdfReadError) writes nothing. Imports of the same bytes then wait for each other; imports
    of different files never do. Known bytes are parsed again before they are recognized, which
    the parse limits bound, and their new details are ignored.
    """
    if session.in_transaction():
        raise RuntimeError("add_document opens its own transaction; commit or close first")
    text = read(content)
    sha256 = hashlib.sha256(content).hexdigest()
    session.execute(select(func.pg_advisory_xact_lock(_lock_key(sha256))))
    found = session.scalar(select(SourceDocument.id).where(SourceDocument.sha256 == sha256))
    if found is not None:
        return Added(AddOutcome.ALREADY_IN_LIBRARY, found)

    now = clock()
    artifact = store.put(
        session,
        source=Source.MANUAL,
        name=stored_name(file_name),
        content=content,
        content_type=PDF_MEDIA_TYPE,
        fetched_at=now,
    )
    if artifact.sha256 != sha256:
        raise RuntimeError(f"raw artifact {artifact.id} holds {artifact.sha256}, not {sha256}")
    document = SourceDocument(
        sha256=sha256,
        raw_artifact_id=artifact.id,
        publisher=details.publisher,
        title=details.title,
        published_on=details.published_on,
        uploaded_at=now,
    )
    session.add(document)
    session.flush()
    parse = DocumentParse(document_id=document.id, parser=text.parser, parsed_at=now)
    session.add(parse)
    session.flush()
    session.execute(
        insert(DocumentPage),
        [
            {"parse_id": parse.id, "page_number": number, "text": page}
            for number, page in enumerate(text.pages, start=1)
        ],
    )
    return Added(AddOutcome.ADDED, document.id)


def correct_details(
    session: Session, document_id: int, details: Details, *, now: datetime
) -> Correction:
    """Replace a document's supplied details in the caller's transaction.

    The row stays locked until the caller's transaction ends, so of two corrections the later
    one waits, and its audit row's `before` is what the earlier one wrote. The last one wins.
    """
    document = session.scalars(
        select(SourceDocument).where(SourceDocument.id == document_id).with_for_update()
    ).one_or_none()
    if document is None:
        return Correction.NOT_FOUND
    before = _details(document)
    if before == details:
        return Correction.UNCHANGED
    document.publisher = details.publisher
    document.title = details.title
    document.published_on = details.published_on
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="correct_document_details",
            entity_type="source_document",
            entity_id=str(document_id),
            before=before.as_json(),
            after=details.as_json(),
        )
    )
    return Correction.CORRECTED


def set_may_send(
    session: Session, document_id: int, may_send: bool, *, now: datetime
) -> Correction:
    """Mark a document as safe to send to OpenAI, or take the mark away, in the caller's
    transaction. Each change is audited; the same value again changes nothing.
    """
    document = session.scalars(
        select(SourceDocument).where(SourceDocument.id == document_id).with_for_update()
    ).one_or_none()
    if document is None:
        return Correction.NOT_FOUND
    if document.may_send == may_send:
        return Correction.UNCHANGED
    document.may_send = may_send
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="set_document_may_send",
            entity_type="source_document",
            entity_id=str(document_id),
            before={"may_send": not may_send},
            after={"may_send": may_send},
        )
    )
    return Correction.CORRECTED


def _details(document: SourceDocument) -> Details:
    return Details(document.publisher, document.title, document.published_on)


def _documents() -> Select[SourceDocument, RawArtifact, DocumentParse, int, int]:
    initial = (
        select(func.min(DocumentParse.id))
        .where(DocumentParse.document_id == SourceDocument.id)
        .correlate(SourceDocument)
        .scalar_subquery()
    )
    pages = (
        select(func.count())
        .where(DocumentPage.parse_id == DocumentParse.id)
        .correlate(DocumentParse)
    )
    return (
        select(
            SourceDocument,
            RawArtifact,
            DocumentParse,
            pages.scalar_subquery(),
            pages.where(DocumentPage.text.regexp_match(_NO_VISIBLE_TEXT)).scalar_subquery(),
        )
        .join(RawArtifact, RawArtifact.id == SourceDocument.raw_artifact_id)
        .join(DocumentParse, DocumentParse.id == initial)
    )


def _document(
    document: SourceDocument,
    artifact: RawArtifact,
    parse: DocumentParse,
    page_count: int,
    pages_without_text: int,
) -> Document:
    return Document(
        id=document.id,
        details=_details(document),
        uploaded_at=document.uploaded_at,
        may_send=document.may_send,
        file=StoredFile(artifact.id, artifact.name, artifact.size_bytes, document.sha256),
        parse=ParseSummary(parse.id, parse.parser, parse.parsed_at, page_count, pages_without_text),
    )


def document(session: Session, document_id: int) -> Document | None:
    row = session.execute(_documents().where(SourceDocument.id == document_id)).one_or_none()
    return _document(*row) if row else None


def documents(
    session: Session, *, limit: int, before: int | None = None, search: str | None = None
) -> list[Document]:
    """Newest upload first, then the higher id. `before` is a document id: only documents after
    it in that order. `search` keeps documents whose title or publisher contains it in any case.
    Raises LookupError for an unknown `before`.
    """
    statement = _documents()
    if search:
        needle = func.lower(search)
        statement = statement.where(
            (func.strpos(func.lower(SourceDocument.title), needle) > 0)
            | (func.strpos(func.lower(SourceDocument.publisher), needle) > 0)
        )
    if before is not None:
        anchor = session.scalar(
            select(SourceDocument.uploaded_at).where(SourceDocument.id == before)
        )
        if anchor is None:
            raise LookupError(f"no document {before}")
        statement = statement.where(
            tuple_(SourceDocument.uploaded_at, SourceDocument.id) < tuple_(anchor, before)
        )
    rows = session.execute(
        statement.order_by(SourceDocument.uploaded_at.desc(), SourceDocument.id.desc()).limit(limit)
    )
    return [_document(*row) for row in rows]


def page(session: Session, parse_id: int, number: int) -> PageText | None:
    row = session.execute(
        select(DocumentPage.text, DocumentParse.document_id)
        .join(DocumentParse, DocumentParse.id == DocumentPage.parse_id)
        .where(DocumentPage.parse_id == parse_id, DocumentPage.page_number == number)
    ).one_or_none()
    if row is None:
        return None
    text, document_id = row
    return PageText(parse_id, document_id, number, text)


def stored_file(session: Session, document_id: int) -> StoredFile | None:
    """The file a document was added from, unchanged. Only an added document has one."""
    row = session.execute(
        select(RawArtifact, SourceDocument.sha256)
        .join(SourceDocument, SourceDocument.raw_artifact_id == RawArtifact.id)
        .where(SourceDocument.id == document_id)
    ).one_or_none()
    if row is None:
        return None
    artifact, sha256 = row
    return StoredFile(artifact.id, artifact.name, artifact.size_bytes, sha256)
