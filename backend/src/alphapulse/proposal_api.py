"""What the portfolio proposal on Research → Candidates reads and changes: target weights per
stock for a research run, and the proposal settings.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from alphapulse.candidates import proposal
from alphapulse.candidates.proposal import (
    InvalidProposalSettingsError,
    ProposalSource,
    Shortfall,
    StockWeighting,
    Waiting,
)
from alphapulse.candidates_api import RunRefOut
from alphapulse.http_body import problems
from alphapulse.scoring.allocation import AllocationMode
from alphapulse.scoring.runs import RunNotFoundError
from alphapulse.screen.funnel import Bucket
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, Now

router = APIRouter(prefix="/api/proposal", tags=["proposal"])

ShortText = Annotated[str, StringConstraints(max_length=10)]


class MixTargetOut(BaseModel):
    large: int
    mid: int
    small: int


class ProposalSettingsOut(BaseModel):
    stock_weighting: StockWeighting = Field(
        description="equal: each name in a sector the same; score: in proportion to "
        "exp(company composite)."
    )
    stock_cap: int = Field(description="The most one stock holds, a whole percent.")
    sector_cap: int = Field(
        description="The most one sector holds, a whole percent, applied to the run's weight."
    )
    mix_target: MixTargetOut | None = Field(
        description="Large, mid and small cap percents of the invested part, summing to 100. "
        "Null when off. Shown beside the mix, never enforced."
    )


class MixTargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    large: ShortText
    mid: ShortText
    small: ShortText


class ProposalSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stock_weighting: StockWeighting
    stock_cap: ShortText = Field(description="A whole percent from 1 to 100, as text.")
    sector_cap: ShortText = Field(description="A whole percent from 5 to 100, as text.")
    mix_target: MixTargetIn | None = Field(
        description="Whole percents from 0 to 100 that sum to 100, as text. Null turns it off."
    )


class PortfolioStockOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    composite: Exact | None = Field(
        description="The company score against its sector at the run's moment."
    )
    term: Exact | None = Field(
        description="Score weighting: exp(composite) to 4 places, or the mean of the sector's "
        "terms without a composite. Null under equal weighting."
    )
    bucket: Bucket = Field(description="AMFI's market-cap bucket at the run's moment.")
    weight: Exact = Field(description="Percent of the book, 2 places.")
    capped: bool = Field(description="Held at the stock cap.")
    detail: str | None


class PortfolioSectorOut(BaseModel):
    sector_code: str
    sector_name: str
    run_weight: Exact = Field(description="The run's sector weight, percent, 2 places.")
    weight: Exact = Field(description="What the sector places over its names: its rows' sum.")
    capped: bool = Field(description="Held at the sector cap.")
    stocks: list[PortfolioStockOut] = Field(description="Largest weight first.")


class ShortfallOut(BaseModel):
    shortfall: Shortfall
    sector_code: str | None
    sector_name: str | None
    weight: Exact = Field(description="Percent of the book, 2 places.")
    detail: str


class OutsideOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str
    detail: str


class MixRowOut(BaseModel):
    bucket: Bucket
    weight: Exact = Field(description="Percent of the book, 2 places.")
    share: Exact | None = Field(
        description="Percent of the invested part, 2 places; the rows sum to 100.00. Null "
        "when nothing is invested."
    )
    target: int | None = Field(description="The target mix's percent, when one is set.")
    gap: Exact | None = Field(description="Share less target, in percentage points.")


class WaitingOut(BaseModel):
    item: Waiting
    detail: str


class PortfolioProposalOut(BaseModel):
    run: RunRefOut | None = Field(
        description="The run whose sector weights are split. Null with no run."
    )
    source: ProposalSource
    settings: ProposalSettingsOut = Field(description="The proposal settings in force when read.")
    allocation_mode: AllocationMode = Field(
        description="The allocation mode in force when read, which set the sector weights."
    )
    sectors: list[PortfolioSectorOut] = Field(description="The held sectors with a chosen name.")
    invested: Exact = Field(description="The stock weights' sum, percent, 2 places.")
    unallocated: Exact = Field(
        description="Percent, 2 places. With the stock weights it sums to exactly 100.00."
    )
    shortfalls: list[ShortfallOut] = Field(
        description="The parts of unallocated, each with its reason; they sum to it exactly."
    )
    outside: list[OutsideOut] = Field(
        description="Chosen names in sectors the run gives no weight, so they get none."
    )
    mix: list[MixRowOut] = Field(description="Large, mid and small caps, then any name unlisted.")
    waiting: list[WaitingOut] = Field(description="What waits for holdings, with no rows yet.")
    detail: str | None = Field(description="Why there are no sectors, when there are none.")


def _settings_out(settings: proposal.ProposalSettings) -> ProposalSettingsOut:
    target = settings.mix_target
    return ProposalSettingsOut(
        stock_weighting=settings.stock_weighting,
        stock_cap=settings.stock_cap,
        sector_cap=settings.sector_cap,
        mix_target=None
        if target is None
        else MixTargetOut(large=target.large, mid=target.mid, small=target.small),
    )


def _proposal_out(found: proposal.Proposal) -> PortfolioProposalOut:
    return PortfolioProposalOut(
        run=None if found.run is None else RunRefOut(id=found.run.id, taken_at=found.run.taken_at),
        source=found.source,
        settings=_settings_out(found.settings),
        allocation_mode=found.allocation.mode,
        sectors=[
            PortfolioSectorOut(
                sector_code=sector.sector_code,
                sector_name=sector.sector_name,
                run_weight=sector.run_weight,
                weight=sector.weight,
                capped=sector.capped,
                stocks=[
                    PortfolioStockOut(
                        isin=stock.name.isin,
                        symbol=stock.name.symbol,
                        name=stock.name.name,
                        composite=stock.name.composite,
                        term=stock.term,
                        bucket=stock.name.bucket,
                        weight=stock.weight,
                        capped=stock.capped,
                        detail=stock.detail,
                    )
                    for stock in sector.stocks
                ],
            )
            for sector in found.sectors
        ],
        invested=found.invested,
        unallocated=found.unallocated,
        shortfalls=[
            ShortfallOut(
                shortfall=part.shortfall,
                sector_code=part.sector_code,
                sector_name=part.sector_name,
                weight=part.weight,
                detail=part.detail,
            )
            for part in found.shortfalls
        ],
        outside=[
            OutsideOut(
                isin=item.name.isin,
                symbol=item.name.symbol,
                name=item.name.name,
                sector_code=item.name.sector_code,
                sector_name=item.name.sector_name,
                detail=item.detail,
            )
            for item in found.outside
        ],
        mix=[
            MixRowOut(
                bucket=row.bucket,
                weight=row.weight,
                share=row.share,
                target=row.target,
                gap=row.gap,
            )
            for row in found.mix
        ],
        waiting=[WaitingOut(item=item, detail=detail) for item, detail in proposal.WAITING.items()],
        detail=found.detail,
    )


@router.get("", responses=problems(404))
def get_proposal(
    db: Db,
    run_id: Annotated[int | None, Query(description="A run. The newest when not given.")] = None,
    source: Annotated[
        ProposalSource,
        Query(description="candidates: candidate and watchlist names; shortlist: the run's."),
    ] = ProposalSource.CANDIDATES,
) -> PortfolioProposalOut:
    """Target weights per stock from a run's sector weights, computed when read under the
    allocation and proposal settings in force. A proposal, never an order.
    """
    try:
        found = proposal.proposal(db, run_id, source)
    except RunNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    return _proposal_out(found)


@router.get("/settings")
def get_proposal_settings(db: Db) -> ProposalSettingsOut:
    return _settings_out(proposal.proposal_settings(db))


@router.put("/settings", responses=problems(422))
def set_proposal_settings(body: ProposalSettingsIn, db: Db, now: Now) -> ProposalSettingsOut:
    """Replace the settings every proposal is read under. The same settings again change
    nothing.
    """
    target = body.mix_target
    try:
        settings = proposal.ProposalSettings.parse(
            stock_weighting=body.stock_weighting,
            stock_cap=body.stock_cap,
            sector_cap=body.sector_cap,
            mix_target=None if target is None else (target.large, target.mid, target.small),
        )
    except InvalidProposalSettingsError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    proposal.set_proposal_settings(db, settings, now=now)
    db.commit()
    return _settings_out(settings)
