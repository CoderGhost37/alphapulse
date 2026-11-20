"""What the Sources screen reads and changes: PDFs Kushagra uploads, the text of each physical
page as it was read when the file was added, the details he supplied, the file itself, and
whether a quote appears on a stored page.
"""

import re
from datetime import date
from functools import partial
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy.orm import Session

from alphapulse.clock import Clock
from alphapulse.documents import library, quote_check
from alphapulse.documents.pdf_text import DEFAULT_LIMITS, PdfReadError, Refusal, read_pdf
from alphapulse.http_body import problems, raw_body
from alphapulse.raw_store import RawStore
from alphapulse.system_api import Db, IstDatetime, Now

MAX_FILE_BYTES = DEFAULT_LIMITS.max_bytes
_NO_CONTROLS = r"^[^\x00-\x1f\x7f]*$"


class DocumentDetails(BaseModel):
    publisher: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=200, pattern=_NO_CONTROLS
        ),
    ]
    title: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=300, pattern=_NO_CONTROLS
        ),
    ]
    published_on: date | None = Field(
        None,
        description="The day the document gives for its publication. Leave it out when the "
        "document gives no single day; nothing then claims one.",
    )

    def as_details(self) -> library.Details:
        return library.Details(self.publisher, self.title, self.published_on)


class UploadQuery(DocumentDetails):
    file_name: Annotated[str, StringConstraints(min_length=1, max_length=255)]


class StoredFileOut(BaseModel):
    name: str = Field(description="The file's name when it was first added.")
    size_bytes: int
    sha256: str = Field(description="Of the exact bytes, which identify the document.")


class ParseOut(BaseModel):
    id: int = Field(description="Read pages by this id, so a citation names the exact parse.")
    parser: str = Field(description="The extraction policy, pypdfium2 and PDFium versions.")
    parsed_at: IstDatetime
    page_count: int
    pages_without_text: int = Field(
        description="Pages with no characters but spaces, line breaks and control marks. "
        "Such a page may be blank, an image or text PDFium cannot read; nothing here says which."
    )


class DocumentOut(BaseModel):
    id: int
    publisher: str
    title: str
    published_on: date | None = Field(description="As supplied. Null makes no claim.")
    uploaded_at: IstDatetime
    may_send: bool = Field(
        description="Kushagra marked it as public, so its page text may be sent to OpenAI for "
        "extraction. False until he does."
    )
    file: StoredFileOut
    parse: ParseOut = Field(description="The parse made when the document was added.")

    @classmethod
    def of(cls, document: library.Document) -> "DocumentOut":
        details, file, parse = document.details, document.file, document.parse
        return cls(
            id=document.id,
            publisher=details.publisher,
            title=details.title,
            published_on=details.published_on,
            uploaded_at=document.uploaded_at,
            may_send=document.may_send,
            file=StoredFileOut(name=file.name, size_bytes=file.size_bytes, sha256=file.sha256),
            parse=ParseOut(
                id=parse.id,
                parser=parse.parser,
                parsed_at=parse.parsed_at,
                page_count=parse.page_count,
                pages_without_text=parse.pages_without_text,
            ),
        )


class AddedOut(BaseModel):
    outcome: library.AddOutcome = Field(
        description="added: a new document. already_in_library: these exact bytes were "
        "already there, under any name. Nothing was written and the details sent were ignored."
    )
    document: DocumentOut


class DocumentPageOut(BaseModel):
    parse_id: int
    document_id: int
    number: int = Field(description="The physical page, from 1 in the file's page order.")
    text: str = Field(
        description="Exactly as stored: CRLF line breaks, U+0002 where PDFium "
        "joined a hyphenated line end, U+FFFD for text it could not decode."
    )


class QuoteCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(
        description=f"The text to look for. At most {quote_check.MAX_QUOTE_CHARS:,} characters "
        "are checked; a longer quote is answered as too_long."
    )


class QuoteExcerptOut(BaseModel):
    start: int = Field(description="Code-point offset of the match in the stored page text.")
    end: int = Field(description="Code-point offset just after the match.")
    before: str = Field(
        description=f"Up to {quote_check.CONTEXT_CHARS} code points of stored text before it."
    )
    match: str = Field(
        description="The stored text matched, never shortened: CRLF line breaks and U+0002 "
        "marks as stored."
    )
    after: str = Field(
        description=f"Up to {quote_check.CONTEXT_CHARS} code points of stored text after it."
    )


class QuoteFoundOut(BaseModel):
    status: Literal["found"]
    message: str
    excerpt: QuoteExcerptOut = Field(description="The first whole occurrence in page order.")


class QuoteNotVerifiedOut(BaseModel):
    status: Literal["not_verified"]
    reason: quote_check.Reason
    message: str
    excerpt: QuoteExcerptOut | None = Field(
        description="Only for partial: the first occurrence inside a longer word or number."
    )


class QuoteCheckOut(BaseModel):
    parse_id: int
    document_id: int
    number: int = Field(description="The physical page, from 1 in the file's page order.")
    policy: str = Field(description="The matching grammar used, such as quote-check/1.")
    result: Annotated[QuoteFoundOut | QuoteNotVerifiedOut, Field(discriminator="status")]


class SendingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    may_send: bool


class DocumentList(BaseModel):
    documents: list[DocumentOut]
    next_before: int | None = Field(description="Pass as `before` to get the next older page.")


router = APIRouter(tags=["documents"])
_pdf_body = raw_body(library.PDF_MEDIA_TYPE, MAX_FILE_BYTES)
# Room for the longest quote checked even when every code point is sent as a JSON surrogate-pair
# escape (12 bytes), so a quote over the limit is answered as too_long rather than refused.
_quote_body = raw_body(
    "application/json", 12 * quote_check.MAX_QUOTE_CHARS + 1024, what="the request body"
)
_BAD_QUOTE = 'Send JSON of the form {"quote": "..."}, with the quote as text.'


def _scratch(request: Request) -> Path:
    path: Path = request.app.state.pdf_scratch
    return path


def _found(db: Session, document_id: int) -> library.Document:
    found = library.document(db, document_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")
    return found


@router.post(
    "/api/documents",
    status_code=status.HTTP_201_CREATED,
    responses=problems(413, 415, 422, 503)
    | {
        200: {
            "model": AddedOut,
            "description": "These exact bytes were already in the library. Nothing changed.",
        }
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {library.PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def add_document(
    content: Annotated[bytes, Depends(_pdf_body)],
    query: Annotated[UploadQuery, Query()],
    db: Db,
    request: Request,
    response: Response,
) -> AddedOut:
    """Add a PDF as uploaded, with the details Kushagra supplies. Its pages are read here, in
    a child process. Nothing leaves this machine.
    """
    store: RawStore = request.app.state.raw_store
    clock: Clock = request.app.state.clock
    try:
        added = library.add_document(
            db,
            store,
            file_name=query.file_name,
            content=content,
            details=query.as_details(),
            clock=clock,
            read=partial(read_pdf, scratch=_scratch(request)),
        )
    except PdfReadError as error:
        match error.reason:
            case Refusal.BUSY:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE, str(error), headers={"Retry-After": "5"}
                ) from None
            case Refusal.TOO_LARGE:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, str(error)) from None
            case _:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    if added.outcome is library.AddOutcome.ALREADY_IN_LIBRARY:
        response.status_code = status.HTTP_200_OK
    return AddedOut(outcome=added.outcome, document=DocumentOut.of(_found(db, added.document_id)))


@router.get("/api/documents", responses=problems(404))
def list_documents(
    db: Db,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[
        int | None, Query(description="A document id: only documents listed after it.")
    ] = None,
    search: Annotated[
        str | None,
        Query(max_length=200, description="Only titles or publishers containing it, any case."),
    ] = None,
) -> DocumentList:
    """The library, newest upload first."""
    try:
        found = library.documents(
            db, limit=limit + 1, before=before, search=(search or "").strip() or None
        )
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    shown = found[:limit]
    return DocumentList(
        documents=[DocumentOut.of(document) for document in shown],
        next_before=shown[-1].id if len(found) > limit else None,
    )


@router.get("/api/documents/{document_id}", responses=problems(404))
def get_document(document_id: int, db: Db) -> DocumentOut:
    return DocumentOut.of(_found(db, document_id))


@router.put("/api/documents/{document_id}/details", responses=problems(404))
def correct_details(document_id: int, details: DocumentDetails, db: Db, now: Now) -> DocumentOut:
    """Replace the publisher, title and publication date. The file, its hash, its parse and
    its page text stay as they are. A change is kept in the audit log; the same details again
    change nothing.
    """
    correction = library.correct_details(db, document_id, details.as_details(), now=now)
    if correction is library.Correction.NOT_FOUND:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")
    db.commit()
    return DocumentOut.of(_found(db, document_id))


@router.put("/api/documents/{document_id}/sending", responses=problems(404))
def set_sending(document_id: int, body: SendingIn, db: Db, now: Now) -> DocumentOut:
    """Mark a public document as safe to send to OpenAI, or take the mark away. Only marked
    documents can be queued for extraction, and a queued run whose mark is taken away is not
    sent. A change is kept in the audit log.
    """
    if (
        library.set_may_send(db, document_id, body.may_send, now=now)
        is library.Correction.NOT_FOUND
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")
    db.commit()
    return DocumentOut.of(_found(db, document_id))


@router.get("/api/document-parses/{parse_id}/pages/{number}", responses=problems(404))
def get_page(parse_id: int, number: int, db: Db) -> DocumentPageOut:
    """One physical page's text exactly as this parse read it."""
    found = library.page(db, parse_id, number)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"parse {parse_id} has no page {number}")
    return DocumentPageOut(
        parse_id=found.parse_id, document_id=found.document_id, number=found.number, text=found.text
    )


@router.post(
    "/api/document-parses/{parse_id}/pages/{number}/quote-check",
    responses=problems(404, 413, 415, 422),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": QuoteCheckIn.model_json_schema()}},
        }
    },
)
def check_quote(
    parse_id: int, number: int, body: Annotated[bytes, Depends(_quote_body)], db: Db
) -> QuoteCheckOut:
    """Whether a quote appears on one physical page as this parse read it, under quote-check/1.
    Found shows presence on the stored page, never meaning. Nothing is stored or logged, and no
    refusal repeats what was sent.
    """
    try:
        quote = QuoteCheckIn.model_validate_json(body).quote
    except ValidationError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _BAD_QUOTE) from None
    found = library.page(db, parse_id, number)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"parse {parse_id} has no page {number}")
    result = quote_check.check(found.text, quote)
    return QuoteCheckOut(
        parse_id=found.parse_id,
        document_id=found.document_id,
        number=found.number,
        policy=quote_check.POLICY,
        result=_quote_result(result, found.text),
    )


def _quote_result(result: quote_check.Result, page: str) -> QuoteFoundOut | QuoteNotVerifiedOut:
    message = quote_check.message(result)
    match result:
        case quote_check.Found(span=span):
            return QuoteFoundOut(status="found", message=message, excerpt=_excerpt(page, span))
        case quote_check.NotVerified(reason=reason, partial=partial):
            return QuoteNotVerifiedOut(
                status="not_verified",
                reason=reason,
                message=message,
                excerpt=None if partial is None else _excerpt(page, partial),
            )


def _excerpt(page: str, span: quote_check.Span) -> QuoteExcerptOut:
    shown = quote_check.excerpt(page, span)
    return QuoteExcerptOut(
        start=span.start, end=span.end, before=shown.before, match=shown.match, after=shown.after
    )


def _download_name(name: str, document_id: int) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", name).lstrip(".").removesuffix(".pdf")
    return f"{stem or f'document-{document_id}'}.pdf"


@router.get(
    "/api/documents/{document_id}/file",
    response_class=Response,
    responses=problems(404)
    | {
        200: {
            "content": {library.PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
            "description": "The file exactly as uploaded, as an attachment.",
        }
    },
)
def download_file(document_id: int, db: Db, request: Request) -> Response:
    """The document's file as uploaded, unchanged."""
    found = library.stored_file(db, document_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")
    store: RawStore = request.app.state.raw_store
    try:
        content = store.read(found.sha256)
    except FileNotFoundError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"document {document_id} is recorded but its file is missing from the raw data "
            "directory",
        ) from None
    name = _download_name(found.name, document_id)
    return Response(
        content,
        media_type=library.PDF_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Content-Type-Options": "nosniff",
            "X-Raw-SHA256": found.sha256,
        },
    )
