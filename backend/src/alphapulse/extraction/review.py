"""Kushagra's review of proposed themes: make one a theme, add its quotes to a theme that
exists, or reject it. Themes change only through `themes.register`, which checks every quote
again and audits each change. Each decision is made once, and is audited here.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.documents import library, quote_check
from alphapulse.models import (
    AuditLog,
    ExtractionProposal,
    ExtractionQuote,
    ExtractionRun,
    ExtractionSector,
    SourceDocument,
)
from alphapulse.models.enums import ProposalStatus
from alphapulse.themes import register
from alphapulse.themes.register import ConflictError

_ACTIONS = {
    ProposalStatus.ACCEPTED: "accept_proposal",
    ProposalStatus.ADDED_TO_THEME: "add_proposal_to_theme",
    ProposalStatus.REJECTED: "reject_proposal",
}


class DecisionError(ConflictError):
    """The proposal cannot take this decision as it stands."""


@dataclass(frozen=True)
class ExposureChoice:
    sector_code: str
    exposure: int
    reason: str


@dataclass(frozen=True)
class QuoteView:
    page_number: int
    quote: str
    result: str
    excerpt: quote_check.Excerpt | None
    span: quote_check.Span | None


@dataclass(frozen=True)
class SectorView:
    sector_code: str
    positive: bool
    reason: str


@dataclass(frozen=True)
class ProposalView:
    id: int
    run_id: int
    document: register.CitedDocument
    parse_id: int
    details: register.Details
    status: ProposalStatus
    reasons: tuple[str, ...]
    theme_id: int | None
    decided_at: datetime | None
    quotes: tuple[QuoteView, ...]
    sectors: tuple[SectorView, ...]


def proposals(
    session: Session, *, status: ProposalStatus | None = None, run_id: int | None = None
) -> list[ProposalView]:
    """Newest run first, then in the model's order."""
    statement = (
        select(ExtractionProposal, ExtractionRun.parse_id, SourceDocument)
        .join(ExtractionRun, ExtractionRun.id == ExtractionProposal.run_id)
        .join(SourceDocument, SourceDocument.id == ExtractionRun.document_id)
    )
    if status is not None:
        statement = statement.where(ExtractionProposal.status == status)
    if run_id is not None:
        statement = statement.where(ExtractionProposal.run_id == run_id)
    rows = session.execute(
        statement.order_by(ExtractionRun.id.desc(), ExtractionProposal.ordinal)
    ).all()
    return [_view(session, proposal, parse_id, document) for proposal, parse_id, document in rows]


def proposal(session: Session, proposal_id: int) -> ProposalView | None:
    row = session.execute(
        select(ExtractionProposal, ExtractionRun.parse_id, SourceDocument)
        .join(ExtractionRun, ExtractionRun.id == ExtractionProposal.run_id)
        .join(SourceDocument, SourceDocument.id == ExtractionRun.document_id)
        .where(ExtractionProposal.id == proposal_id)
    ).one_or_none()
    return None if row is None else _view(session, *row)


def accept(
    session: Session,
    proposal_id: int,
    details: register.Details,
    *,
    strength: int,
    review_by: date | None,
    exposures: list[ExposureChoice],
    now: datetime,
) -> int:
    """Make the proposal a new theme with all its quotes and the chosen exposures, in the
    caller's transaction. Returns the theme's id.
    """
    found, parse_id = _awaiting(session, proposal_id)
    quotes = _quotes(session, proposal_id, parse_id)
    theme_id = register.create_theme(
        session, details, strength=strength, review_by=review_by, quote=quotes[0], now=now
    )
    for quote in quotes[1:]:
        register.add_evidence(session, theme_id, quote, now=now)
    for choice in exposures:
        register.set_exposure(
            session, theme_id, choice.sector_code, choice.exposure, choice.reason, now=now
        )
    _decide(session, found, ProposalStatus.ACCEPTED, theme_id, now)
    return theme_id


def add_to_theme(session: Session, proposal_id: int, theme_id: int, *, now: datetime) -> int:
    """Add the proposal's quotes to a theme that exists. Returns how many were new to it."""
    found, parse_id = _awaiting(session, proposal_id)
    added = 0
    for quote in _quotes(session, proposal_id, parse_id):
        outcome, _ = register.add_evidence(session, theme_id, quote, now=now)
        added += outcome is register.EvidenceOutcome.ADDED
    _decide(session, found, ProposalStatus.ADDED_TO_THEME, theme_id, now)
    return added


def reject(session: Session, proposal_id: int, *, now: datetime) -> None:
    found, _ = _awaiting(session, proposal_id)
    _decide(session, found, ProposalStatus.REJECTED, None, now)


def _awaiting(session: Session, proposal_id: int) -> tuple[ExtractionProposal, int]:
    row = session.execute(
        select(ExtractionProposal, ExtractionRun.parse_id)
        .join(ExtractionRun, ExtractionRun.id == ExtractionProposal.run_id)
        .where(ExtractionProposal.id == proposal_id)
        .with_for_update(of=ExtractionProposal)
    ).one_or_none()
    if row is None:
        raise register.NotFoundError(f"no proposal {proposal_id}")
    found, parse_id = row
    if found.status is not ProposalStatus.AWAITING_REVIEW:
        raise DecisionError(
            f"This proposal is {found.status.replace('_', ' ')}, so it cannot be decided again."
        )
    return found, parse_id


def _quotes(session: Session, proposal_id: int, parse_id: int) -> list[register.Quote]:
    rows = session.scalars(
        select(ExtractionQuote)
        .where(ExtractionQuote.proposal_id == proposal_id)
        .order_by(ExtractionQuote.ordinal)
    )
    return [register.Quote(parse_id, row.page_number, row.quote) for row in rows]


def _decide(
    session: Session,
    found: ExtractionProposal,
    status: ProposalStatus,
    theme_id: int | None,
    now: datetime,
) -> None:
    before = _snapshot(found)
    found.status = status
    found.theme_id = theme_id
    found.decided_at = now
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=_ACTIONS[status],
            entity_type="extraction_proposal",
            entity_id=str(found.id),
            before=before,
            after=_snapshot(found),
        )
    )


def _snapshot(found: ExtractionProposal) -> dict[str, Any]:
    return {"status": str(found.status), "theme_id": found.theme_id, "title": found.title}


def _view(
    session: Session, found: ExtractionProposal, parse_id: int, document: SourceDocument
) -> ProposalView:
    quotes = []
    for row in session.scalars(
        select(ExtractionQuote)
        .where(ExtractionQuote.proposal_id == found.id)
        .order_by(ExtractionQuote.ordinal)
    ):
        span = None
        excerpt = None
        if row.match_start is not None and row.match_end is not None:
            span = quote_check.Span(row.match_start, row.match_end)
            page = library.page(session, parse_id, row.page_number)
            if page is not None:
                excerpt = quote_check.excerpt(page.text, span)
        quotes.append(QuoteView(row.page_number, row.quote, row.result, excerpt, span))
    sectors = tuple(
        SectorView(row.sector_code, row.positive, row.reason)
        for row in session.scalars(
            select(ExtractionSector)
            .where(ExtractionSector.proposal_id == found.id)
            .order_by(ExtractionSector.ordinal)
        )
    )
    return ProposalView(
        id=found.id,
        run_id=found.run_id,
        document=register.CitedDocument(
            document.id, document.publisher, document.title, document.published_on
        ),
        parse_id=parse_id,
        details=register.Details(
            found.title, found.geography, found.driver, found.direction, found.horizon, found.stage
        ),
        status=found.status,
        reasons=tuple(found.reasons.splitlines()) if found.reasons else (),
        theme_id=found.theme_id,
        decided_at=found.decided_at,
        quotes=tuple(quotes),
        sectors=sectors,
    )
