from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from alphapulse.models import (
    MacroObservation,
    MacroSeries,
    RawArtifact,
    SectorActivitySeries,
    Theme,
    ThemeSectorExposure,
)
from alphapulse.models.enums import (
    MacroFrequency,
    Source,
    ThemeDirection,
    ThemeDriver,
    ThemeGeography,
    ThemeHorizon,
    ThemeStage,
    ThemeStatus,
)
from alphapulse.universe.importer import sync_sectors

NOW = datetime(2026, 11, 19, 4, 30, tzinfo=UTC)

THEMES: Mapping[str, tuple[int, Mapping[str, int]]] = {
    "Capex cycle": (2, {"capital_goods": 2, "power": 2, "construction": 1, "metals_mining": 1}),
    "Rural recovery": (1, {"it": -1, "fmcg": 1, "autos": 2, "banks": 1}),
    "Crude spike": (-1, {"oil_gas": 2, "chemicals": 1}),
}
# Growth on a year earlier is 10% for 9 months, then this for the latest 3, so acceleration is
# 0.75 times the difference: 6, 3, 1.5, 0, -1.5 and -3 percentage points.
RECENT_GROWTH: Mapping[str, int] = {
    "capital_goods": 18,
    "autos": 14,
    "fmcg": 12,
    "power": 10,
    "chemicals": 8,
    "textiles": 6,
}


def months(first: date, count: int) -> list[date]:
    index = first.year * 12 + first.month - 1
    return [date((index + n) // 12, (index + n) % 12 + 1, 1) for n in range(count)]


def add_theme(session: Session, title: str, strength: int, exposures: Mapping[str, int]) -> Theme:
    theme = Theme(
        title=title,
        geography=ThemeGeography.INDIA,
        driver=ThemeDriver.GROWTH,
        direction=ThemeDirection.UP,
        horizon=ThemeHorizon.MONTHS_6_TO_18,
        stage=ThemeStage.UNDERWAY,
        strength=strength,
        review_by=date(2027, 2, 19),
        status=ThemeStatus.ACTIVE,
        created_at=NOW - timedelta(days=30),
        reviewed_at=NOW - timedelta(days=30),
    )
    session.add(theme)
    session.flush()
    session.add_all(
        ThemeSectorExposure(
            theme_id=theme.id,
            sector_code=code,
            exposure=exposure,
            reason="Seeded for a test",
            updated_at=NOW,
        )
        for code, exposure in exposures.items()
    )
    session.flush()
    return theme


def add_themes(session: Session) -> dict[str, Theme]:
    sync_sectors(session)
    return {
        title: add_theme(session, title, strength, exposures)
        for title, (strength, exposures) in THEMES.items()
    }


def add_activity_series(
    session: Session, sector_code: str, recent_growth: int, *, latest: date = date(2026, 9, 1)
) -> MacroSeries:
    sync_sectors(session)
    series = MacroSeries(
        source=Source.MOSPI,
        code=f"iip:test:{sector_code}:index",
        name=f"IIP, {sector_code}",
        unit="index",
        frequency=MacroFrequency.MONTHLY,
        geography="IND",
        year_start_month=1,
    )
    artifact = RawArtifact(
        source=Source.MOSPI,
        name=f"GET {sector_code}",
        sha256="0" * 64,
        content_type="application/json",
        size_bytes=0,
    )
    session.add_all([series, artifact])
    session.flush()
    periods = months(date(latest.year - 2, latest.month, 1), 25)[1:]
    levels = dict.fromkeys(periods[:12], Decimal(100))
    levels |= dict.fromkeys(periods[12:21], Decimal(110))
    levels |= dict.fromkeys(periods[21:], Decimal(100 + recent_growth))
    session.add_all(
        MacroObservation(
            series_id=series.id,
            period_start=period,
            known_from=NOW - timedelta(days=30),
            value=value,
            raw_artifact_id=artifact.id,
        )
        for period, value in levels.items()
    )
    session.add(
        SectorActivitySeries(
            sector_code=sector_code, series_id=series.id, reason="Seeded", updated_at=NOW
        )
    )
    session.flush()
    return series


def add_all_activity(session: Session) -> None:
    for code, growth in RECENT_GROWTH.items():
        add_activity_series(session, code, growth)
