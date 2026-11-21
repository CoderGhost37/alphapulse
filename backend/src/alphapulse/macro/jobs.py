"""The macro jobs, one per source, so one source failing leaves the others' runs untouched."""

import logging
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from datetime import date
from typing import Protocol

import httpx2
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.macro import catalogue, parse, pink_sheet
from alphapulse.macro.catalogue import SeriesSpec
from alphapulse.macro.http import (
    Download,
    fetch_fred,
    fetch_imf,
    fetch_mospi_cpi,
    fetch_mospi_iip,
    fetch_mospi_nas,
    fetch_mospi_wpi,
    fetch_world_bank,
    macro_client,
)
from alphapulse.macro.store import record_edition, upsert_series, write_points
from alphapulse.models import MacroObservation, MacroSeries
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

log = logging.getLogger(__name__)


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
    for point in points:
        if not spec.starts_period(point.period_start):
            raise parse.MacroParseError(
                f"{spec.code} has a value for {point.period_start}, which starts no "
                f"{spec.frequency} period of a year from month {spec.year_start_month}"
            )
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
    """One request for every IMF series. WEO projections are stored like any other year, so a
    new WEO that revises a projection adds a row for it.
    """
    wanted = {
        (country, indicator.code): spec
        for indicator in catalogue.IMF_INDICATORS
        for country, spec in catalogue.imf_series(indicator)
    }
    download = fetch_imf(
        client, catalogue.IMF_COUNTRIES, [indicator.code for indicator in catalogue.IMF_INDICATORS]
    )
    artifact_id = _keep(context, store, Source.IMF, download)
    sent = parse.imf(download.content)
    unasked = sorted(f"{indicator} for {country}" for country, indicator in sent.keys() - wanted)
    if unasked:
        raise parse.MacroParseError(f"the IMF sent series it was not asked for: {unasked}")
    return sum(
        _write(context, spec, sent.get(key, []), artifact_id) for key, spec in wanted.items()
    )


# A MOSPI headline is one row a month, so ten pages hold decades. More means a filter was
# ignored, and reading on would walk the dataset's whole table.
MOSPI_MAX_PAGES = 10


def _has_values(session: Session, code_prefix: str) -> bool:
    """Whether a MOSPI dataset has stored anything. Each dataset asks about its own codes, so
    one's values never cut short another's first-run backfill.
    """
    found = session.scalar(
        select(MacroObservation.series_id)
        .join(MacroSeries)
        .where(
            MacroSeries.source == Source.MOSPI,
            MacroSeries.code.startswith(code_prefix, autoescape=True),
        )
        .limit(1)
    )
    return found is not None


def _iip_years(session: Session, today: date) -> range:
    """Every year on the first run, then this year and last, which covers MOSPI's revisions."""
    backfilled = _has_values(session, f"iip:{catalogue.IIP_BASE_YEAR}:")
    first = today.year - 1 if backfilled else catalogue.IIP_FIRST_YEAR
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


def _cpi_query(session: Session, today: date) -> dict[str, str]:
    """Every year on the first run, then this year and last, which covers MOSPI's revisions."""
    if not _has_values(session, f"cpi:{catalogue.CPI_BASE_YEAR}:"):
        return dict(catalogue.CPI_QUERY)
    return {**catalogue.CPI_QUERY, "year": f"{today.year - 1},{today.year}"}


class _PeriodRow(Protocol):
    @property
    def period_start(self) -> date: ...


class _MospiPage(Protocol):
    @property
    def rows(self) -> Sequence[_PeriodRow]: ...
    @property
    def page(self) -> int: ...
    @property
    def total_pages(self) -> int: ...
    @property
    def total_records(self) -> int: ...


def _mospi_pages[P: _MospiPage](
    context: JobContext,
    store: RawStore,
    dataset: str,
    fetch: Callable[[int], Download],
    read: Callable[[bytes], P],
) -> Iterator[tuple[P, int]]:
    """Each page of one MOSPI headline query with its stored response's id. Raises unless the
    pages add up to the count MOSPI gave on the first, each period once.
    """
    periods: set[date] = set()
    page = 1
    while True:
        download = fetch(page)
        artifact_id = _keep(context, store, Source.MOSPI, download)
        parsed = read(download.content)
        if page == 1:
            first = parsed
            if first.total_pages > MOSPI_MAX_PAGES:
                raise parse.MacroParseError(
                    f"MOSPI lists {first.total_pages} {dataset} pages, more than {MOSPI_MAX_PAGES}"
                )
        if (parsed.page, parsed.total_pages, parsed.total_records) != (
            page,
            first.total_pages,
            first.total_records,
        ):
            raise parse.MacroParseError(
                f"MOSPI {dataset} page {page} came back as page {parsed.page} of "
                f"{parsed.total_pages} with {parsed.total_records} rows, after "
                f"{first.total_pages} pages with {first.total_records} rows"
            )
        for row in parsed.rows:
            if row.period_start in periods:
                raise parse.MacroParseError(
                    f"MOSPI sent {dataset} for {row.period_start:%b %Y} twice"
                )
            periods.add(row.period_start)
        yield parsed, artifact_id
        if page >= first.total_pages:
            break
        page += 1
    if len(periods) != first.total_records:
        raise parse.MacroParseError(
            f"MOSPI listed {first.total_records} {dataset} rows but sent {len(periods)}"
        )


def ingest_mospi_cpi(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
    query = _cpi_query(context.session, context.started_at.astimezone(IST).date())
    rows = 0
    pages = _mospi_pages(
        context,
        store,
        "CPI",
        lambda page: fetch_mospi_cpi(client, query, page),
        lambda content: parse.mospi_cpi(content, catalogue.CPI_ROW),
    )
    for parsed, artifact_id in pages:
        by_series: dict[SeriesSpec, list[parse.Point]] = defaultdict(list)
        for row in parsed.rows:
            if row.index is not None:
                spec = catalogue.cpi_series(row.base_year, "index")
                by_series[spec].append(parse.Point(row.period_start, row.index))
            if row.inflation is not None:
                spec = catalogue.cpi_series(row.base_year, "inflation")
                by_series[spec].append(parse.Point(row.period_start, row.inflation))
        for spec, points in by_series.items():
            rows += _write(context, spec, points, artifact_id)
    return rows


def _wpi_query(session: Session, today: date) -> dict[str, str]:
    """Every year of the base on the first run, then this year and last, which covers
    revisions to recent months.
    """
    if not _has_values(session, f"wpi:{catalogue.WPI_BASE_YEAR}:"):
        return dict(catalogue.WPI_QUERY)
    return {**catalogue.WPI_QUERY, "year": f"{today.year - 1},{today.year}"}


def ingest_mospi_wpi(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
    query = _wpi_query(context.session, context.started_at.astimezone(IST).date())
    pages = _mospi_pages(
        context,
        store,
        "WPI",
        lambda page: fetch_mospi_wpi(client, query, page),
        lambda content: parse.mospi_wpi(content, catalogue.WPI_ROW),
    )
    rows = 0
    for parsed, artifact_id in pages:
        points = [
            parse.Point(row.period_start, row.index) for row in parsed.rows if row.index is not None
        ]
        rows += _write(context, catalogue.WPI_SERIES, points, artifact_id)
    return rows


def _gva_pages(
    context: JobContext, client: httpx2.Client, store: RawStore, code: int
) -> list[tuple[list[parse.Point], int]]:
    """Every quarter MOSPI has for one industry, page by page, each with its response's id."""
    name = catalogue.GVA_INDUSTRIES[code]
    query = {**catalogue.GVA_QUERY, "industry_code": str(code)}
    expected = {**catalogue.GVA_ROW, "industry": name}
    pages = _mospi_pages(
        context,
        store,
        f"{name} GVA",
        lambda page: fetch_mospi_nas(client, query, page),
        lambda content: parse.mospi_gva(content, expected),
    )
    return [(parsed.rows, artifact_id) for parsed, artifact_id in pages]


def ingest_mospi_gva(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
    """Reads every industry before writing any, and writes only if all cover the same quarters.

    That catches a release landing between two of the requests when it adds a quarter. MOSPI
    gives no release id, so a release that only revises quarters between two requests goes
    unseen, and the next run stores its values.
    """
    fetched = {code: _gva_pages(context, client, store, code) for code in catalogue.GVA_INDUSTRIES}
    quarters = {
        code: {point.period_start for points, _ in pages for point in points}
        for code, pages in fetched.items()
    }
    first, *others = quarters
    for code in others:
        if quarters[code] != quarters[first]:
            extra = sorted(str(day) for day in quarters[code] - quarters[first])
            missing = sorted(str(day) for day in quarters[first] - quarters[code])
            raise parse.MacroParseError(
                f"MOSPI GVA for {catalogue.GVA_INDUSTRIES[code]} has quarters {extra} and lacks "
                f"{missing} against {catalogue.GVA_INDUSTRIES[first]}"
            )
    rows = 0
    for code, pages in fetched.items():
        spec = catalogue.gva_series(code)
        for points, artifact_id in pages:
            rows += _write(context, spec, points, artifact_id)
    return rows


def ingest_pink_sheet(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
    """Reads the whole workbook every run, so the first run is the backfill and a changed past
    month is a revision. Returns observation rows only, like every macro job: a file that
    changes only definitions or credit adds editions and returns 0.
    """
    download = pink_sheet.download(client)
    sheet = pink_sheet.read(download.content, catalogue.PINK_SHEET_COMMODITIES)
    today = context.started_at.astimezone(IST).date()
    if sheet.published_on > today:
        raise parse.MacroParseError(
            f"the Pink Sheet says it was updated on {sheet.published_on}, after {today} in IST"
        )
    artifact_id = _keep(context, store, Source.WORLD_BANK, download)
    rows = sum(_write(context, item.spec, item.points, artifact_id) for item in sheet.commodities)
    editions = record_edition(
        context.session,
        artifact_id=artifact_id,
        known_from=context.started_at,
        published_on=sheet.published_on,
        notes=[(item.spec, item.note) for item in sheet.commodities],
    )
    log.info(
        "Pink Sheet read",
        extra={"published_on": sheet.published_on, "rows": rows, "editions": editions},
    )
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


def macro_mospi_cpi(context: JobContext) -> int:
    with macro_client() as client:
        return ingest_mospi_cpi(context, client, RawStore(Settings().raw_data_dir))


def macro_mospi_wpi(context: JobContext) -> int:
    with macro_client() as client:
        return ingest_mospi_wpi(context, client, RawStore(Settings().raw_data_dir))


def macro_mospi_gva(context: JobContext) -> int:
    with macro_client() as client:
        return ingest_mospi_gva(context, client, RawStore(Settings().raw_data_dir))


def macro_pink_sheet(context: JobContext) -> int:
    with macro_client() as client:
        return ingest_pink_sheet(context, client, RawStore(Settings().raw_data_dir))
