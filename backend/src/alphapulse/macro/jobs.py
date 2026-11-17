"""The macro jobs, one per source, so one source failing leaves the others' runs untouched."""

from collections import defaultdict
from datetime import date

import httpx2
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.macro import catalogue, parse
from alphapulse.macro.catalogue import SeriesSpec
from alphapulse.macro.http import (
    Download,
    fetch_fred,
    fetch_imf,
    fetch_mospi_iip,
    fetch_world_bank,
    macro_client,
)
from alphapulse.macro.store import upsert_series, write_points
from alphapulse.models import MacroObservation, MacroSeries
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings


def _keep(context: JobContext, store: RawStore, source: Source, download: Download) -> int:
    return store.put(
        context.session,
        source=source,
        name=download.url,
        content=download.content,
        content_type=download.content_type,
        fetched_at=context.started_at,
    ).id


def _write(
    context: JobContext, spec: SeriesSpec, points: list[parse.Point], artifact_id: int
) -> int:
    series_id = upsert_series(context.session, spec)
    return write_points(
        context.session,
        series_id,
        points,
        known_from=context.started_at,
        artifact_id=artifact_id,
    )


def ingest_world_bank(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
    rows = 0
    for indicator, spec in catalogue.world_bank_series():
        download = fetch_world_bank(client, indicator.code, spec.geography)
        artifact_id = _keep(context, store, Source.WORLD_BANK, download)
        rows += _write(context, spec, parse.world_bank(download.content), artifact_id)
    return rows


def ingest_imf(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
    rows = 0
    for indicator in catalogue.IMF_INDICATORS:
        download = fetch_imf(client, indicator.code)
        artifact_id = _keep(context, store, Source.IMF, download)
        for country, spec in catalogue.imf_series(indicator):
            points = parse.imf(download.content, indicator.code, country)
            rows += _write(context, spec, points, artifact_id)
    return rows


def _iip_years(session: Session, today: date) -> range:
    """Every year on the first run, then this year and last, which covers MOSPI's revisions."""
    latest = session.scalar(
        select(func.max(MacroObservation.period_start))
        .join(MacroSeries)
        .where(MacroSeries.source == Source.MOSPI)
    )
    first = catalogue.IIP_FIRST_YEAR if latest is None else today.year - 1
    return range(first, today.year + 1)


def ingest_mospi_iip(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
    base_year = catalogue.IIP_BASE_YEAR
    rows = 0
    for year in _iip_years(context.session, context.started_at.astimezone(IST).date()):
        page, total_pages = 1, 1
        while page <= total_pages:
            download = fetch_mospi_iip(client, base_year, year, page)
            artifact_id = _keep(context, store, Source.MOSPI, download)
            parsed = parse.mospi_iip(download.content)
            total_pages = parsed.total_pages
            by_series: dict[SeriesSpec, list[parse.Point]] = defaultdict(list)
            for row in parsed.rows:
                for measure, value in (("index", row.index), ("growth", row.growth_rate)):
                    if value is None:
                        continue
                    spec = catalogue.iip_series(
                        row.base_year, row.type, row.category, row.sub_category, measure
                    )
                    by_series[spec].append(parse.Point(row.month, value))
            for spec, points in by_series.items():
                rows += _write(context, spec, points, artifact_id)
            page += 1
    return rows


def ingest_fred(context: JobContext, client: httpx2.Client, store: RawStore, api_key: str) -> int:
    rows = 0
    for series_id, spec in catalogue.fred_series():
        download = fetch_fred(client, series_id, api_key)
        artifact_id = _keep(context, store, Source.FRED, download)
        rows += _write(context, spec, parse.fred(download.content), artifact_id)
    return rows


class KeyFileMissingError(RuntimeError):
    """A job needs a secret file the worker was not given."""


def fred_api_key(settings: Settings) -> str:
    path = settings.fred_api_key_file
    if path is None:
        raise KeyFileMissingError("FRED_API_KEY_FILE is not set, so FRED cannot be read")
    key = path.read_text().strip()
    if not key:
        raise KeyFileMissingError(f"{path} is empty")
    return key


def macro_fred(context: JobContext) -> int:
    settings = Settings()
    api_key = fred_api_key(settings)
    with macro_client() as client:
        return ingest_fred(context, client, RawStore(settings.raw_data_dir), api_key)


def macro_world_bank(context: JobContext) -> int:
    with macro_client() as client:
        return ingest_world_bank(context, client, RawStore(Settings().raw_data_dir))


def macro_imf(context: JobContext) -> int:
    with macro_client() as client:
        return ingest_imf(context, client, RawStore(Settings().raw_data_dir))


def macro_mospi_iip(context: JobContext) -> int:
    with macro_client() as client:
        return ingest_mospi_iip(context, client, RawStore(Settings().raw_data_dir))
