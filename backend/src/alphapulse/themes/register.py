"""Themes Kushagra enters by hand, each backed by quotes that pass the quote check on a stored
page. The only writer of `theme` and `theme_evidence`, and every change is in `audit_log`.

A theme's strength is what Kushagra set at its last review. Once its review-by day has passed
with no new review, the strength counts at half, and the theme is shown as overdue. That is
computed when read, from the IST day, so no job has to run for it and nothing is rewritten.
"""

import calendar
import hashlib
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.documents import library, quote_check
from alphapulse.models import (
    AuditLog,
    DocumentParse,
    Sector,
    SourceDocument,
    Theme,
    ThemeEvidence,
    ThemeSectorExposure,
)
from alphapulse.models.enums import (
    ThemeDirection,
    ThemeDriver,
    ThemeGeography,
    ThemeHorizon,
    ThemeStage,
    ThemeStatus,
)
from alphapulse.universe.importer import sync_sectors
from alphapulse.universe.sectors import SECTORS

REVIEW_MONTHS = 3
MIN_STRENGTH, MAX_STRENGTH = -2, 2
# Strength counts at this share once a review is overdue.
OVERDUE_FACTOR = Decimal("0.5")
_TITLE_LOCK = int.from_bytes(
    hashlib.blake2b(b"alphapulse.theme.title", digest_size=8).digest(), "big", signed=True
)


class ReviewState(StrEnum):
    CURRENT = "current"
    # The review-by day has passed. The strength counts at half until the next review.
    OVERDUE = "overdue"
    # Retired themes count for nothing, so their review dates no longer matter.
    RETIRED = "retired"


@dataclass(frozen=True)
class Details:
    title: str
    geography: ThemeGeography
    driver: ThemeDriver
    direction: ThemeDirection
    horizon: ThemeHorizon
    stage: ThemeStage


@dataclass(frozen=True)
class Quote:
    """A quote to cite, on one physical page of one parse."""

    parse_id: int
    page_number: int
    text: str


@dataclass(frozen=True)
class CitedDocument:
    id: int
    publisher: str
    title: str
    published_on: date | None


@dataclass(frozen=True)
class Evidence:
    id: int
    document: CitedDocument
    parse_id: int
    page_number: int
    quote: str
    policy: str
    span: quote_check.Span
    # The stored text at the span, with what surrounds it.
    excerpt: quote_check.Excerpt
    added_at: datetime


@dataclass(frozen=True)
class ThemeView:
    id: int
    details: Details
    status: ThemeStatus
    strength: int
    effective_strength: Decimal
    review_by: date
    review_state: ReviewState
    created_at: datetime
    reviewed_at: datetime
    evidence_count: int


@dataclass(frozen=True)
class Exposure:
    sector_code: str
    sector_name: str
    exposure: int
    reason: str
    updated_at: datetime


@dataclass(frozen=True)
class ThemeWithEvidence:
    theme: ThemeView
    evidence: list[Evidence]
    # In the funnel's sector order.
    exposures: list[Exposure]


@dataclass(frozen=True)
class Contribution:
    theme_id: int
    title: str
    counted_strength: Decimal
    exposure: int
    contribution: Decimal


@dataclass(frozen=True)
class SectorTailwind:
    sector_code: str
    sector_name: str
    tailwind: Decimal
    # Largest effect first, then by title.
    contributions: list[Contribution]


class ThemeError(Exception):
    """A change refused, with a message for Kushagra."""


class NotFoundError(ThemeError):
    pass


class TitleTakenError(ThemeError):
    pass


class EvidenceRefusedError(ThemeError):
    """The quote did not pass the quote check on that page, or the page does not exist."""

    def __init__(self, message: str, reason: quote_check.Reason | None) -> None:
        super().__init__(message)
        self.reason = reason


class ConflictError(ThemeError):
    """The change does not fit the theme as it is now."""


class InvalidChangeError(ThemeError):
    pass


class EvidenceOutcome(StrEnum):
    ADDED = "added"
    # The same place on the same page is already evidence for this theme. Nothing was written.
    ALREADY_RECORDED = "already_recorded"


def ist_day(now: datetime) -> date:
    return now.astimezone(IST).date()


def add_months(day: date, months: int) -> date:
    """The same day of the month `months` later, or that month's last day if it is shorter."""
    month_index = day.year * 12 + day.month - 1 + months
    year, month = divmod(month_index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def default_review_by(now: datetime) -> date:
    return add_months(ist_day(now), REVIEW_MONTHS)


def review_state(status: ThemeStatus, review_by: date, today: date) -> ReviewState:
    if status is ThemeStatus.RETIRED:
        return ReviewState.RETIRED
    return ReviewState.OVERDUE if today > review_by else ReviewState.CURRENT


def effective_strength(status: ThemeStatus, strength: int, review_by: date, today: date) -> Decimal:
    """What the theme counts for today: nothing once retired, half once its review is overdue."""
    match review_state(status, review_by, today):
        case ReviewState.RETIRED:
            return Decimal(0)
        case ReviewState.OVERDUE:
            return Decimal(strength) * OVERDUE_FACTOR
        case ReviewState.CURRENT:
            return Decimal(strength)


def create_theme(
    session: Session,
    details: Details,
    *,
    strength: int,
    review_by: date | None,
    quote: Quote,
    now: datetime,
) -> int:
    """Add an active theme with its first evidence, in the caller's transaction."""
    _check_strength(strength)
    review_by = _review_day(review_by, now)
    _lock_titles(session)
    _check_title_free(session, details.title, None, "Add this evidence to it instead.")
    found = _verified(session, quote)
    theme = Theme(
        **_details_columns(details),
        strength=strength,
        review_by=review_by,
        status=ThemeStatus.ACTIVE,
        created_at=now,
        reviewed_at=now,
    )
    session.add(theme)
    session.flush()
    evidence = _evidence(theme.id, quote, found, now)
    session.add(evidence)
    session.flush()
    _audit(session, now, "create_theme", theme.id, None, _snapshot(theme))
    _audit(session, now, "add_theme_evidence", theme.id, None, _evidence_json(evidence))
    return theme.id


def correct_details(session: Session, theme_id: int, details: Details, *, now: datetime) -> None:
    theme = _locked(session, theme_id)
    before = _snapshot(theme)
    if _details(theme) == details:
        return
    if details.title != theme.title:
        _lock_titles(session)
        _check_title_free(session, details.title, theme_id, "Choose another title.")
    for name, value in _details_columns(details).items():
        setattr(theme, name, value)
    _audit(session, now, "correct_theme_details", theme_id, before, _snapshot(theme))


def review(
    session: Session, theme_id: int, *, strength: int, review_by: date | None, now: datetime
) -> None:
    """Kushagra's fresh judgement: a strength and the day by which to look again."""
    _check_strength(strength)
    review_by = _review_day(review_by, now)
    theme = _locked(session, theme_id)
    if theme.status is ThemeStatus.RETIRED:
        raise ConflictError(f"“{theme.title}” is retired. Reopen it before reviewing it.")
    before = _snapshot(theme)
    theme.strength = strength
    theme.review_by = review_by
    theme.reviewed_at = now
    _audit(session, now, "review_theme", theme_id, before, _snapshot(theme))


def set_status(session: Session, theme_id: int, status: ThemeStatus, *, now: datetime) -> None:
    """Retire a theme or reopen it. Reopening keeps its strength and review-by day as they were,
    so a lapsed review is still overdue until the next review.
    """
    theme = _locked(session, theme_id)
    if theme.status is status:
        return
    before = _snapshot(theme)
    theme.status = status
    action = "retire_theme" if status is ThemeStatus.RETIRED else "reopen_theme"
    _audit(session, now, action, theme_id, before, _snapshot(theme))


def add_evidence(
    session: Session, theme_id: int, quote: Quote, *, now: datetime
) -> tuple[EvidenceOutcome, int]:
    _locked(session, theme_id)
    found = _verified(session, quote)
    existing = session.scalar(
        select(ThemeEvidence.id).where(
            ThemeEvidence.theme_id == theme_id,
            ThemeEvidence.parse_id == quote.parse_id,
            ThemeEvidence.page_number == quote.page_number,
            ThemeEvidence.match_start == found.span.start,
            ThemeEvidence.match_end == found.span.end,
        )
    )
    if existing is not None:
        return EvidenceOutcome.ALREADY_RECORDED, existing
    evidence = _evidence(theme_id, quote, found, now)
    session.add(evidence)
    session.flush()
    _audit(session, now, "add_theme_evidence", theme_id, None, _evidence_json(evidence))
    return EvidenceOutcome.ADDED, evidence.id


def remove_evidence(session: Session, theme_id: int, evidence_id: int, *, now: datetime) -> None:
    theme = _locked(session, theme_id)
    evidence = session.scalar(
        select(ThemeEvidence).where(
            ThemeEvidence.id == evidence_id, ThemeEvidence.theme_id == theme_id
        )
    )
    if evidence is None:
        raise NotFoundError(f"theme {theme_id} has no evidence {evidence_id}")
    count = session.scalar(
        select(func.count()).select_from(ThemeEvidence).where(ThemeEvidence.theme_id == theme_id)
    )
    if count == 1:
        raise ConflictError(
            f"This is the only evidence for “{theme.title}”. Add another quote before removing it."
        )
    before = _evidence_json(evidence)
    session.delete(evidence)
    _audit(session, now, "remove_theme_evidence", theme_id, before, None)


def themes(session: Session, *, today: date, status: ThemeStatus | None = None) -> list[ThemeView]:
    """Active themes first, then by title."""
    statement = select(Theme, _evidence_count())
    if status is not None:
        statement = statement.where(Theme.status == status)
    rows = session.execute(
        statement.order_by(
            case((Theme.status == ThemeStatus.ACTIVE, 0), else_=1),
            func.lower(Theme.title),
            Theme.id,
        )
    )
    return [_view(theme, count, today) for theme, count in rows]


def theme(session: Session, theme_id: int, *, today: date) -> ThemeWithEvidence | None:
    row = session.execute(
        select(Theme, _evidence_count()).where(Theme.id == theme_id)
    ).one_or_none()
    if row is None:
        return None
    found, count = row
    return ThemeWithEvidence(
        _view(found, count, today),
        _evidence_of(session, theme_id),
        _exposures_of(session, theme_id),
    )


def _evidence_count() -> Any:
    return (
        select(func.count())
        .where(ThemeEvidence.theme_id == Theme.id)
        .correlate(Theme)
        .scalar_subquery()
    )


def _evidence_of(session: Session, theme_id: int) -> list[Evidence]:
    rows = session.execute(
        select(ThemeEvidence, SourceDocument)
        .join(DocumentParse, DocumentParse.id == ThemeEvidence.parse_id)
        .join(SourceDocument, SourceDocument.id == DocumentParse.document_id)
        .where(ThemeEvidence.theme_id == theme_id)
        .order_by(ThemeEvidence.added_at, ThemeEvidence.id)
    )
    found = []
    for evidence, document in rows:
        page = library.page(session, evidence.parse_id, evidence.page_number)
        if page is None:
            raise RuntimeError(f"evidence {evidence.id} cites a page that is not stored")
        span = quote_check.Span(evidence.match_start, evidence.match_end)
        found.append(
            Evidence(
                id=evidence.id,
                document=CitedDocument(
                    document.id, document.publisher, document.title, document.published_on
                ),
                parse_id=evidence.parse_id,
                page_number=evidence.page_number,
                quote=evidence.quote,
                policy=evidence.policy,
                span=span,
                excerpt=quote_check.excerpt(page.text, span),
                added_at=evidence.added_at,
            )
        )
    return found


def _view(theme: Theme, evidence_count: int, today: date) -> ThemeView:
    return ThemeView(
        id=theme.id,
        details=_details(theme),
        status=theme.status,
        strength=theme.strength,
        effective_strength=effective_strength(theme.status, theme.strength, theme.review_by, today),
        review_by=theme.review_by,
        review_state=review_state(theme.status, theme.review_by, today),
        created_at=theme.created_at,
        reviewed_at=theme.reviewed_at,
        evidence_count=evidence_count,
    )


def _details(theme: Theme) -> Details:
    return Details(
        theme.title, theme.geography, theme.driver, theme.direction, theme.horizon, theme.stage
    )


def _details_columns(details: Details) -> dict[str, Any]:
    return asdict(details)


def _check_strength(strength: int) -> None:
    if not MIN_STRENGTH <= strength <= MAX_STRENGTH:
        raise InvalidChangeError(
            f"Strength runs from {MIN_STRENGTH} to +{MAX_STRENGTH}, not {strength}."
        )


def _review_day(review_by: date | None, now: datetime) -> date:
    today = ist_day(now)
    if review_by is None:
        return add_months(today, REVIEW_MONTHS)
    if review_by <= today:
        raise InvalidChangeError(
            f"The review-by day must be after today, {today:%d %b %Y}, in India time."
        )
    return review_by


def _lock_titles(session: Session) -> None:
    session.execute(select(func.pg_advisory_xact_lock(_TITLE_LOCK)))


def _check_title_free(session: Session, title: str, theme_id: int | None, advice: str) -> None:
    statement = select(Theme.title).where(func.lower(Theme.title) == func.lower(title))
    if theme_id is not None:
        statement = statement.where(Theme.id != theme_id)
    taken = session.scalar(statement)
    if taken is not None:
        raise TitleTakenError(f"A theme called “{taken}” already exists. {advice}")


def _locked(session: Session, theme_id: int) -> Theme:
    found = session.scalars(
        select(Theme).where(Theme.id == theme_id).with_for_update()
    ).one_or_none()
    if found is None:
        raise NotFoundError(f"no theme {theme_id}")
    return found


def _verified(session: Session, quote: Quote) -> quote_check.Found:
    page = library.page(session, quote.parse_id, quote.page_number)
    if page is None:
        raise EvidenceRefusedError(
            f"Parse {quote.parse_id} has no page {quote.page_number}.", reason=None
        )
    result = quote_check.check(page.text, quote.text)
    match result:
        case quote_check.Found():
            return result
        case quote_check.NotVerified(reason=reason):
            raise EvidenceRefusedError(
                f"The quote was not verified on page {quote.page_number}. "
                f"{quote_check.message(result)}",
                reason=reason,
            )


def _evidence(
    theme_id: int, quote: Quote, found: quote_check.Found, now: datetime
) -> ThemeEvidence:
    return ThemeEvidence(
        theme_id=theme_id,
        parse_id=quote.parse_id,
        page_number=quote.page_number,
        quote=quote.text,
        policy=quote_check.POLICY,
        match_start=found.span.start,
        match_end=found.span.end,
        added_at=now,
    )


def _snapshot(theme: Theme) -> dict[str, Any]:
    return {
        "title": theme.title,
        "geography": str(theme.geography),
        "driver": str(theme.driver),
        "direction": str(theme.direction),
        "horizon": str(theme.horizon),
        "stage": str(theme.stage),
        "strength": theme.strength,
        "review_by": theme.review_by.isoformat(),
        "status": str(theme.status),
    }


def _evidence_json(evidence: ThemeEvidence) -> dict[str, Any]:
    return {
        "evidence_id": evidence.id,
        "parse_id": evidence.parse_id,
        "page_number": evidence.page_number,
        "quote": evidence.quote,
        "policy": evidence.policy,
        "match_start": evidence.match_start,
        "match_end": evidence.match_end,
    }


def _audit(
    session: Session,
    now: datetime,
    action: str,
    theme_id: int,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="theme",
            entity_id=str(theme_id),
            before=before,
            after=after,
        )
    )


EXPOSURE_RANGE = (-2, 2)
_SECTOR_NAMES = {sector.code: sector.name for sector in SECTORS}


class ExposureOutcome(StrEnum):
    SET = "set"
    UNCHANGED = "unchanged"


def set_exposure(
    session: Session, theme_id: int, sector_code: str, exposure: int, reason: str, *, now: datetime
) -> ExposureOutcome:
    """Set how a theme moves one sector, in the caller's transaction."""
    low, high = EXPOSURE_RANGE
    if exposure == 0 or not low <= exposure <= high:
        raise InvalidChangeError(
            f"Exposure runs from {low} to +{high}, and not 0. Remove the sector instead of "
            "setting 0."
        )
    if sector_code not in _SECTOR_NAMES:
        raise NotFoundError(f"no sector {sector_code!r}")
    _locked(session, theme_id)
    if session.get(Sector, sector_code) is None:
        sync_sectors(session)
    row = session.get(ThemeSectorExposure, (theme_id, sector_code), with_for_update=True)
    before = None if row is None else _exposure_json(row)
    if row is not None and (row.exposure, row.reason) == (exposure, reason):
        return ExposureOutcome.UNCHANGED
    if row is None:
        row = ThemeSectorExposure(theme_id=theme_id, sector_code=sector_code)
        session.add(row)
    row.exposure = exposure
    row.reason = reason
    row.updated_at = now
    session.flush()
    _audit(session, now, "set_theme_exposure", theme_id, before, _exposure_json(row))
    return ExposureOutcome.SET


def remove_exposure(session: Session, theme_id: int, sector_code: str, *, now: datetime) -> None:
    _locked(session, theme_id)
    row = session.get(ThemeSectorExposure, (theme_id, sector_code), with_for_update=True)
    if row is None:
        raise NotFoundError(f"theme {theme_id} has no exposure to {sector_code!r}")
    before = _exposure_json(row)
    session.delete(row)
    _audit(session, now, "remove_theme_exposure", theme_id, before, None)


def tailwind(session: Session, *, today: date) -> list[SectorTailwind]:
    """For every sector, the sum over active themes of counted strength times exposure."""
    rows = session.execute(
        select(Theme, ThemeSectorExposure, Sector.name)
        .join(ThemeSectorExposure, ThemeSectorExposure.theme_id == Theme.id)
        .join(Sector, Sector.code == ThemeSectorExposure.sector_code)
        .where(Theme.status == ThemeStatus.ACTIVE)
    )
    # Every sector the funnel scores now, then any that left the list but still has exposures.
    names = dict(_SECTOR_NAMES)
    by_sector: dict[str, list[Contribution]] = {sector.code: [] for sector in SECTORS}
    for theme, exposure, sector_name in rows:
        names.setdefault(exposure.sector_code, sector_name)
        counted = effective_strength(theme.status, theme.strength, theme.review_by, today)
        by_sector.setdefault(exposure.sector_code, []).append(
            Contribution(
                theme.id, theme.title, counted, exposure.exposure, counted * exposure.exposure + 0
            )
        )
    return [
        SectorTailwind(
            sector_code=code,
            sector_name=names[code],
            tailwind=sum((c.contribution for c in found), Decimal(0)) + 0,
            contributions=sorted(
                found, key=lambda c: (-abs(c.contribution), c.title.casefold(), c.theme_id)
            ),
        )
        for code, found in by_sector.items()
    ]


def _exposures_of(session: Session, theme_id: int) -> list[Exposure]:
    rows = session.execute(
        select(ThemeSectorExposure, Sector.name)
        .join(Sector, Sector.code == ThemeSectorExposure.sector_code)
        .where(ThemeSectorExposure.theme_id == theme_id)
        .order_by(Sector.sort_order, Sector.code)
    )
    return [
        Exposure(row.sector_code, name, row.exposure, row.reason, row.updated_at)
        for row, name in rows
    ]


def _exposure_json(row: ThemeSectorExposure) -> dict[str, Any]:
    return {"sector_code": row.sector_code, "exposure": row.exposure, "reason": row.reason}
