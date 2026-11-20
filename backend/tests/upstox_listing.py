"""NSE equity listings in the stored Upstox catalogue, for tests that need a name on Upstox."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.models import RawArtifact, UpstoxInstrument
from alphapulse.models.enums import Source, UpstoxSegment

# Real listings from Upstox's NSE file of 19 Nov 2026.
GOLDBEES = ("INF204KB17I5", "GOLDBEES", "NIP IND ETF GOLD BEES")
SILVERBEES = ("INF204KC1402", "SILVERBEES", "NIPPONAMC - NETFSILVER")
NIFTYBEES = ("INF204KB14I2", "NIFTYBEES", "NIP IND ETF NIFTY BEES")


def list_on_upstox(
    session: Session,
    isin: str,
    symbol: str,
    name: str | None = None,
    *,
    series: str = "EQ",
    removed_on: date | None = None,
) -> UpstoxInstrument:
    artifact = session.scalars(
        select(RawArtifact).where(RawArtifact.name == "test catalogue")
    ).one_or_none()
    if artifact is None:
        artifact = RawArtifact(
            source=Source.UPSTOX,
            name="test catalogue",
            sha256="c" * 64,
            content_type="application/x-ndjson",
            size_bytes=0,
        )
        session.add(artifact)
        session.flush()
    listing = UpstoxInstrument(
        instrument_key=f"NSE_EQ|{isin}",
        segment=UpstoxSegment.NSE_EQ,
        isin=isin,
        trading_symbol=symbol,
        name=name or symbol,
        series=series,
        security_type="NORMAL",
        first_seen_on=date(2026, 11, 19),
        removed_on=removed_on,
        raw_artifact_id=artifact.id,
    )
    session.add(listing)
    session.flush()
    return listing
