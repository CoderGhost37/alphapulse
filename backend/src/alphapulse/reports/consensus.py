"""The consensus of Kushagra's uploaded reports on one company, computed when read.

A report dated more than 6 months before today (IST) is stale: it is listed but left out of
the summary. Upside is from the latest stored daily close to the target.
"""

import statistics
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import Instrument, PriceBar, ResearchReport, SourceDocument
from alphapulse.models.enums import ReportRating, Timeframe
from alphapulse.reports.register import Figure, stored_figures
from alphapulse.scoring.sector_index import months_before

STALE_MONTHS = 6
UPSIDE_PLACES = Decimal("0.01")


@dataclass(frozen=True)
class Close:
    day: date
    price: Decimal


@dataclass(frozen=True)
class ReportDocument:
    id: int
    publisher: str
    title: str
    published_on: date | None


@dataclass(frozen=True)
class ReportView:
    id: int
    document: ReportDocument
    broker: str
    report_date: date
    rating: ReportRating
    rating_text: str
    target_price: Decimal | None
    horizon_months: int | None
    # Percent from the latest close to the target, 2 places. None without either.
    upside: Decimal | None
    stale: bool
    entered_at: datetime
    changed_at: datetime
    # The rating, the target and the estimates by year, each with its quote.
    figures: list[Figure]


@dataclass(frozen=True)
class Summary:
    """Over current reports only."""

    current: int
    # Every bucket, in ReportRating's order.
    ratings: dict[ReportRating, int]
    with_target: int
    median_target: Decimal | None
    upside: Decimal | None


@dataclass(frozen=True)
class Consensus:
    today: date
    # A report dated before this day is stale.
    current_from: date
    close: Close | None
    # Newest report date first.
    reports: list[ReportView]
    summary: Summary


def latest_close(session: Session, instrument_id: int) -> Close | None:
    row = session.execute(
        select(PriceBar.starts_at, PriceBar.close)
        .where(PriceBar.instrument_id == instrument_id, PriceBar.timeframe == Timeframe.DAY)
        .order_by(PriceBar.starts_at.desc())
        .limit(1)
    ).one_or_none()
    return None if row is None else Close(row.starts_at.astimezone(IST).date(), row.close)


def upside(target: Decimal | None, close: Close | None) -> Decimal | None:
    if target is None or close is None:
        return None
    with localcontext(prec=40):
        return ((target / close.price - 1) * 100).quantize(UPSIDE_PLACES)


def consensus(session: Session, instrument: Instrument, *, now: datetime) -> Consensus:
    today = now.astimezone(IST).date()
    current_from = months_before(today, STALE_MONTHS)
    close = latest_close(session, instrument.id)
    rows = session.execute(
        select(ResearchReport, SourceDocument)
        .join(SourceDocument, SourceDocument.id == ResearchReport.document_id)
        .where(ResearchReport.instrument_id == instrument.id)
        .order_by(ResearchReport.report_date.desc(), ResearchReport.id.desc())
    )
    reports = [
        ReportView(
            id=report.id,
            document=ReportDocument(
                document.id, document.publisher, document.title, document.published_on
            ),
            broker=report.broker,
            report_date=report.report_date,
            rating=report.rating,
            rating_text=report.rating_text,
            target_price=report.target_price,
            horizon_months=report.horizon_months,
            upside=upside(report.target_price, close),
            stale=report.report_date < current_from,
            entered_at=report.entered_at,
            changed_at=report.changed_at,
            figures=stored_figures(session, report.id),
        )
        for report, document in rows
    ]
    current = [report for report in reports if not report.stale]
    targets = [report.target_price for report in current if report.target_price is not None]
    with localcontext(prec=40):
        median = statistics.median(targets) if targets else None
    return Consensus(
        today=today,
        current_from=current_from,
        close=close,
        reports=reports,
        summary=Summary(
            current=len(current),
            ratings={
                rating: sum(report.rating is rating for report in current)
                for rating in ReportRating
            },
            with_target=len(targets),
            median_target=median,
            upside=upside(median, close),
        ),
    )
