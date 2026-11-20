"""What the Dossier reads and changes: one company's Research tab, and the reverse DCF
settings.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from alphapulse.candidates_api import ThesisOut
from alphapulse.companies.metrics import MetricDirection, MetricUnit
from alphapulse.companies.sets import NOT_AVAILABLE, MetricTier
from alphapulse.dossier import page, valuation
from alphapulse.dossier.red_flags import FlagStatus
from alphapulse.http_body import problems
from alphapulse.models import Instrument
from alphapulse.models.enums import CandidateState, FactorRunStatus, StatementBasis
from alphapulse.screen.funnel import Bucket
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.universe.caps import Listed

router = APIRouter(prefix="/api/dossier", tags=["dossier"])

PercentText = Annotated[str, StringConstraints(max_length=10)]


class CloseOut(BaseModel):
    day: date = Field(description="The IST session the close is from.")
    close: Exact = Field(description="Rupees, adjusted by Upstox for bonuses and splits.")


class EpsOut(BaseModel):
    year: date = Field(description="The first day of the month the year ends in.")
    rupees: Exact = Field(description="Basic EPS on the share basis of the newest year.")


class PeerMetricOut(BaseModel):
    id: str
    label: str
    tier: MetricTier
    weight: Exact
    unit: MetricUnit | None = Field(description="Null for a Tier B KPI.")
    direction: MetricDirection | None = Field(description="Null for a Tier B KPI.")
    formula: str | None
    stand_in: str | None = Field(description="The usual measure this one stands in for.")
    not_available: str | None = Field(description="Why a Tier B KPI has no values yet.")
    value: Exact | None = Field(description="The company's value, 4 places.")
    z: Exact | None = Field(description="Within the sector, signed so that higher is better.")
    reason: str | None = Field(description="Why the value or its Z is missing.")
    note: str | None = Field(description="How the value was adjusted.")
    median: Exact | None = Field(description="The sector's median over members with a value.")
    rank: int | None = Field(description="1 the best in the metric's direction, ties shared.")
    with_value: int = Field(description="Members of the sector with a value.")
    z_status: FactorRunStatus | None = Field(description="Null for a Tier B KPI.")


class PeerViewOut(BaseModel):
    as_of: IstDatetime
    set_file: str = Field(description="The metric set file the sector uses.")
    member: bool = Field(description="A Nifty 500 member in its sector now.")
    members: int = Field(description="Nifty 500 members of the sector now.")
    composite: Exact | None
    partial: bool
    rank: int | None = Field(description="By composite, 1 the highest.")
    ranked: int = Field(description="Members of the sector with a composite.")
    metrics: list[PeerMetricOut]


class StandingOut(BaseModel):
    median: Exact = Field(description="Of the month ends, 4 places.")
    percentile: Exact = Field(description="Percent of the month ends at or below now.")
    months: int


class ValuationMonthOut(BaseModel):
    month_end: date
    close: Exact
    close_day: date
    eps: EpsOut
    pe: Exact | None = Field(description="Null when EPS is not positive.")
    earnings_yield: Exact = Field(description="Percent, 4 places.")


class ReverseDcfOut(BaseModel):
    discount_rate: Exact = Field(description="Percent a year.")
    terminal_growth: Exact = Field(description="Percent a year.")
    years: int
    growth: Exact | None = Field(
        description="The EPS growth a year the price assumes, percent to 2 places."
    )
    missing: str | None = Field(description="Why there is no reverse DCF.")


class DossierValuationOut(BaseModel):
    basis: StatementBasis | None
    eps: EpsOut | None = Field(description="The newest yearly basic EPS known today.")
    pe: Exact | None
    earnings_yield: Exact | None = Field(description="Percent, 4 places.")
    missing: str | None = Field(description="Why there is no current value.")
    history: list[ValuationMonthOut] = Field(description="Month ends, oldest first.")
    history_missing: str | None = Field(description="Why there is no history.")
    note: str | None = Field(description="The bonuses and splits the history's EPS reflects.")
    pe_standing: StandingOut | None
    earnings_yield_standing: StandingOut | None
    reverse_dcf: ReverseDcfOut


class RedFlagOut(BaseModel):
    id: str
    label: str
    rule: str = Field(description="The rule in words, with its threshold.")
    stand_in: str | None = Field(description="The usual measure this rule stands in for.")
    status: FlagStatus
    detail: str = Field(description="The numbers that decided it, or why it cannot be judged.")


class DossierOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str
    bucket: Bucket = Field(description="From the AMFI list in use now.")
    amfi_rank: int | None
    close: CloseOut | None = Field(description="The latest stored close.")
    state: CandidateState | None = Field(description="Null when research has not started.")
    peers: PeerViewOut
    valuation: DossierValuationOut
    red_flags: list[RedFlagOut]
    thesis: ThesisOut | None
    thesis_updated_at: IstDatetime | None


class DossierSettingsOut(BaseModel):
    discount_rate: Exact = Field(description="Percent a year, 2 places.")
    terminal_growth: Exact = Field(description="Percent a year, 2 places.")


class DossierSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    discount_rate: PercentText = Field(description="A percent from 1 to 30, at most 2 places.")
    terminal_growth: PercentText = Field(
        description="A percent from 0 to 10, at most 2 places, below the discount rate."
    )


def _settings_out(settings: valuation.DcfSettings) -> DossierSettingsOut:
    return DossierSettingsOut(
        discount_rate=settings.discount_rate, terminal_growth=settings.terminal_growth
    )


def _eps_out(eps: valuation.Eps | None) -> EpsOut | None:
    return None if eps is None else EpsOut(year=eps.year, rupees=eps.rupees)


def _standing_out(found: valuation.Standing | None) -> StandingOut | None:
    if found is None:
        return None
    return StandingOut(median=found.median, percentile=found.percentile, months=found.months)


def _peers_out(peers: page.PeerView) -> PeerViewOut:
    company = peers.company
    return PeerViewOut(
        as_of=peers.sector.at,
        set_file=peers.sector.metric_set.file,
        member=company is not None,
        members=len(peers.sector.companies),
        composite=None if company is None else company.composite,
        partial=company is not None and company.partial,
        rank=None if company is None else company.rank,
        ranked=peers.ranked,
        metrics=[
            PeerMetricOut(
                id=found.spread.entry.id,
                label=found.spread.entry.label,
                tier=found.spread.entry.tier,
                weight=found.spread.entry.weight,
                unit=metric.unit if metric else None,
                direction=metric.direction if metric else None,
                formula=metric.formula if metric else None,
                stand_in=metric.stand_in if metric else None,
                not_available=None if metric else NOT_AVAILABLE,
                value=None if found.score is None else found.score.raw,
                z=None if found.score is None else found.score.z,
                reason=None if found.score is None else found.score.reason,
                note=None if found.score is None else found.score.note,
                median=found.median,
                rank=found.rank,
                with_value=found.spread.with_value,
                z_status=found.spread.spread.status if found.spread.spread else None,
            )
            for found in peers.metrics
            for metric in [found.spread.entry.metric]
        ],
    )


def _valuation_out(found: valuation.Valuation) -> DossierValuationOut:
    dcf = found.reverse_dcf
    return DossierValuationOut(
        basis=found.basis,
        eps=_eps_out(found.eps),
        pe=found.pe,
        earnings_yield=found.earnings_yield,
        missing=found.missing,
        history=[
            ValuationMonthOut(
                month_end=month.month_end,
                close=month.close,
                close_day=month.close_day,
                eps=EpsOut(year=month.eps.year, rupees=month.eps.rupees),
                pe=month.pe,
                earnings_yield=month.earnings_yield,
            )
            for month in found.history
        ],
        history_missing=found.history_missing,
        note=found.note,
        pe_standing=_standing_out(found.pe_standing),
        earnings_yield_standing=_standing_out(found.earnings_yield_standing),
        reverse_dcf=ReverseDcfOut(
            discount_rate=dcf.settings.discount_rate,
            terminal_growth=dcf.settings.terminal_growth,
            years=dcf.years,
            growth=dcf.growth,
            missing=dcf.missing,
        ),
    )


@router.get("/settings")
def get_settings(db: Db) -> DossierSettingsOut:
    return _settings_out(valuation.dossier_settings(db))


@router.put("/settings", responses=problems(422))
def set_settings(body: DossierSettingsIn, db: Db, now: Now) -> DossierSettingsOut:
    """Replace the reverse DCF's discount rate and terminal growth. The same settings again
    change nothing.
    """
    try:
        settings = valuation.DcfSettings.parse(
            discount_rate=body.discount_rate, terminal_growth=body.terminal_growth
        )
    except valuation.InvalidDossierSettingsError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    valuation.set_dossier_settings(db, settings, now=now)
    db.commit()
    return _settings_out(settings)


@router.get("/{isin}", responses=problems(404))
def get_dossier(isin: str, db: Db, now: Now) -> DossierOut:
    """One company's Research tab, read now: its peer view within its sector, its P/E and
    earnings yield against its own history with a reverse DCF, its red flags and its thesis.
    """
    instrument = db.scalars(select(Instrument).where(Instrument.isin == isin)).one_or_none()
    if instrument is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No instrument has the ISIN {isin}.")
    try:
        found = page.dossier(db, instrument, now=now)
    except page.NotInUniverseError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    header, cap = found.header, found.header.cap
    return DossierOut(
        isin=header.isin,
        symbol=header.symbol,
        name=header.name,
        sector_code=header.sector_code,
        sector_name=header.sector_name,
        bucket=Bucket(cap.category.value) if isinstance(cap, Listed) else Bucket(cap.value),
        amfi_rank=cap.rank if isinstance(cap, Listed) else None,
        close=None
        if header.close is None
        else CloseOut(day=header.close.day, close=header.close.close),
        state=header.state,
        peers=_peers_out(found.peers),
        valuation=_valuation_out(found.valuation),
        red_flags=[
            RedFlagOut(
                id=flag.rule.id,
                label=flag.rule.label,
                rule=flag.rule.rule,
                stand_in=flag.rule.stand_in,
                status=flag.reading.status,
                detail=flag.reading.detail,
            )
            for flag in found.flags
        ],
        thesis=None if found.thesis is None else ThesisOut(**found.thesis.as_json()),
        thesis_updated_at=found.thesis_updated_at,
    )
