"""Entering, correcting and deleting research reports, the only writer of `research_report` and
`report_figure`. Each write runs in the caller's transaction, is audited with before and after,
and writes nothing when the values are the ones already stored.

Every figure (the rating, the target and each estimate) needs a quote that passes the quote check
on a stored page of the report's own document. One that fails refuses the whole report.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.db import CRORE_PRECISION, CRORE_SCALE
from alphapulse.documents import library, quote_check
from alphapulse.models import AuditLog, Instrument, ReportFigure, ResearchReport, SourceDocument
from alphapulse.models.enums import EstimateMetric, ReportFigureKind, ReportRating

BROKER_LENGTH = 200
RATING_TEXT_LENGTH = 100
HORIZON_MONTHS = (1, 60)
FISCAL_YEARS = (2000, 2099)
# Places and whole digits of `db.Price` (Numeric(20, 8)) and `db.Crore`.
PRICE_PLACES, PRICE_DIGITS = 8, 12
CRORE_PLACES, CRORE_DIGITS = CRORE_SCALE, CRORE_PRECISION - CRORE_SCALE

Rating = ReportRating
Kind = ReportFigureKind
Metric = EstimateMetric

# The bucket each word is read as when Kushagra does not choose one. A relative word is read by
# its place on the three-step scale most brokers use it on, with outperform or overweight at
# the top and underperform or underweight at the bottom (decided for Kushagra, 23 Nov 2026).
# At a broker with a step beyond it, such as CLSA's high-conviction outperform, he chooses the
# bucket on that report.
RATING_WORDS: Mapping[str, ReportRating] = {
    "buy": Rating.BUY,
    "strong buy": Rating.BUY,
    "conviction buy": Rating.BUY,
    "outperform": Rating.BUY,
    "overweight": Rating.BUY,
    "add": Rating.ADD,
    "accumulate": Rating.ADD,
    "hold": Rating.HOLD,
    "neutral": Rating.HOLD,
    "market perform": Rating.HOLD,
    "sector perform": Rating.HOLD,
    "equal weight": Rating.HOLD,
    "equalweight": Rating.HOLD,
    "in line": Rating.HOLD,
    "reduce": Rating.REDUCE,
    "sell": Rating.SELL,
    "strong sell": Rating.SELL,
    "underperform": Rating.SELL,
    "underweight": Rating.SELL,
    "not rated": Rating.NOT_RATED,
    "nr": Rating.NOT_RATED,
    "unrated": Rating.NOT_RATED,
    "under review": Rating.NOT_RATED,
    "rating under review": Rating.NOT_RATED,
}
RATING_NAMES: Mapping[ReportRating, str] = {
    Rating.BUY: "buy",
    Rating.ADD: "add or accumulate",
    Rating.HOLD: "hold or neutral",
    Rating.REDUCE: "reduce",
    Rating.SELL: "sell",
    Rating.NOT_RATED: "not rated",
}
METRIC_NAMES: Mapping[EstimateMetric, str] = {
    Metric.REVENUE: "revenue",
    Metric.EBITDA: "EBITDA",
    Metric.PAT: "PAT",
    Metric.EPS: "EPS",
}
# The unit follows the metric: EPS is rupees per share, the others crore.
RUPEE_METRICS = frozenset({Metric.EPS})


class ReportError(ValueError):
    """A change refused, with a message for Kushagra."""


class InvalidReportError(ReportError):
    pass


class ReportExistsError(ReportError):
    pass


class ReportNotFoundError(ReportError):
    pass


class QuoteRefusedError(ReportError):
    """A figure's quote did not pass the quote check, or cites a page it may not."""

    def __init__(self, message: str, reason: quote_check.Reason | None) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Citation:
    """A quote on one physical page of one parse."""

    parse_id: int
    page_number: int
    quote: str


@dataclass(frozen=True)
class Target:
    price: Decimal
    horizon_months: int | None
    citation: Citation


@dataclass(frozen=True)
class Estimate:
    fiscal_year: int
    metric: EstimateMetric
    value: Decimal
    citation: Citation


@dataclass(frozen=True)
class Entry:
    """A report as Kushagra enters it. `rating` None maps the broker's word to its bucket."""

    broker: str
    report_date: date
    rating_text: str
    rating: ReportRating | None
    rating_citation: Citation
    target: Target | None
    estimates: tuple[Estimate, ...]


@dataclass(frozen=True)
class Figure:
    """A figure as stored: its value, if it is an estimate, and where its quote was found."""

    kind: ReportFigureKind
    fiscal_year: int | None
    metric: EstimateMetric | None
    value: Decimal | None
    citation: Citation
    span: quote_check.Span
    policy: str = quote_check.POLICY


def rating_of(word: str) -> ReportRating | None:
    """The bucket of a broker's rating word in any case, spacing or hyphenation."""
    return RATING_WORDS.get(" ".join(re.sub(r"[-_]", " ", word.casefold()).split()).rstrip("."))


def fiscal_label(year: int) -> str:
    return f"FY{year % 100:02d}"


def figure_label(kind: ReportFigureKind, year: int | None, metric: EstimateMetric | None) -> str:
    if year is not None and metric is not None:
        return f"{fiscal_label(year)} {METRIC_NAMES[metric]}"
    return "the target price" if kind is Kind.TARGET else "the rating"


def figure_order(figure: Figure) -> tuple[int, int, int]:
    metrics = list(Metric)
    return (
        list(Kind).index(figure.kind),
        figure.fiscal_year or 0,
        -1 if figure.metric is None else metrics.index(figure.metric),
    )


def add(
    session: Session, instrument: Instrument, document_id: int, entry: Entry, *, now: datetime
) -> ResearchReport:
    """Enter a report of `document_id` on `instrument`. One report per document and company."""
    if session.get(SourceDocument, document_id) is None:
        raise InvalidReportError(f"No stored document has the id {document_id}.")
    taken = ReportExistsError(
        f"This document already has a report on {_name(instrument)}. Edit that one instead."
    )
    if _stored(session, instrument, document_id) is not None:
        raise taken
    columns = _columns(entry, now)
    figures = _checked(session, document_id, entry)
    report = ResearchReport(
        document_id=document_id,
        instrument_id=instrument.id,
        entered_at=now,
        changed_at=now,
        **columns,
    )
    try:
        # A second add of the same report that raced past the check above.
        with session.begin_nested():
            session.add(report)
    except IntegrityError:
        raise taken from None
    session.add_all(_rows(report.id, figures))
    session.flush()
    after = _snapshot(instrument, document_id, columns, figures)
    _audit(session, now, "add_research_report", report.id, None, after)
    return report


def edit(
    session: Session, instrument: Instrument, document_id: int, entry: Entry, *, now: datetime
) -> bool:
    """Replace a report's values and figures. False when they are the ones already stored."""
    report = _found(session, instrument, document_id)
    columns = _columns(entry, now)
    figures = _checked(session, document_id, entry)
    before = _stored_snapshot(session, instrument, report)
    after = _snapshot(instrument, document_id, columns, figures)
    if after == before:
        return False
    for name, value in columns.items():
        setattr(report, name, value)
    report.changed_at = now
    session.execute(delete(ReportFigure).where(ReportFigure.report_id == report.id))
    session.add_all(_rows(report.id, figures))
    session.flush()
    _audit(session, now, "edit_research_report", report.id, before, after)
    return True


def remove(session: Session, instrument: Instrument, document_id: int, *, now: datetime) -> None:
    report = _found(session, instrument, document_id)
    before = _stored_snapshot(session, instrument, report)
    session.execute(delete(ReportFigure).where(ReportFigure.report_id == report.id))
    session.delete(report)
    session.flush()
    _audit(session, now, "delete_research_report", report.id, before, None)


def stored_figures(session: Session, report_id: int) -> list[Figure]:
    rows = session.scalars(select(ReportFigure).where(ReportFigure.report_id == report_id))
    figures = [
        Figure(
            kind=row.kind,
            fiscal_year=row.fiscal_year,
            metric=row.metric,
            value=row.crore if row.crore is not None else row.rupees,
            citation=Citation(row.parse_id, row.page_number, row.quote),
            span=quote_check.Span(row.match_start, row.match_end),
            policy=row.policy,
        )
        for row in rows
    ]
    return sorted(figures, key=figure_order)


def _name(instrument: Instrument) -> str:
    return instrument.symbol or instrument.isin


def _stored(session: Session, instrument: Instrument, document_id: int) -> ResearchReport | None:
    return session.scalars(
        select(ResearchReport)
        .where(
            ResearchReport.instrument_id == instrument.id,
            ResearchReport.document_id == document_id,
        )
        .with_for_update()
    ).one_or_none()


def _found(session: Session, instrument: Instrument, document_id: int) -> ResearchReport:
    report = _stored(session, instrument, document_id)
    if report is None:
        raise ReportNotFoundError(f"Document {document_id} has no report on {_name(instrument)}.")
    return report


def _text(value: str, what: str, length: int) -> str:
    text = value.strip()
    if not text:
        raise InvalidReportError(f"Type {what}.")
    if len(text) > length:
        raise InvalidReportError(f"Keep {what} to {length} characters.")
    if any(not character.isprintable() for character in text):
        raise InvalidReportError(f"Type {what} on one line, without control characters.")
    return text


def _fits(value: Decimal, places: int, digits: int) -> bool:
    if not value.is_finite():
        return False
    whole, _, fraction = format(abs(value), "f").partition(".")
    return len(fraction.rstrip("0")) <= places and len(whole.lstrip("0")) <= digits


def _columns(entry: Entry, now: datetime) -> dict[str, Any]:
    broker = _text(entry.broker, "the broker", BROKER_LENGTH)
    word = _text(entry.rating_text, "the broker's rating word", RATING_TEXT_LENGTH)
    rating = entry.rating or rating_of(word)
    if rating is None:
        raise InvalidReportError(
            f"Choose the bucket “{word}” means at {broker}: buy, add, hold, reduce, sell or not "
            "rated. Only the common rating words are mapped for you."
        )
    if entry.report_date > now.astimezone(IST).date():
        raise InvalidReportError("The report date is after today in India.")
    target = entry.target
    if target is not None:
        if target.price <= 0 or not _fits(target.price, PRICE_PLACES, PRICE_DIGITS):
            raise InvalidReportError(
                f"A target price is above ₹0 with at most {PRICE_PLACES} decimal places."
            )
        low, high = HORIZON_MONTHS
        if target.horizon_months is not None and not low <= target.horizon_months <= high:
            raise InvalidReportError(f"A horizon is {low} to {high} months.")
    seen: set[tuple[int, EstimateMetric]] = set()
    for estimate in entry.estimates:
        label = figure_label(Kind.ESTIMATE, estimate.fiscal_year, estimate.metric)
        first, last = FISCAL_YEARS
        if not first <= estimate.fiscal_year <= last:
            raise InvalidReportError(f"A fiscal year ends in {first} to {last}.")
        if (estimate.fiscal_year, estimate.metric) in seen:
            raise InvalidReportError(f"{label} is entered twice. Keep one.")
        seen.add((estimate.fiscal_year, estimate.metric))
        places, digits = (
            (PRICE_PLACES, PRICE_DIGITS)
            if estimate.metric in RUPEE_METRICS
            else (CRORE_PLACES, CRORE_DIGITS)
        )
        if not _fits(estimate.value, places, digits):
            raise InvalidReportError(
                f"{label} has more than {places} decimal places or {digits} whole digits."
            )
    return {
        "broker": broker,
        "report_date": entry.report_date,
        "rating": rating,
        "rating_text": word,
        "target_price": None if target is None else target.price,
        "horizon_months": None if target is None else target.horizon_months,
    }


def _checked(session: Session, document_id: int, entry: Entry) -> list[Figure]:
    wanted: list[tuple[Kind, int | None, Metric | None, Decimal | None, Citation]] = [
        (Kind.RATING, None, None, None, entry.rating_citation)
    ]
    if entry.target is not None:
        wanted.append((Kind.TARGET, None, None, None, entry.target.citation))
    wanted += [
        (Kind.ESTIMATE, estimate.fiscal_year, estimate.metric, estimate.value, estimate.citation)
        for estimate in entry.estimates
    ]
    figures = [
        Figure(
            kind,
            year,
            metric,
            value,
            citation,
            _verified(session, document_id, figure_label(kind, year, metric), citation),
        )
        for kind, year, metric, value, citation in wanted
    ]
    return sorted(figures, key=figure_order)


def _verified(
    session: Session, document_id: int, label: str, citation: Citation
) -> quote_check.Span:
    page = library.page(session, citation.parse_id, citation.page_number)
    if page is None:
        raise QuoteRefusedError(
            f"The quote for {label} cites page {citation.page_number} of parse "
            f"{citation.parse_id}, which is not stored.",
            reason=None,
        )
    if page.document_id != document_id:
        raise QuoteRefusedError(
            f"The quote for {label} is on a page of another document. A report's quotes are on "
            "its own document.",
            reason=None,
        )
    result = quote_check.check(page.text, citation.quote)
    match result:
        case quote_check.Found(span=span):
            return span
        case quote_check.NotVerified(reason=reason):
            raise QuoteRefusedError(
                f"The quote for {label} was not verified on page {citation.page_number}. "
                f"{quote_check.message(result)}",
                reason=reason,
            )


def _rows(report_id: int, figures: list[Figure]) -> list[ReportFigure]:
    return [
        ReportFigure(
            report_id=report_id,
            kind=figure.kind,
            fiscal_year=figure.fiscal_year,
            metric=figure.metric,
            crore=None if figure.metric in RUPEE_METRICS else figure.value,
            rupees=figure.value if figure.metric in RUPEE_METRICS else None,
            parse_id=figure.citation.parse_id,
            page_number=figure.citation.page_number,
            quote=figure.citation.quote,
            policy=figure.policy,
            match_start=figure.span.start,
            match_end=figure.span.end,
        )
        for figure in figures
    ]


def plain(value: Decimal) -> str:
    """The value without trailing zeros, so 12.50 as typed and 12.5000 as stored compare equal."""
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _number(value: Decimal | None) -> str | None:
    return None if value is None else plain(value)


def _snapshot(
    instrument: Instrument, document_id: int, columns: Mapping[str, Any], figures: list[Figure]
) -> dict[str, Any]:
    return {
        "isin": instrument.isin,
        "document_id": document_id,
        "broker": columns["broker"],
        "report_date": columns["report_date"].isoformat(),
        "rating": str(columns["rating"]),
        "rating_text": columns["rating_text"],
        "target_price": _number(columns["target_price"]),
        "horizon_months": columns["horizon_months"],
        "figures": [
            {
                "kind": str(figure.kind),
                "fiscal_year": figure.fiscal_year,
                "metric": None if figure.metric is None else str(figure.metric),
                "value": _number(figure.value),
                "parse_id": figure.citation.parse_id,
                "page_number": figure.citation.page_number,
                "quote": figure.citation.quote,
                "policy": figure.policy,
                "match_start": figure.span.start,
                "match_end": figure.span.end,
            }
            for figure in figures
        ],
    }


def _stored_snapshot(
    session: Session, instrument: Instrument, report: ResearchReport
) -> dict[str, Any]:
    columns = {
        "broker": report.broker,
        "report_date": report.report_date,
        "rating": report.rating,
        "rating_text": report.rating_text,
        "target_price": report.target_price,
        "horizon_months": report.horizon_months,
    }
    figures = stored_figures(session, report.id)
    return _snapshot(instrument, report.document_id, columns, figures)


def _audit(
    session: Session,
    now: datetime,
    action: str,
    report_id: int,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="research_report",
            entity_id=str(report_id),
            before=before,
            after=after,
        )
    )
