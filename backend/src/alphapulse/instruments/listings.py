"""What an ISIN is on Upstox's NSE equity segment, by the fields Upstox sends.

Upstox marks no listing as an ETF, and gold, silver, equity and debt ETFs look alike: every
fund unit on 19 Nov 2026 had series `EQ` and security type `NORMAL`. Only the ISIN tells them
apart from shares: an Indian ISIN's fourth character is its issuer type, `F` for a mutual fund
and `E` for a company. So a fund unit's asset class always comes from Kushagra.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.models import Instrument, UpstoxInstrument
from alphapulse.models.enums import AssetClass, UpstoxSegment

FUND_UNIT_PREFIX = "INF"
COMPANY_PREFIX = "INE"
# NSE series that trade a company's shares, a REIT's or an InvIT's units: the main board (`EQ`),
# trade for trade (`BE`, `BZ`), the SME boards (`SM`, `ST`), REITs (`RR`) and InvITs (`IV`).
# Company bonds share the `INE` prefix and trade in `N0` to `NZ` and others, so they are left out.
SHARE_SERIES = frozenset({"EQ", "BE", "BZ", "SM", "ST", "RR", "IV"})


def listed(session: Session, isin: str) -> UpstoxInstrument | None:
    """The ISIN's NSE equity listing in Upstox's latest instruments file."""
    return session.scalars(
        select(UpstoxInstrument).where(
            UpstoxInstrument.isin == isin,
            UpstoxInstrument.segment == UpstoxSegment.NSE_EQ,
            UpstoxInstrument.removed_on.is_(None),
        )
    ).one_or_none()


def is_fund_unit(isin: str) -> bool:
    return isin.startswith(FUND_UNIT_PREFIX)


def is_share(listing: UpstoxInstrument) -> bool:
    return (
        listing.isin is not None
        and listing.isin.startswith(COMPANY_PREFIX)
        and listing.series in SHARE_SERIES
    )


def by_isin(session: Session, isin: str) -> Instrument | None:
    return session.scalars(select(Instrument).where(Instrument.isin == isin)).one_or_none()


def from_listing(
    session: Session, isin: str, listing: UpstoxInstrument, asset_class: AssetClass
) -> Instrument:
    """A new instrument for the ISIN, named as Upstox lists it."""
    instrument = Instrument(
        isin=isin,
        symbol=listing.trading_symbol,
        name=listing.name,
        asset_class=asset_class,
    )
    session.add(instrument)
    session.flush()
    return instrument
