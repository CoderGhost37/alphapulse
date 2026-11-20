"""Every table, imported here so `Base.metadata` is complete for Alembic and tests."""

from alphapulse.models.documents import DocumentPage, DocumentParse, SourceDocument
from alphapulse.models.extraction import (
    ExtractionProposal,
    ExtractionQuote,
    ExtractionRun,
    ExtractionSector,
)
from alphapulse.models.ledger import (
    CashFlow,
    CorporateAction,
    HoldingSnapshot,
    Lot,
    LotMatch,
    Transaction,
)
from alphapulse.models.macro import (
    MacroObservation,
    MacroPublication,
    MacroSeries,
    MacroSeriesEdition,
)
from alphapulse.models.ops import (
    AmfiHistoryWindow,
    AmfiNavFetch,
    AuditLog,
    JobRun,
    ProviderSession,
    RawArtifact,
    UserSettings,
)
from alphapulse.models.prices import IndexBar, NavSnapshot, PriceBar
from alphapulse.models.reference import (
    Account,
    Instrument,
    MarketCalendarYear,
    MarketDay,
    Scheme,
    UpstoxInstrument,
)
from alphapulse.models.research import (
    AuditorConcern,
    Candidate,
    FundamentalSnapshot,
    PerShareSnapshot,
    ShareholdingSnapshot,
    Thesis,
)
from alphapulse.models.scoring import (
    ResearchRun,
    ResearchRunFactor,
    SectorFactorValue,
    SectorScore,
)
from alphapulse.models.themes import Theme, ThemeEvidence, ThemeSectorExposure
from alphapulse.models.universe import (
    CapList,
    CapListCapture,
    CapListEntry,
    IndexImport,
    IndexMembership,
    InstrumentSector,
    Sector,
    SectorActivitySeries,
)

__all__ = [
    "Account",
    "AmfiHistoryWindow",
    "AmfiNavFetch",
    "AuditLog",
    "AuditorConcern",
    "Candidate",
    "CapList",
    "CapListCapture",
    "CapListEntry",
    "CashFlow",
    "CorporateAction",
    "DocumentPage",
    "DocumentParse",
    "ExtractionProposal",
    "ExtractionQuote",
    "ExtractionRun",
    "ExtractionSector",
    "FundamentalSnapshot",
    "HoldingSnapshot",
    "IndexBar",
    "IndexImport",
    "IndexMembership",
    "Instrument",
    "InstrumentSector",
    "JobRun",
    "Lot",
    "LotMatch",
    "MacroObservation",
    "MacroPublication",
    "MacroSeries",
    "MacroSeriesEdition",
    "MarketCalendarYear",
    "MarketDay",
    "NavSnapshot",
    "PerShareSnapshot",
    "PriceBar",
    "ProviderSession",
    "RawArtifact",
    "ResearchRun",
    "ResearchRunFactor",
    "Scheme",
    "Sector",
    "SectorActivitySeries",
    "SectorFactorValue",
    "SectorScore",
    "ShareholdingSnapshot",
    "SourceDocument",
    "Theme",
    "ThemeEvidence",
    "ThemeSectorExposure",
    "Thesis",
    "Transaction",
    "UpstoxInstrument",
    "UserSettings",
]
