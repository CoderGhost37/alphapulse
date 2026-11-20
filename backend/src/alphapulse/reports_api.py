"""Research reports on one company, entered by hand, and the consensus across them. Read by the
candidate sheet now and the Dossier's Research tab later.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints
from sqlalchemy import select

from alphapulse.http_body import problems
from alphapulse.models import Instrument
from alphapulse.models.enums import EstimateMetric, ReportFigureKind, ReportRating
from alphapulse.reports import consensus, register
from alphapulse.reports.register import (
    InvalidReportError,
    QuoteRefusedError,
    ReportError,
    ReportExistsError,
    ReportNotFoundError,
)
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/companies/{isin}/reports", tags=["reports"])

# Longer than any field may be after trimming, so a refusal can say how long it was.
ShortText = Annotated[str, StringConstraints(max_length=1000)]
# A stored amount as a decimal string without the column's trailing zeros: 12450.5, not
# 12450.500000000000000000000000.
Plain = Annotated[Decimal, PlainSerializer(register.plain, return_type=str)]


class CitationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parse_id: int = Field(description="A parse of the report's own document.")
    page_number: int = Field(ge=1, description="The physical page, from 1.")
    quote: Annotated[str, StringConstraints(max_length=8000)] = Field(
        description="Exactly as on the page. It must pass quote-check/1 there to be kept."
    )

    def as_citation(self) -> register.Citation:
        return register.Citation(self.parse_id, self.page_number, self.quote)


class RatingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    word: ShortText = Field(description="The broker's own rating, as it writes it.")
    bucket: ReportRating | None = Field(
        default=None,
        description="Null maps a word that means the same at every broker, such as Buy, "
        "Accumulate or Neutral; a relative word such as Outperform needs one.",
    )
    citation: CitationIn


class TargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price: Decimal = Field(description="Rupees per share, as a decimal string.")
    horizon_months: int | None = Field(default=None, description="1 to 60. Null when unstated.")
    citation: CitationIn


class EstimateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fiscal_year: int = Field(description="The year the fiscal year ends in: 2027 for FY27.")
    metric: EstimateMetric
    value: Decimal = Field(
        description="Crore for revenue, EBITDA and PAT; rupees per share for EPS. A decimal "
        "string, as the report states it."
    )
    citation: CitationIn


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    broker: ShortText
    report_date: date = Field(description="The IST day the report is dated.")
    rating: RatingIn
    target: TargetIn | None = None
    estimates: list[EstimateIn] = Field(default=[], max_length=40)

    def as_entry(self) -> register.Entry:
        target = self.target
        return register.Entry(
            broker=self.broker,
            report_date=self.report_date,
            rating_text=self.rating.word,
            rating=self.rating.bucket,
            rating_citation=self.rating.citation.as_citation(),
            target=None
            if target is None
            else register.Target(
                target.price, target.horizon_months, target.citation.as_citation()
            ),
            estimates=tuple(
                register.Estimate(
                    estimate.fiscal_year,
                    estimate.metric,
                    estimate.value,
                    estimate.citation.as_citation(),
                )
                for estimate in self.estimates
            ),
        )


class NewReportIn(ReportIn):
    document_id: int = Field(description="A stored document in the Sources library.")


class CitationOut(BaseModel):
    parse_id: int
    page_number: int
    quote: str
    policy: str
    start: int = Field(description="Where the quote was found in the page text, code points.")
    end: int


class EstimateOut(BaseModel):
    fiscal_year: int
    metric: EstimateMetric
    value: Plain
    unit: Literal["crore", "rupees"]
    citation: CitationOut


class DocumentRefOut(BaseModel):
    id: int
    publisher: str
    title: str
    published_on: date | None


class ReportOut(BaseModel):
    id: int
    document: DocumentRefOut
    broker: str
    report_date: date
    rating: ReportRating
    rating_text: str = Field(description="The broker's own word, as typed.")
    rating_citation: CitationOut
    target_price: Plain | None
    horizon_months: int | None
    target_citation: CitationOut | None
    upside: Exact | None = Field(
        description="Percent from the latest close to the target, 2 places."
    )
    stale: bool = Field(description="Dated more than 6 months before today (IST).")
    estimates: list[EstimateOut] = Field(description="By fiscal year, then metric.")
    entered_at: IstDatetime
    changed_at: IstDatetime


class CloseOut(BaseModel):
    day: date
    price: Plain


class RatingCountOut(BaseModel):
    rating: ReportRating
    count: int


class SummaryOut(BaseModel):
    current: int = Field(description="Reports that are not stale.")
    ratings: list[RatingCountOut] = Field(description="Every bucket, buy first.")
    with_target: int
    median_target: Plain | None
    upside: Exact | None = Field(description="Percent from the latest close to the median.")


class ConsensusOut(BaseModel):
    isin: str
    today: date
    current_from: date = Field(description="A report dated before this day is stale.")
    close: CloseOut | None = Field(description="The latest stored daily close. Null with none.")
    reports: list[ReportOut] = Field(description="Newest report date first.")
    summary: SummaryOut


def _citation(figure: register.Figure) -> CitationOut:
    return CitationOut(
        parse_id=figure.citation.parse_id,
        page_number=figure.citation.page_number,
        quote=figure.citation.quote,
        policy=figure.policy,
        start=figure.span.start,
        end=figure.span.end,
    )


def _report_out(report: consensus.ReportView) -> ReportOut:
    by_kind = {figure.kind: figure for figure in report.figures if figure.metric is None}
    target = by_kind.get(ReportFigureKind.TARGET)
    return ReportOut(
        id=report.id,
        document=DocumentRefOut(
            id=report.document.id,
            publisher=report.document.publisher,
            title=report.document.title,
            published_on=report.document.published_on,
        ),
        broker=report.broker,
        report_date=report.report_date,
        rating=report.rating,
        rating_text=report.rating_text,
        rating_citation=_citation(by_kind[ReportFigureKind.RATING]),
        target_price=report.target_price,
        horizon_months=report.horizon_months,
        target_citation=None if target is None else _citation(target),
        upside=report.upside,
        stale=report.stale,
        estimates=[
            EstimateOut(
                fiscal_year=figure.fiscal_year,
                metric=figure.metric,
                value=figure.value,
                unit="rupees" if figure.metric in register.RUPEE_METRICS else "crore",
                citation=_citation(figure),
            )
            for figure in report.figures
            if figure.fiscal_year is not None
            and figure.metric is not None
            and figure.value is not None
        ],
        entered_at=report.entered_at,
        changed_at=report.changed_at,
    )


def _instrument(db: Db, isin: str) -> Instrument:
    found = db.scalars(select(Instrument).where(Instrument.isin == isin)).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No instrument has the ISIN {isin}.")
    return found


_STATUS: dict[type[ReportError], int] = {
    InvalidReportError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    QuoteRefusedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ReportExistsError: status.HTTP_409_CONFLICT,
    ReportNotFoundError: status.HTTP_404_NOT_FOUND,
}


def _refused(error: ReportError) -> HTTPException:
    return HTTPException(_STATUS[type(error)], str(error))


def _consensus(db: Db, instrument: Instrument, now: Now) -> ConsensusOut:
    found = consensus.consensus(db, instrument, now=now)
    summary = found.summary
    return ConsensusOut(
        isin=instrument.isin,
        today=found.today,
        current_from=found.current_from,
        close=None
        if found.close is None
        else CloseOut(day=found.close.day, price=found.close.price),
        reports=[_report_out(report) for report in found.reports],
        summary=SummaryOut(
            current=summary.current,
            ratings=[
                RatingCountOut(rating=rating, count=count)
                for rating, count in summary.ratings.items()
            ],
            with_target=summary.with_target,
            median_target=summary.median_target,
            upside=summary.upside,
        ),
    )


@router.get("", responses=problems(404))
def get_reports(isin: str, db: Db, now: Now) -> ConsensusOut:
    """Every report on the company, newest first, and the consensus of the current ones. It is
    a consensus of Kushagra's uploads only.
    """
    return _consensus(db, _instrument(db, isin), now)


@router.post("", status_code=status.HTTP_201_CREATED, responses=problems(404, 409, 422))
def add_report(isin: str, body: NewReportIn, db: Db, now: Now) -> ConsensusOut:
    """Enter a report of a stored document on the company. Every figure's quote must pass
    quote-check/1 on a page of that document. One report per document and company.
    """
    instrument = _instrument(db, isin)
    try:
        register.add(db, instrument, body.document_id, body.as_entry(), now=now)
    except ReportError as error:
        raise _refused(error) from None
    db.commit()
    return _consensus(db, instrument, now)


@router.put("/{document_id}", responses=problems(404, 422))
def edit_report(isin: str, document_id: int, body: ReportIn, db: Db, now: Now) -> ConsensusOut:
    """Replace a report's values and figures. The same values again change nothing."""
    instrument = _instrument(db, isin)
    try:
        register.edit(db, instrument, document_id, body.as_entry(), now=now)
    except ReportError as error:
        raise _refused(error) from None
    db.commit()
    return _consensus(db, instrument, now)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT, responses=problems(404))
def delete_report(isin: str, document_id: int, db: Db, now: Now) -> Response:
    """Delete a report and its figures. The audit log keeps what it said."""
    instrument = _instrument(db, isin)
    try:
        register.remove(db, instrument, document_id, now=now)
    except ReportError as error:
        raise _refused(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
