"""Gold and silver ETFs Kushagra tracks, so the daily bars job fetches them.

Tracking takes a fund unit listed on Upstox and the asset class Kushagra gives it, gold or
silver, which is never guessed (see `listings`). It makes the instrument if there is none.
Untracking keeps the instrument, its class and its bars; the job stops fetching it unless it is
watched. Each change runs in the caller's transaction and is audited under the entity type
`instrument` with before and after. The same class again changes nothing.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from alphapulse.instruments import listings
from alphapulse.models import AuditLog, Instrument
from alphapulse.models.enums import AssetClass

TRACKABLE = (AssetClass.GOLD, AssetClass.SILVER)


class TrackRefusedError(ValueError):
    pass


class NotListedError(LookupError):
    pass


class NotTrackedError(LookupError):
    pass


def _json(instrument: Instrument) -> dict[str, Any]:
    return {"tracked": instrument.tracked_at is not None, "asset_class": instrument.asset_class}


def _audit(
    session: Session,
    instrument: Instrument,
    action: str,
    before: Mapping[str, Any] | None,
    now: datetime,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="instrument",
            entity_id=instrument.isin,
            before=None if before is None else dict(before),
            after=_json(instrument),
        )
    )


def track(session: Session, isin: str, asset_class: AssetClass, *, now: datetime) -> bool:
    """Track a listed fund unit as a gold or silver ETF. Returns whether anything changed."""
    if asset_class not in TRACKABLE:
        raise TrackRefusedError(
            f"Only gold and silver ETFs are tracked; {asset_class.value} is neither."
        )
    listing = listings.listed(session, isin)
    if listing is None:
        raise NotListedError(
            f"{isin} is not in Upstox's latest instruments file, so its bars cannot be fetched."
        )
    if not listings.is_fund_unit(isin):
        raise TrackRefusedError(
            f"{listing.trading_symbol} is not a fund unit: its ISIN does not start with "
            f"{listings.FUND_UNIT_PREFIX}, so it is not an ETF."
        )
    instrument = listings.by_isin(session, isin)
    if instrument is None:
        instrument = listings.from_listing(session, isin, listing, asset_class)
        before = None
    elif instrument.tracked_at is not None and instrument.asset_class == asset_class:
        return False
    else:
        before = _json(instrument)
    instrument.asset_class = asset_class
    instrument.tracked_at = instrument.tracked_at or now
    _audit(session, instrument, "instrument_track", before, now)
    session.flush()
    return True


def untrack(session: Session, isin: str, *, now: datetime) -> Instrument:
    """Stop tracking an ETF. Its class and bars stay."""
    instrument = listings.by_isin(session, isin)
    if instrument is None or instrument.tracked_at is None:
        raise NotTrackedError(f"{isin} is not a tracked ETF.")
    before = _json(instrument)
    instrument.tracked_at = None
    _audit(session, instrument, "instrument_untrack", before, now)
    session.flush()
    return instrument
