"""What Research → Themes reads and changes: macro themes Kushagra enters by hand, the quotes
that back each one, his strength and review-by day, and retiring or reopening a theme.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints

from alphapulse.http_body import problems
from alphapulse.models.enums import (
    ThemeDirection,
    ThemeDriver,
    ThemeGeography,
    ThemeHorizon,
    ThemeStage,
    ThemeStatus,
)
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.themes import register
from alphapulse.themes.register import (
    ConflictError,
    EvidenceRefusedError,
    InvalidChangeError,
    NotFoundError,
    ThemeError,
    TitleTakenError,
)

Strength = Annotated[
    int,
    Field(
        ge=register.MIN_STRENGTH,
        le=register.MAX_STRENGTH,
        description="How strongly the theme holds now, from -2 to +2. Negative means the "
        "evidence now points the other way.",
    ),
]
# A strength as counted: whole, or a half once a review is overdue. Sent as text, never a float.
CountedStrength = Annotated[
    Decimal, PlainSerializer(lambda value: f"{value.normalize():f}", return_type=str)
]


class ThemeDetailsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$"
        ),
    ]
    geography: ThemeGeography
    driver: ThemeDriver
    direction: ThemeDirection
    horizon: ThemeHorizon
    stage: ThemeStage

    def as_details(self) -> register.Details:
        return register.Details(
            self.title, self.geography, self.driver, self.direction, self.horizon, self.stage
        )


class QuoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parse_id: int
    page_number: int = Field(ge=1, description="The physical page, from 1.")
    quote: str = Field(
        description="Exactly as on the page. It must pass quote-check/1 there to be kept."
    )

    def as_quote(self) -> register.Quote:
        return register.Quote(self.parse_id, self.page_number, self.quote)


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strength: Strength
    review_by: date | None = Field(
        None,
        description=f"An IST day after today. Left out, it is {register.REVIEW_MONTHS} months "
        "from today.",
    )


class ThemeCreateIn(ReviewIn):
    details: ThemeDetailsIn
    evidence: QuoteIn = Field(description="The first quote. A theme always has at least one.")


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ThemeStatus


class ThemeOut(BaseModel):
    id: int
    title: str
    geography: ThemeGeography
    driver: ThemeDriver
    direction: ThemeDirection
    horizon: ThemeHorizon
    stage: ThemeStage
    status: ThemeStatus
    strength: int = Field(description="As Kushagra set it at the last review.")
    counted_strength: CountedStrength = Field(
        description="What the theme counts for today: the strength, half of it once the "
        "review is overdue, and 0 once retired."
    )
    review_by: date
    review_state: register.ReviewState
    created_at: IstDatetime
    reviewed_at: IstDatetime
    evidence_count: int

    @classmethod
    def of(cls, view: register.ThemeView) -> "ThemeOut":
        details = view.details
        return cls(
            id=view.id,
            title=details.title,
            geography=details.geography,
            driver=details.driver,
            direction=details.direction,
            horizon=details.horizon,
            stage=details.stage,
            status=view.status,
            strength=view.strength,
            counted_strength=view.effective_strength,
            review_by=view.review_by,
            review_state=view.review_state,
            created_at=view.created_at,
            reviewed_at=view.reviewed_at,
            evidence_count=view.evidence_count,
        )


class CitedDocumentOut(BaseModel):
    id: int
    publisher: str
    title: str
    published_on: date | None


class EvidenceExcerptOut(BaseModel):
    start: int = Field(description="Code-point offset of the match in the stored page text.")
    end: int = Field(description="Code-point offset just after the match.")
    before: str
    match: str = Field(description="The stored text matched, as stored.")
    after: str


class EvidenceOut(BaseModel):
    id: int
    document: CitedDocumentOut
    parse_id: int
    page_number: int
    quote: str = Field(description="As Kushagra typed it.")
    policy: str = Field(description="The quote-check policy it passed, such as quote-check/1.")
    excerpt: EvidenceExcerptOut
    added_at: IstDatetime

    @classmethod
    def of(cls, evidence: register.Evidence) -> "EvidenceOut":
        document, excerpt = evidence.document, evidence.excerpt
        return cls(
            id=evidence.id,
            document=CitedDocumentOut(
                id=document.id,
                publisher=document.publisher,
                title=document.title,
                published_on=document.published_on,
            ),
            parse_id=evidence.parse_id,
            page_number=evidence.page_number,
            quote=evidence.quote,
            policy=evidence.policy,
            excerpt=EvidenceExcerptOut(
                start=evidence.span.start,
                end=evidence.span.end,
                before=excerpt.before,
                match=excerpt.match,
                after=excerpt.after,
            ),
            added_at=evidence.added_at,
        )


class ThemeDetailOut(BaseModel):
    theme: ThemeOut
    evidence: list[EvidenceOut] = Field(description="Oldest first.")


class EvidenceAddedOut(BaseModel):
    outcome: register.EvidenceOutcome = Field(
        description="already_recorded: this place on this page already backs the theme. "
        "Nothing was written."
    )
    evidence_id: int
    detail: ThemeDetailOut


class ThemeList(BaseModel):
    today: date = Field(description="The IST day review states were judged on.")
    themes: list[ThemeOut] = Field(description="Active themes first, then by title.")


router = APIRouter(prefix="/api/themes", tags=["themes"])

_STATUS = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    TitleTakenError: status.HTTP_409_CONFLICT,
    ConflictError: status.HTTP_409_CONFLICT,
    InvalidChangeError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    EvidenceRefusedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


def _refused(error: ThemeError) -> HTTPException:
    return HTTPException(_STATUS[type(error)], str(error))


def _detail(db: Db, theme_id: int, today: date) -> ThemeDetailOut:
    found = register.theme(db, theme_id, today=today)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no theme {theme_id}")
    return ThemeDetailOut(
        theme=ThemeOut.of(found.theme), evidence=[EvidenceOut.of(e) for e in found.evidence]
    )


@router.get("")
def list_themes(
    db: Db,
    now: Now,
    status_filter: Annotated[
        ThemeStatus | None, Query(alias="status", description="Only themes in this status.")
    ] = None,
) -> ThemeList:
    today = register.ist_day(now)
    return ThemeList(
        today=today,
        themes=[
            ThemeOut.of(view) for view in register.themes(db, today=today, status=status_filter)
        ],
    )


@router.post("", status_code=status.HTTP_201_CREATED, responses=problems(409, 422))
def create_theme(body: ThemeCreateIn, db: Db, now: Now) -> ThemeDetailOut:
    """Add an active theme with its first quote. The quote must pass quote-check/1 on the page
    it cites, or nothing is saved.
    """
    try:
        theme_id = register.create_theme(
            db,
            body.details.as_details(),
            strength=body.strength,
            review_by=body.review_by,
            quote=body.evidence.as_quote(),
            now=now,
        )
    except ThemeError as error:
        raise _refused(error) from None
    db.commit()
    return _detail(db, theme_id, register.ist_day(now))


@router.get("/{theme_id}", responses=problems(404))
def get_theme(theme_id: int, db: Db, now: Now) -> ThemeDetailOut:
    return _detail(db, theme_id, register.ist_day(now))


@router.put("/{theme_id}/details", responses=problems(404, 409))
def correct_details(theme_id: int, details: ThemeDetailsIn, db: Db, now: Now) -> ThemeDetailOut:
    """Replace the title and labels. Strength, review-by day and evidence stay as they are."""
    try:
        register.correct_details(db, theme_id, details.as_details(), now=now)
    except ThemeError as error:
        raise _refused(error) from None
    db.commit()
    return _detail(db, theme_id, register.ist_day(now))


@router.post("/{theme_id}/review", responses=problems(404, 409, 422))
def review_theme(theme_id: int, body: ReviewIn, db: Db, now: Now) -> ThemeDetailOut:
    """Set the strength and the next review-by day. Only an active theme is reviewed."""
    try:
        register.review(db, theme_id, strength=body.strength, review_by=body.review_by, now=now)
    except ThemeError as error:
        raise _refused(error) from None
    db.commit()
    return _detail(db, theme_id, register.ist_day(now))


@router.put("/{theme_id}/status", responses=problems(404))
def set_status(theme_id: int, body: StatusIn, db: Db, now: Now) -> ThemeDetailOut:
    """Retire a theme, so it counts for nothing, or reopen it as it was."""
    try:
        register.set_status(db, theme_id, body.status, now=now)
    except ThemeError as error:
        raise _refused(error) from None
    db.commit()
    return _detail(db, theme_id, register.ist_day(now))


@router.post(
    "/{theme_id}/evidence",
    status_code=status.HTTP_201_CREATED,
    responses=problems(404, 422)
    | {
        200: {
            "model": EvidenceAddedOut,
            "description": "This place on this page already backs the theme. Nothing changed.",
        }
    },
)
def add_evidence(
    theme_id: int, body: QuoteIn, db: Db, now: Now, response: Response
) -> EvidenceAddedOut:
    """Add a quote that passes quote-check/1 on the page it cites."""
    try:
        outcome, evidence_id = register.add_evidence(db, theme_id, body.as_quote(), now=now)
    except ThemeError as error:
        raise _refused(error) from None
    db.commit()
    if outcome is register.EvidenceOutcome.ALREADY_RECORDED:
        response.status_code = status.HTTP_200_OK
    return EvidenceAddedOut(
        outcome=outcome,
        evidence_id=evidence_id,
        detail=_detail(db, theme_id, register.ist_day(now)),
    )


@router.delete("/{theme_id}/evidence/{evidence_id}", responses=problems(404, 409))
def remove_evidence(theme_id: int, evidence_id: int, db: Db, now: Now) -> ThemeDetailOut:
    """Remove a quote. The last one cannot be removed: a theme always has evidence."""
    try:
        register.remove_evidence(db, theme_id, evidence_id, now=now)
    except ThemeError as error:
        raise _refused(error) from None
    db.commit()
    return _detail(db, theme_id, register.ist_day(now))
