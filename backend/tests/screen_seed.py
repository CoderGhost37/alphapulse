"""Research runs, an AMFI list and daily bars for the universe screen tests."""

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.companies.sets import is_financial
from alphapulse.models import (
    CapList,
    CapListCapture,
    CapListEntry,
    PriceBar,
    RawArtifact,
    ResearchRun,
    Sector,
    SectorScore,
)
from alphapulse.models.enums import CapCategory, Source, Timeframe
from alphapulse.universe.sectors import SECTORS

# The AMFI list covers the six months to this day and was captured on 15 Jul 2026.
CAP_PERIOD_END = date(2026, 6, 30)


def weekdays_before(day: date, count: int) -> list[date]:
    found: list[date] = []
    while len(found) < count:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            found.append(day)
    return found[::-1]


def bar(instrument_id: int, day: date, crore: str) -> PriceBar:
    # Close 100, so volume is crore times 10^5.
    return PriceBar(
        instrument_id=instrument_id,
        timeframe=Timeframe.DAY,
        starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
        open=Decimal(100),
        high=Decimal(100),
        low=Decimal(100),
        close=Decimal(100),
        volume=int(Decimal(crore) * 10**5),
    )


def add_cap_list(session: Session, ranks: Mapping[str, int]) -> None:
    """An AMFI list with each ISIN at its rank: 1 to 100 large, 101 to 250 mid, then small."""
    artifact = RawArtifact(
        source=Source.AMFI, name="caps", sha256="0" * 64, content_type="x", size_bytes=0
    )
    cap_list = CapList(sha256="1" * 64, period_end=CAP_PERIOD_END, entries=len(ranks))
    session.add_all([artifact, cap_list])
    session.flush()
    for isin, rank in ranks.items():
        category = (
            CapCategory.LARGE
            if rank <= 100
            else CapCategory.MID
            if rank <= 250
            else CapCategory.SMALL
        )
        session.add(
            CapListEntry(
                list_id=cap_list.id,
                isin=isin,
                rank=rank,
                company_name=isin,
                category=category,
                average_crore=Decimal(1000),
            )
        )
    session.add(
        CapListCapture(
            list_id=cap_list.id,
            raw_artifact_id=artifact.id,
            captured_at=datetime(2026, 7, 15, tzinfo=UTC),
        )
    )
    session.flush()


def add_run(
    session: Session, taken_at: datetime, composites: Mapping[str, tuple[str | None, bool]]
) -> int:
    """A research run with each sector's composite and early flag; a sector not given has
    no composite.
    """
    run = ResearchRun(taken_at=taken_at, method="test", fingerprint=f"{taken_at:%Y%m%d}".zfill(64))
    session.add(run)
    session.flush()
    for code in session.scalars(select(Sector.code)):
        composite, early = composites.get(code, (None, False))
        session.add(
            SectorScore(
                run_id=run.id,
                sector_code=code,
                composite=None if composite is None else Decimal(composite),
                weight_used=Decimal(0) if composite is None else Decimal(1),
                factors_used=0 if composite is None else 1,
                stage_detail="Not staged in this test.",
                early=early,
            )
        )
    session.flush()
    return run.id


def settings_body(**change: Any) -> dict[str, Any]:
    """A whole body for `PUT /api/screen/settings`: the plan's defaults with `change` applied."""
    body: dict[str, Any] = {
        "large_mid_floor": "10",
        "small_floor": "25",
        "negative_ocf_gate": True,
        "negative_ocf_years": "3",
        "leverage_gate": True,
        "leverage_limits": [
            {"sector_code": sector.code, "limit": "4.0"}
            for sector in SECTORS
            if not is_financial(sector.code)
        ],
        "top_k": "5",
    }
    return body | change
