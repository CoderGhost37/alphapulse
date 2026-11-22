"""Groww's stocks trade export: upload one to import its trades into the ledger, or to check
what an import would do.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from alphapulse.groww.trade_file import MAX_FILE_BYTES, TradeFileError
from alphapulse.groww.trade_import import (
    TradeImport,
    TradeImportRefusedError,
    Verdict,
    import_trades,
)
from alphapulse.http_body import problems, raw_body
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/ledger", tags=["ledger"])
_xlsx_body = raw_body(XLSX_MEDIA_TYPE, MAX_FILE_BYTES)


class NotExecutedOut(BaseModel):
    status: str = Field(description="The status as the file writes it, such as Cancelled.")
    rows: int


class TradeOutcomeOut(BaseModel):
    isin: str
    symbol: str
    name: str
    verdict: Verdict = Field(
        description="imported: its trades are in the ledger now (or would be, when only "
        "checking). already_imported: every trade on file was stored before. skipped: nothing "
        "of it was written."
    )
    trades: int = Field(description="Its executed trades across this file and those kept.")
    added: int = Field(description="Transactions written, or that an import would write.")
    quantity: str | None = Field(
        description="What its lots hold on the sync's date. Null for a skipped instrument."
    )
    reason: str | None = Field(
        description="Why it was skipped, or why an imported one no longer matches Groww."
    )


class TradeImportOut(BaseModel):
    checked_only: bool = Field(description="True when nothing was written.")
    raw_artifact_id: int | None = Field(description="The kept file. Null when only checking.")
    period_start: date
    period_end: date
    rows: int = Field(description="Rows under the header, whatever their status.")
    executed: int
    not_executed: list[NotExecutedOut] = Field(description="Rows left out, by status.")
    earlier_files: int = Field(description="Trade exports kept earlier and read with this one.")
    earlier_unreadable: int = Field(description="Kept exports whose file could not be read.")
    holdings_as_of: date = Field(description="The Groww sync the quantities were checked with.")
    synced_at: IstDatetime
    imported: int
    already_imported: int
    skipped: int
    transactions_added: int
    instruments: list[TradeOutcomeOut] = Field(description="Every instrument on file, by symbol.")


def _plain(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def _out(result: TradeImport) -> TradeImportOut:
    return TradeImportOut(
        checked_only=result.checked_only,
        raw_artifact_id=result.raw_artifact_id,
        period_start=result.period_start,
        period_end=result.period_end,
        rows=result.rows,
        executed=result.executed,
        not_executed=[
            NotExecutedOut(status=name, rows=count) for name, count in result.not_executed.items()
        ],
        earlier_files=result.earlier_files,
        earlier_unreadable=result.earlier_unreadable,
        holdings_as_of=result.holdings_as_of,
        synced_at=result.synced_at,
        imported=result.count(Verdict.IMPORTED),
        already_imported=result.count(Verdict.ALREADY_IMPORTED),
        skipped=result.count(Verdict.SKIPPED),
        transactions_added=result.added,
        instruments=[
            TradeOutcomeOut(
                isin=outcome.isin,
                symbol=outcome.symbol,
                name=outcome.name,
                verdict=outcome.verdict,
                trades=outcome.trades,
                added=outcome.added,
                quantity=_plain(outcome.held),
                reason=outcome.reason,
            )
            for outcome in result.outcomes
        ],
    )


@router.post(
    "/trade-files",
    status_code=status.HTTP_201_CREATED,
    responses=problems(409, 413, 415, 422)
    | {
        200: {
            "model": TradeImportOut,
            "description": "The file was only checked. Nothing was written.",
        }
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {XLSX_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def upload_trade_file(
    content: Annotated[bytes, Depends(_xlsx_body)],
    db: Db,
    now: Now,
    request: Request,
    response: Response,
    check: Annotated[
        bool, Query(description="Only say what an import would do, and write nothing.")
    ] = False,
) -> TradeImportOut:
    """Load Groww's stocks trade export as downloaded. An instrument's trades are stored, with
    `source = groww` and audited as `transaction_import`, only when every export kept so far
    accounts for its whole quantity in Groww's latest holdings sync: replayed from nothing they
    never sell more than was bought and end at Groww's quantity, 0 for a name Groww no longer
    lists. Any other instrument is left untouched and named with the reason. A trade already
    stored is never stored again.
    """
    if not content.startswith(b"PK\x03\x04"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "the file is not an XLSX workbook"
        )
    store: RawStore = request.app.state.raw_store
    try:
        result = import_trades(db, store, content=content, now=now, check_only=check)
    except TradeFileError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    except TradeImportRefusedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    if check:
        db.rollback()
        response.status_code = status.HTTP_200_OK
    else:
        db.commit()
    return _out(result)
