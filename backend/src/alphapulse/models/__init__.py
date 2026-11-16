"""Every table, imported here so `Base.metadata` is complete for Alembic and tests."""

from alphapulse.models.ledger import (
    CashFlow,
    CorporateAction,
    HoldingSnapshot,
    Lot,
    LotMatch,
    Transaction,
)
from alphapulse.models.ops import AuditLog, JobRun, ProviderSession, RawArtifact, UserSettings
from alphapulse.models.prices import NavSnapshot, PriceBar
from alphapulse.models.reference import Account, Instrument, Scheme

__all__ = [
    "Account",
    "AuditLog",
    "CashFlow",
    "CorporateAction",
    "HoldingSnapshot",
    "Instrument",
    "JobRun",
    "Lot",
    "LotMatch",
    "NavSnapshot",
    "PriceBar",
    "ProviderSession",
    "RawArtifact",
    "Scheme",
    "Transaction",
    "UserSettings",
]
