"""Kushagra's CAMS and KFintech Detailed CAS: check what an import would do, then import it into
the ledger. The statement and its password stay in memory and are never kept.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from alphapulse.cas.importer import (
    CasImportRefusedError,
    CasImportResult,
    CasPlanChangedError,
    Verdict,
    import_statement,
)
from alphapulse.cas.statement import (
    DEFAULT_LIMITS,
    MAX_PASSWORD_CHARS,
    CasReadError,
    CasRefusal,
    read_cas,
)
from alphapulse.http_body import FormPart, memory_form, problems
from alphapulse.models import CasImport
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/cas", tags=["cas"])
# The statement at its largest, and room for the password, the digest and the form's framing.
MAX_FORM_BYTES = DEFAULT_LIMITS.max_bytes + 1024 * 1024
_form = memory_form(MAX_FORM_BYTES)


class CasSchemeOut(BaseModel):
    amc: str
    folio: str
    name: str = Field(description="The scheme's name as the statement prints it.")
    isin: str | None
    amfi_code: int | None = Field(description="The stored AMFI scheme it was matched to.")
    verdict: Verdict = Field(
        description="imported: its rows are in the ledger now (or would be, when only "
        "checking). already_imported: every row was stored before. blocked: nothing of it "
        "was written."
    )
    rows: int = Field(description="Rows that move units, after fees and reversals are folded.")
    added: int = Field(description="Transactions written, or that an import would write.")
    on_file: int = Field(description="Rows an earlier statement had stored already.")
    closing_units: str = Field(description="The statement's closing units.")
    held_units: str | None = Field(
        description="What the lots hold on the statement's last day. Null when blocked."
    )
    reasons: list[str] = Field(description="Every reason it was blocked.")
    notes: list[str] = Field(description="What was left out without harm, such as a cash IDCW.")


class CasImportOut(BaseModel):
    checked_only: bool = Field(description="True when nothing was written.")
    import_id: int | None
    parser: str
    file_type: str = Field(description="CAMS or KFINTECH.")
    period_from: date | None
    period_to: date
    digest: str = Field(
        description="A digest of the statement and of what the import writes and blocks against "
        "the book as it is. Send it back with the import to be sure it does what was checked."
    )
    folios: int
    imported: int
    already_imported: int
    blocked: int
    transactions_added: int
    transactions_on_file: int
    warnings: list[str] = Field(description="casparser's warnings that name no scheme.")
    schemes: list[CasSchemeOut]


class CasBlockedOut(BaseModel):
    amc: str
    name: str
    reasons: list[str]


class CasImportRecordOut(BaseModel):
    id: int
    imported_at: IstDatetime
    file_type: str
    period_from: date | None
    period_to: date
    parser: str
    schemes: int
    imported: int
    already_imported: int
    blocked: int
    transactions_added: int
    transactions_on_file: int
    blocked_schemes: list[CasBlockedOut]


def _plain(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def _out(result: CasImportResult) -> CasImportOut:
    return CasImportOut(
        checked_only=result.checked_only,
        import_id=result.import_id,
        parser=result.parser,
        file_type=result.file_type,
        period_from=result.period_from,
        period_to=result.period_to,
        digest=result.plan_digest,
        folios=result.folios,
        imported=result.count(Verdict.IMPORTED),
        already_imported=result.count(Verdict.ALREADY_IMPORTED),
        blocked=result.count(Verdict.BLOCKED),
        transactions_added=result.added,
        transactions_on_file=result.on_file,
        warnings=list(result.warnings),
        schemes=[
            CasSchemeOut(
                amc=o.amc,
                folio=o.folio,
                name=o.name,
                isin=o.isin,
                amfi_code=o.amfi_code,
                verdict=o.verdict,
                rows=o.rows,
                added=o.added,
                on_file=o.on_file,
                closing_units=f"{o.closing.normalize():f}",
                held_units=_plain(o.held),
                reasons=list(o.reasons),
                notes=list(o.notes),
            )
            for o in result.outcomes
        ],
    )


def _text_field(fields: dict[str, FormPart], name: str) -> str | None:
    part = fields.get(name)
    if part is None:
        return None
    if part.filename is not None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"send {name} as a text field")
    try:
        return part.content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} is not UTF-8 text"
        ) from None


@router.post(
    "/imports",
    status_code=status.HTTP_201_CREATED,
    responses=problems(409, 413, 415, 422, 503)
    | {
        200: {
            "model": CasImportOut,
            "description": "The statement was only checked. Nothing was written.",
        }
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file", "password"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                            "password": {
                                "type": "string",
                                "format": "password",
                                "maxLength": MAX_PASSWORD_CHARS,
                            },
                            "digest": {"type": "string"},
                        },
                    }
                }
            },
        }
    },
)
def import_cas(
    fields: Annotated[dict[str, FormPart], Depends(_form)],
    db: Db,
    now: Now,
    request: Request,
    response: Response,
    check: Annotated[
        bool, Query(description="Only say what an import would do, and write nothing.")
    ] = False,
) -> CasImportOut:
    """Read a CAMS and KFintech Detailed CAS as it arrived by email, with the password chosen
    when it was requested, in a child process. A scheme's rows are stored, with
    `source = cas` and audited as `transaction_import`, only when they account for its whole
    holding: its lots, rebuilt FIFO, end at exactly the statement's closing units. Any other
    scheme is left untouched and listed with every reason. A row already stored is never stored
    again. With `digest`, the import is refused unless it would write and block exactly what
    the check said, so a changed statement or a book changed since the check is caught. The PDF
    and the password are never stored or logged.
    """
    part = fields.get("file")
    if part is None or part.filename is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "send the statement as file")
    password = _text_field(fields, "password") or ""
    expected = _text_field(fields, "digest") or None
    child: Sequence[str] = request.app.state.cas_child
    try:
        statement = read_cas(part.content, password, child=child)
    except CasReadError as error:
        match error.reason:
            case CasRefusal.BUSY:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE, str(error), headers={"Retry-After": "5"}
                ) from None
            case CasRefusal.TOO_LARGE:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, str(error)) from None
            case _:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    finally:
        del password
    try:
        result = import_statement(
            db, statement, now=now, check_only=check, expected=None if check else expected
        )
    except CasImportRefusedError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    except CasPlanChangedError as error:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    if check:
        db.rollback()
        response.status_code = status.HTTP_200_OK
    else:
        db.commit()
    return _out(result)


@router.get("/imports")
def list_cas_imports(
    db: Db, limit: Annotated[int, Query(ge=1, le=50)] = 10
) -> list[CasImportRecordOut]:
    """The latest imports, newest first, each with the schemes it blocked."""
    rows = db.scalars(select(CasImport).order_by(CasImport.id.desc()).limit(limit))
    return [
        CasImportRecordOut(
            id=row.id,
            imported_at=row.imported_at,
            file_type=row.file_type,
            period_from=row.period_from,
            period_to=row.period_to,
            parser=row.parser,
            schemes=row.schemes,
            imported=row.imported,
            already_imported=row.already_imported,
            blocked=row.blocked,
            transactions_added=row.transactions_added,
            transactions_on_file=row.transactions_on_file,
            blocked_schemes=[CasBlockedOut(**item) for item in row.details.get("blocked", [])],
        )
        for row in rows
    ]
