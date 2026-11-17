"""Every table, imported here so `Base.metadata` is complete for Alembic and tests."""

from alphapulse.models.ledger import (
    CashFlow,
    CorporateAction,
    HoldingSnapshot,
    Lot,
    LotMatch,
    Transaction,
)
from alphapulse.models.macro import MacroObservation, MacroSeries
from alphapulse.models.ops import (
    AmfiHistoryWindow,
    AmfiNavFetch,
    AuditLog,
    JobRun,
    ProviderSession,
    RawArtifact,
    UserSettings,
)
from alphapulse.models.prices import NavSnapshot, PriceBar
from alphapulse.models.reference import (
    Account,
    Instrument,
    MarketCalendarYear,
    MarketDay,
    Scheme,
)

__all__ = [
    "Account",
    "AmfiHistoryWindow",
    "AmfiNavFetch",
    "AuditLog",
    "CashFlow",
    "CorporateAction",
    "HoldingSnapshot",
    "Instrument",
    "JobRun",
    "Lot",
    "LotMatch",
    "MacroObservation",
    "MacroSeries",
    "MarketCalendarYear",
    "MarketDay",
    "NavSnapshot",
    "PriceBar",
    "ProviderSession",
    "RawArtifact",
    "Scheme",
    "Transaction",
    "UserSettings",
]
