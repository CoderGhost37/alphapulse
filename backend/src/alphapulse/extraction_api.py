"""What the Sources, Review and System screens read and change about OpenAI extraction: queueing
a marked document, its runs and what they cost, the monthly cap, and the review of proposed
themes. The API holds no OpenAI key. It queues a run and wakes the worker, which sends it.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.extraction import contract, review, runs
from alphapulse.http_body import problems
from alphapulse.jobs.ledger import request_run
from alphapulse.models import ExtractionProposal, ExtractionRun, SourceDocument
from alphapulse.models.enums import (
    ExtractionOutcome,
    ExtractionStatus,
    ProposalStatus,
    ThemeDirection,
    ThemeDriver,
    ThemeGeography,
    ThemeHorizon,
    ThemeStage,
)
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.themes.register import ThemeError
from alphapulse.themes_api import (
    CitedDocumentOut,
    EvidenceExcerptOut,
    ExposureIn,
    Strength,
    ThemeDetailsIn,
    refused,
)
from alphapulse.universe.sectors import SECTORS

JOB = "extract_documents"
SECTOR_NAMES = {sector.code: sector.name for sector in SECTORS}
UsdOut = Annotated[
    Decimal, PlainSerializer(lambda value: f"{value.normalize():f}", return_type=str)
]


class RunOut(BaseModel):
    id: int
    document_id: int
    parse_id: int
    prompt_version: str
    model: str
    status: ExtractionStatus
    outcome: ExtractionOutcome | None
    requested_at: IstDatetime
    sent_at: IstDatetime | None = Field(description="When the request went to OpenAI, if it did.")
    finished_at: IstDatetime | None
    input_tokens: int | None
    output_tokens: int | None
    reserved_usd: UsdOut | None = Field(description="The most the request could cost.")
    cost_usd: UsdOut | None = Field(
        description="From the answer's token usage at published rates plus 10%. Null when no "
        "usage came back, and then the reservation counts against the cap."
    )
    detail: str | None
    proposals: int
    awaiting_review: int
    current: bool = Field(
        description="Under today's prompt version and model. Only a failed run, or one that is "
        "not current, lets the document be queued again."
    )

    @classmethod
    def of(cls, db: Session, run: ExtractionRun) -> "RunOut":
        counts = {
            status: count
            for status, count in db.execute(
                select(ExtractionProposal.status, func.count())
                .where(ExtractionProposal.run_id == run.id)
                .group_by(ExtractionProposal.status)
            ).all()
        }
        return cls(
            id=run.id,
            document_id=run.document_id,
            parse_id=run.parse_id,
            prompt_version=run.prompt_version,
            model=run.model,
            status=run.status,
            outcome=run.outcome,
            requested_at=run.requested_at,
            sent_at=run.sent_at,
            finished_at=run.finished_at,
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            reserved_usd=run.reserved_usd,
            cost_usd=run.cost_usd,
            detail=run.detail,
            proposals=sum(counts.values()),
            awaiting_review=counts.get(ProposalStatus.AWAITING_REVIEW, 0),
            current=(run.prompt_version, run.model) == (contract.PROMPT_VERSION, contract.MODEL),
        )


class RequestedOut(BaseModel):
    outcome: runs.RequestOutcome = Field(
        description="already: a run for this document, prompt and model is queued, sending or "
        "done, so nothing new was queued."
    )
    run: RunOut


class RunList(BaseModel):
    runs: list[RunOut] = Field(description="Newest first.")


class SpendOut(BaseModel):
    month: date = Field(description="The first day of the IST month counted.")
    spent_usd: UsdOut = Field(
        description="Costs of this month's sent runs, or their reservations where no usage "
        "came back."
    )
    cap_usd: UsdOut
    remaining_usd: UsdOut

    @classmethod
    def of(cls, spend: runs.Spend) -> "SpendOut":
        return cls(
            month=spend.month,
            spent_usd=spend.spent_usd,
            cap_usd=spend.cap_usd,
            remaining_usd=spend.remaining_usd,
        )


class CapIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monthly_usd: Decimal = Field(ge=0, le=1000, decimal_places=2)


class ProposalQuoteOut(BaseModel):
    page_number: int
    quote: str = Field(description="As the model wrote it.")
    result: str = Field(
        description="found, a quote-check/1 reason, or duplicate_evidence for a quote repeated "
        "on its page."
    )
    excerpt: EvidenceExcerptOut | None = Field(description="Only for a found quote.")


class ProposalSectorOut(BaseModel):
    sector_code: str
    sector_name: str
    positive: bool
    reason: str = Field(description="As the model wrote it.")


class ProposalOut(BaseModel):
    id: int
    run_id: int
    document: CitedDocumentOut
    parse_id: int
    title: str
    geography: ThemeGeography
    driver: ThemeDriver
    direction: ThemeDirection
    horizon: ThemeHorizon
    stage: ThemeStage = Field(description="The model's stage hint.")
    status: ProposalStatus
    reasons: list[str] = Field(description="Why it was auto-rejected, if it was.")
    theme_id: int | None
    decided_at: IstDatetime | None
    quotes: list[ProposalQuoteOut]
    sectors: list[ProposalSectorOut]

    @classmethod
    def of(cls, view: review.ProposalView) -> "ProposalOut":
        details = view.details
        return cls(
            id=view.id,
            run_id=view.run_id,
            document=CitedDocumentOut(
                id=view.document.id,
                publisher=view.document.publisher,
                title=view.document.title,
                published_on=view.document.published_on,
            ),
            parse_id=view.parse_id,
            title=details.title,
            geography=details.geography,
            driver=details.driver,
            direction=details.direction,
            horizon=details.horizon,
            stage=details.stage,
            status=view.status,
            reasons=list(view.reasons),
            theme_id=view.theme_id,
            decided_at=view.decided_at,
            quotes=[
                ProposalQuoteOut(
                    page_number=quote.page_number,
                    quote=quote.quote,
                    result=quote.result,
                    excerpt=None
                    if quote.excerpt is None or quote.span is None
                    else EvidenceExcerptOut(
                        start=quote.span.start,
                        end=quote.span.end,
                        before=quote.excerpt.before,
                        match=quote.excerpt.match,
                        after=quote.excerpt.after,
                    ),
                )
                for quote in view.quotes
            ],
            sectors=[
                ProposalSectorOut(
                    sector_code=sector.sector_code,
                    sector_name=SECTOR_NAMES.get(sector.sector_code, sector.sector_code),
                    positive=sector.positive,
                    reason=sector.reason,
                )
                for sector in view.sectors
            ],
        )


class ProposalList(BaseModel):
    proposals: list[ProposalOut] = Field(description="Newest run first, then in the model's order.")


class SectorExposureIn(ExposureIn):
    sector_code: str


class AcceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    details: ThemeDetailsIn
    strength: Strength
    review_by: date | None = None
    exposures: list[SectorExposureIn] = Field(
        default_factory=list,
        description="Sector exposures for the new theme. The proposal's sectors are only a "
        "suggestion.",
    )


class AddToThemeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme_id: int


class DecisionOut(BaseModel):
    proposal: ProposalOut
    theme_id: int | None
    quotes_added: int | None = Field(
        None, description="Only for add-to-theme: quotes that were new to the theme."
    )


router = APIRouter(tags=["extraction"])


def _run(db: Session, run_id: int) -> RunOut:
    return RunOut.of(db, db.get_one(ExtractionRun, run_id))


@router.post(
    "/api/documents/{document_id}/extractions",
    status_code=status.HTTP_201_CREATED,
    responses=problems(404, 409)
    | {200: {"model": RequestedOut, "description": "A run already exists. Nothing changed."}},
)
def request_extraction(document_id: int, db: Db, now: Now, response: Response) -> RequestedOut:
    """Queue the document for OpenAI extraction and wake the worker. Only a document marked as
    safe to send can be queued. A failed run can be queued again; a queued, sending or done
    one is returned instead.
    """
    try:
        outcome, run_id = runs.request_extraction(db, document_id, now=now)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except runs.NotSendableError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    if outcome is runs.RequestOutcome.QUEUED:
        request_run(db, JOB, now)
    else:
        response.status_code = status.HTTP_200_OK
    db.commit()
    return RequestedOut(outcome=outcome, run=_run(db, run_id))


@router.get("/api/documents/{document_id}/extractions", responses=problems(404))
def list_extractions(document_id: int, db: Db) -> RunList:
    if db.get(SourceDocument, document_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")
    found = db.scalars(
        select(ExtractionRun)
        .where(ExtractionRun.document_id == document_id)
        .order_by(ExtractionRun.id.desc())
    )
    return RunList(runs=[RunOut.of(db, run) for run in found])


@router.get("/api/extraction/spend")
def get_spend(db: Db, now: Now) -> SpendOut:
    """This IST month's OpenAI spend against the cap."""
    return SpendOut.of(runs.spend(db, now))


@router.put("/api/extraction/cap")
def set_cap(body: CapIn, db: Db, now: Now) -> SpendOut:
    """Set the monthly cap in US dollars. A run is sent only if its reservation fits."""
    runs.set_monthly_cap(db, body.monthly_usd, now=now)
    db.commit()
    return SpendOut.of(runs.spend(db, now))


@router.get("/api/extraction/proposals")
def list_proposals(
    db: Db,
    status_filter: Annotated[
        ProposalStatus | None, Query(alias="status", description="Only proposals in this status.")
    ] = None,
    run_id: Annotated[int | None, Query(description="Only this run's proposals.")] = None,
) -> ProposalList:
    found = review.proposals(db, status=status_filter, run_id=run_id)
    return ProposalList(proposals=[ProposalOut.of(view) for view in found])


def _decided(db: Session, proposal_id: int, quotes_added: int | None = None) -> DecisionOut:
    view = review.proposal(db, proposal_id)
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no proposal {proposal_id}")
    return DecisionOut(
        proposal=ProposalOut.of(view), theme_id=view.theme_id, quotes_added=quotes_added
    )


@router.post("/api/extraction/proposals/{proposal_id}/accept", responses=problems(404, 409, 422))
def accept_proposal(proposal_id: int, body: AcceptIn, db: Db, now: Now) -> DecisionOut:
    """Make the proposal a new theme with all its quotes, each checked again, and the chosen
    exposures. Kushagra's title, labels and strength are used, not the model's.
    """
    try:
        review.accept(
            db,
            proposal_id,
            body.details.as_details(),
            strength=body.strength,
            review_by=body.review_by,
            exposures=[
                review.ExposureChoice(choice.sector_code, choice.exposure, choice.reason)
                for choice in body.exposures
            ],
            now=now,
        )
    except ThemeError as error:
        raise refused(error) from None
    db.commit()
    return _decided(db, proposal_id)


@router.post(
    "/api/extraction/proposals/{proposal_id}/add-to-theme", responses=problems(404, 409, 422)
)
def add_proposal_to_theme(proposal_id: int, body: AddToThemeIn, db: Db, now: Now) -> DecisionOut:
    """Add the proposal's quotes to a theme that exists. Quotes it already has are skipped."""
    try:
        added = review.add_to_theme(db, proposal_id, body.theme_id, now=now)
    except ThemeError as error:
        raise refused(error) from None
    db.commit()
    return _decided(db, proposal_id, added)


@router.post("/api/extraction/proposals/{proposal_id}/reject", responses=problems(404, 409))
def reject_proposal(proposal_id: int, db: Db, now: Now) -> DecisionOut:
    try:
        review.reject(db, proposal_id, now=now)
    except ThemeError as error:
        raise refused(error) from None
    db.commit()
    return _decided(db, proposal_id)
