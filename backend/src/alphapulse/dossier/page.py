"""The Dossier's Research tab for one company in the Nifty 500 list, read now.

The peer view is the within-sector company score (funnel L4, `companies.scores`) seen from one
company: its value, Z and rank on each metric of its sector's set, the sector's median over the
members with a value, and its composite and rank.
"""

import decimal
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.candidates.decisions import ThesisText
from alphapulse.companies import metrics, scores, sets
from alphapulse.companies.metrics import MetricDirection
from alphapulse.companies.scores import CompanyScore, MetricSpread, SectorCompanies
from alphapulse.dossier import red_flags, valuation
from alphapulse.models import (
    AuditorConcern,
    Candidate,
    Instrument,
    InstrumentSector,
    Sector,
    Thesis,
)
from alphapulse.models.enums import CandidateState
from alphapulse.scoring import sector_index
from alphapulse.universe import caps
from alphapulse.universe.caps import CapState

_PRECISION = 60


class NotInUniverseError(LookupError):
    pass


@dataclass(frozen=True)
class Header:
    instrument_id: int
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str
    cap: CapState
    close: sector_index.Close | None
    # None when research has not started.
    state: CandidateState | None


@dataclass(frozen=True)
class PeerMetric:
    spread: MetricSpread
    # None for a Tier B KPI.
    score: scores.Score | None
    # Over the members with a value, None without one.
    median: Decimal | None
    # 1 the best in the metric's direction, ties sharing a rank. None without a value.
    rank: int | None


@dataclass(frozen=True)
class PeerView:
    sector: SectorCompanies
    # None when the company is not a Nifty 500 member now.
    company: CompanyScore | None
    metrics: tuple[PeerMetric, ...]

    @property
    def ranked(self) -> int:
        return sum(company.composite is not None for company in self.sector.companies)


@dataclass(frozen=True)
class Dossier:
    header: Header
    peers: PeerView
    valuation: valuation.Valuation
    flags: tuple[red_flags.Flag, ...]
    thesis: ThesisText | None
    thesis_updated_at: datetime | None


def _median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    with decimal.localcontext(prec=_PRECISION):
        return (ordered[middle - 1] + ordered[middle]) / 2


def _peer_metric(
    spread: MetricSpread, sector: SectorCompanies, company: CompanyScore | None
) -> PeerMetric:
    if spread.entry.metric is None:
        return PeerMetric(spread, None, None, None)
    raws = [
        found.raw
        for other in sector.companies
        if (found := other.scores[spread.entry.id]).raw is not None
    ]
    score = None if company is None else company.scores[spread.entry.id]
    rank = None
    if score is not None and score.raw is not None:
        value = score.raw
        lower = spread.entry.metric.direction == MetricDirection.LOWER
        rank = 1 + sum(1 for raw in raws if (raw < value if lower else raw > value))
    return PeerMetric(spread, score, _median(raws), rank)


def peer_view(sector: SectorCompanies, instrument_id: int) -> PeerView:
    company = next(
        (found for found in sector.companies if found.instrument_id == instrument_id), None
    )
    return PeerView(
        sector,
        company,
        tuple(_peer_metric(spread, sector, company) for spread in sector.metrics),
    )


def dossier(session: Session, instrument: Instrument, *, now: datetime) -> Dossier:
    found = session.execute(
        select(Sector.code, Sector.name)
        .join(InstrumentSector, InstrumentSector.sector_code == Sector.code)
        .where(InstrumentSector.instrument_id == instrument.id)
    ).one_or_none()
    if found is None:
        raise NotInUniverseError(
            f"{instrument.symbol or instrument.name} is not in the Nifty 500 list."
        )
    sector_code, sector_name = found
    sector = scores.sector_companies(session, sector_code, now)
    (company,) = metrics.companies(session, [instrument.id], now)
    candidate = session.get(Candidate, instrument.id)
    thesis = session.get(Thesis, instrument.id)
    settings = valuation.dossier_settings(session)
    worth = valuation.value(session, company, settings, now)
    header = Header(
        instrument_id=instrument.id,
        isin=instrument.isin,
        symbol=instrument.symbol,
        name=instrument.name,
        sector_code=sector_code,
        sector_name=sector_name,
        cap=caps.cap_classes(session, at=now, isins=[instrument.isin]).state(instrument.isin),
        close=worth.price,
        state=None if candidate is None else candidate.state,
    )
    concern = session.get(AuditorConcern, instrument.id)
    return Dossier(
        header=header,
        peers=peer_view(sector, instrument.id),
        valuation=worth,
        flags=tuple(
            red_flags.flags(red_flags.FlagInputs(company, sets.is_financial(sector_code), concern))
        ),
        thesis=None if thesis is None else ThesisText.stored(thesis),
        thesis_updated_at=None if thesis is None else thesis.updated_at,
    )
