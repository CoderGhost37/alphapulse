"""The macro jobs end to end against Postgres, with each source played by a mock transport."""

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
from pink_workbook import Site
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.macro import catalogue
from alphapulse.macro.http import USER_AGENT, macro_client
from alphapulse.macro.jobs import (
    ingest_fred,
    ingest_imf,
    ingest_mospi_cpi,
    ingest_mospi_gva,
    ingest_mospi_iip,
    ingest_mospi_wpi,
    ingest_world_bank,
)
from alphapulse.models import MacroObservation, MacroSeries, RawArtifact
from alphapulse.models.enums import JobStatus, MacroFrequency, Source
from alphapulse.raw_store import RawStore

FIXTURES = Path(__file__).parent / "fixtures" / "macro"
WORLD_BANK = (FIXTURES / "wb-gdp-ind.json").read_bytes()
# The IMF Data API's answer to the job's request on 21 Nov 2026, from the September 2026 WEO.
IMF = (FIXTURES / "imf-weo-sdmx.json").read_bytes()
IMF_KEY = "IND+USA+CHN+G001.NGDP_RPCH+PCPIPCH+BCA_NGDPD.A"
FRED = (FIXTURES / "fred-dgs10-monthly.json").read_bytes()
FRED_KEY = "fred-test-key"
MOSPI = json.loads((FIXTURES / "mospi-iip-2026.json").read_bytes())
# MOSPI's 2024-base headline CPI, Jan 2025 to Oct 2026, saved on 18 Nov 2026.
CPI_ROWS: list[dict[str, object]] = json.loads((FIXTURES / "mospi-cpi-2024.json").read_bytes())[
    "data"
]
CPI_INDEX = "cpi:2024:All India:Combined:General:index"
CPI_INFLATION = "cpi:2024:All India:Combined:General:inflation"
CPI_PATH = "/api/cpi/getCPIData"
# The WPI job's first-run request on 18 Nov 2026: every month of the 2022-23 base headline,
# Apr 2023 to Oct 2026, as MOSPI sent it.
WPI = (FIXTURES / "mospi-wpi-2022-23.json").read_bytes()
WPI_ROWS: list[dict[str, object]] = json.loads(WPI)["data"]
WPI_INDEX = "wpi:2022-23:All commodities:index"
WPI_PATH = "/api/wpi/getWpiRecords"
# MOSPI's quarterly GVA on the 2022-23 base, every industry in one response, as it sent it on
# 18 Nov 2026: Q1 2022-23 to Q1 2026-27.
GVA_ROWS: list[dict[str, object]] = json.loads(
    (FIXTURES / "mospi-gva-quarterly-2022-23.json").read_bytes()
)["data"]
GVA_PATH = "/api/nas/getNASData"
# What MOSPI sends for a filter that matches nothing, per its contract.
NO_DATA = b'{"data": [], "msg": "No Data Found", "statusCode": true}'
MONDAY = datetime(2026, 11, 16, 6, 15, tzinfo=IST)
JSON = {"Content-Type": "application/json;charset=utf-8"}

Ingest = Callable[[JobContext, httpx2.Client, RawStore], int]


def cpi_page(
    rows: list[dict[str, object]],
    page: int = 1,
    total_pages: int = 1,
    total_records: int | None = None,
) -> bytes:
    meta = {
        "page": page,
        "totalRecords": len(rows) if total_records is None else total_records,
        "totalPages": total_pages,
        "recordPerPage": 100,
    }
    body = {"data": rows, "meta_data": meta, "msg": "Data fetched successfully", "statusCode": True}
    return json.dumps(body).encode()


def wpi_page(
    rows: list[dict[str, object]],
    page: int = 1,
    total_pages: int = 1,
    total_records: int | None = None,
) -> bytes:
    meta = {
        "page": page,
        "totalRecords": len(rows) if total_records is None else total_records,
        "totalPages": total_pages,
        "recordPerPage": 200,
    }
    body = {"data": rows, "meta_data": meta, "msg": "Data fetched successfully", "statusCode": True}
    return json.dumps(body).encode()


def gva_rows(code: int) -> list[dict[str, object]]:
    return [row for row in GVA_ROWS if row["industry"] == catalogue.GVA_INDUSTRIES[code]]


def gva_pages() -> dict[tuple[int, int], bytes]:
    """What MOSPI sends for each industry's request, by (industry code, page)."""
    return {(code, 1): wpi_page(gva_rows(code)) for code in catalogue.GVA_INDUSTRIES}


def revised_gva(code: int, year: str, quarter: str, value: str) -> bytes:
    return wpi_page(
        [
            row | {"constant_price": value}
            if (row["year"], row["quarter"]) == (year, quarter)
            else row
            for row in gva_rows(code)
        ]
    )


class FakeSources:
    """Answers each source's URL from fixtures. Tests swap bodies to publish revisions."""

    def __init__(self) -> None:
        self.world_bank = WORLD_BANK
        self.imf = IMF
        # MOSPI pages by (year, page); a year with no entry answers an empty page.
        self.mospi: dict[tuple[int, int], dict[str, object]] = {}
        # MOSPI CPI pages by (year filter, page); anything else answers the empty 2024 page.
        self.cpi: dict[tuple[str | None, int], bytes] = {}
        # MOSPI WPI pages by (year filter, page); anything else answers "No Data Found".
        self.wpi: dict[tuple[str | None, int], bytes] = {}
        # MOSPI GVA pages by (industry code, page); anything else answers "No Data Found".
        self.gva: dict[tuple[int, int], bytes] = {}
        # The World Bank's commodity markets page and the Pink Sheet workbook it links to.
        self.pink_sheet = Site()
        self.requests: list[httpx2.Request] = []
        self.fail_with: httpx2.Response | None = None

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.fail_with is not None:
            return self.fail_with
        host, path = request.url.host, request.url.path
        if host == "api.worldbank.org":
            return httpx2.Response(200, content=self.world_bank, headers=JSON)
        if host in ("www.worldbank.org", "thedocs.worldbank.org"):
            return self.pink_sheet(request)
        if host == "api.imf.org" and path.endswith(f"/{IMF_KEY}"):
            return httpx2.Response(
                200, content=self.imf, headers={"Content-Type": "application/json"}
            )
        if host == "api.stlouisfed.org":
            if request.url.params.get("api_key") != FRED_KEY:
                body = {"error_code": 400, "error_message": "Bad Request.  The api_key is invalid."}
                return httpx2.Response(400, content=json.dumps(body).encode(), headers=JSON)
            return httpx2.Response(200, content=FRED, headers=JSON)
        if host == "api.mospi.gov.in" and path == GVA_PATH:
            industry = (int(request.url.params["industry_code"]), int(request.url.params["page"]))
            return httpx2.Response(200, content=self.gva.get(industry, NO_DATA), headers=JSON)
        if host == "api.mospi.gov.in" and path == WPI_PATH:
            asked = (request.url.params.get("year"), int(request.url.params["page"]))
            return httpx2.Response(200, content=self.wpi.get(asked, NO_DATA), headers=JSON)
        if host == "api.mospi.gov.in" and path == CPI_PATH:
            asked = (request.url.params.get("year"), int(request.url.params["page"]))
            content = self.cpi.get(asked, cpi_page([], page=asked[1]))
            return httpx2.Response(200, content=content, headers=JSON)
        if host == "api.mospi.gov.in":
            key = (int(request.url.params["year"]), int(request.url.params["page"]))
            empty = {"data": [], "msg": "No Data Found", "statusCode": True}
            body = self.mospi.get(key, empty)
            return httpx2.Response(200, content=json.dumps(body).encode(), headers=JSON)
        return httpx2.Response(404)


class Harness:
    def __init__(self, engine: Engine, root: Path) -> None:
        self.engine = engine
        self.store = RawStore(root)
        self.sources = FakeSources()
        self.clock = FakeClock(MONDAY, step=timedelta(hours=1))

    def run(self, name: str, ingest: Ingest) -> RunResult:
        def body(context: JobContext) -> int:
            with macro_client(httpx2.MockTransport(self.sources)) as client:
                return ingest(context, client, self.store)

        runner = Runner(self.engine, clock=self.clock)
        return runner.run_now(Job(name, "test", JOBS[name].schedule, body))

    def series(self, source: Source, code: str) -> MacroSeries:
        with Session(self.engine) as session:
            return session.scalars(
                select(MacroSeries).where(MacroSeries.source == source, MacroSeries.code == code)
            ).one()

    def observations(self, series_id: int, period: date) -> list[MacroObservation]:
        with Session(self.engine) as session:
            return list(
                session.scalars(
                    select(MacroObservation)
                    .where(
                        MacroObservation.series_id == series_id,
                        MacroObservation.period_start == period,
                    )
                    .order_by(MacroObservation.known_from)
                )
            )

    def cpi_requests(self) -> list[tuple[str | None, int]]:
        return self.year_pages(CPI_PATH)

    def wpi_requests(self) -> list[tuple[str | None, int]]:
        return self.year_pages(WPI_PATH)

    def year_pages(self, path: str) -> list[tuple[str | None, int]]:
        return [
            (request.url.params.get("year"), int(request.url.params["page"]))
            for request in self.requests_to(path)
        ]

    def requests_to(self, path: str) -> list[httpx2.Request]:
        return [request for request in self.sources.requests if request.url.path == path]

    def count(self, model: type[MacroObservation] | type[MacroSeries] | type[RawArtifact]) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def test_the_macro_jobs_are_scheduled_with_catch_up() -> None:
    mospi = ("macro_mospi_iip", "macro_mospi_cpi", "macro_mospi_wpi", "macro_mospi_gva")
    for name in ("macro_world_bank", "macro_imf", *mospi):
        assert JOBS[name].catch_up is not None
    for name, at in zip(mospi, ("19:00", "19:15", "19:30", "19:45"), strict=True):
        slot = JOBS[name].trigger.get_next_fire_time(None, MONDAY)
        assert slot is not None
        following = JOBS[name].trigger.get_next_fire_time(None, slot + timedelta(minutes=1))
        assert following is not None
        assert slot.astimezone(IST).strftime("%a %H:%M") == f"Mon {at}"
        assert following.astimezone(IST).strftime("%a %H:%M") == f"Tue {at}"


def test_world_bank_stores_each_series_with_its_points_and_raw_response(
    harness: Harness,
) -> None:
    result = harness.run("macro_world_bank", ingest_world_bank)

    assert result.status is JobStatus.SUCCEEDED, result.error
    series_count = len(catalogue.world_bank_series())
    assert harness.count(MacroSeries) == series_count
    # The fake answers the same 65 points for every series.
    assert result.rows_changed == 65 * series_count
    india = harness.series(Source.WORLD_BANK, "NY.GDP.MKTP.KD.ZG:IND")
    assert (india.name, india.unit, india.frequency, india.geography) == (
        "Real GDP growth",
        "% a year",
        MacroFrequency.ANNUAL,
        "IND",
    )
    (point,) = harness.observations(india.id, date(2025, 1, 1))
    assert point.value == Decimal("7.56666179284244")
    assert point.known_from == MONDAY
    with Session(harness.engine) as session:
        artifact = session.get_one(RawArtifact, point.raw_artifact_id)
    assert artifact.source is Source.WORLD_BANK
    assert "country/IND/indicator/NY.GDP.MKTP.KD.ZG" in artifact.name
    assert harness.sources.requests[0].headers["User-Agent"] == USER_AGENT


def test_an_unchanged_refetch_adds_nothing_and_a_revision_adds_a_row(harness: Harness) -> None:
    harness.run("macro_world_bank", ingest_world_bank)
    again = harness.run("macro_world_bank", ingest_world_bank)
    assert again.rows_changed == 0

    harness.sources.world_bank = WORLD_BANK.replace(b"7.56666179284244", b"7.6")
    revised = harness.run("macro_world_bank", ingest_world_bank)

    assert revised.rows_changed == len(catalogue.world_bank_series())
    india = harness.series(Source.WORLD_BANK, "NY.GDP.MKTP.KD.ZG:IND")
    first, second = harness.observations(india.id, date(2025, 1, 1))
    assert (first.value, second.value) == (Decimal("7.56666179284244"), Decimal("7.6"))
    assert first.known_from < second.known_from


def test_a_value_that_starts_none_of_its_series_periods_fails_the_run(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    april_years = [
        (indicator, replace(spec, year_start_month=4))
        for indicator, spec in catalogue.world_bank_series()
    ]
    monkeypatch.setattr(catalogue, "world_bank_series", lambda: april_years)

    result = harness.run("macro_world_bank", ingest_world_bank)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    starts_no_period = r"has a value for \d{4}-01-01, which starts no annual period of a year "
    assert re.search(starts_no_period + "from month 4", result.error)
    assert (harness.count(MacroSeries), harness.count(MacroObservation)) == (0, 0)


def test_imf_keeps_projections_per_country_and_names_the_world_wld(harness: Harness) -> None:
    result = harness.run("macro_imf", ingest_imf)

    assert result.status is JobStatus.SUCCEEDED, result.error
    # 11 series in the answer: 35 years of China's current account, 51 of its inflation and 52
    # of every other.
    assert result.rows_changed == 35 + 51 + 9 * 52
    india = harness.series(Source.IMF, "NGDP_RPCH:IND")
    (point,) = harness.observations(india.id, date(2025, 1, 1))
    assert point.value == Decimal("7.818816")
    (projection,) = harness.observations(india.id, date(2031, 1, 1))
    assert projection.value == Decimal("6.814271")
    world = harness.series(Source.IMF, "NGDP_RPCH:WEOWORLD")
    assert (world.geography, world.unit) == ("WLD", "% a year")
    # The IMF sends no world current account balance, so its series exists and stays empty.
    world_balance = harness.series(Source.IMF, "BCA_NGDPD:WEOWORLD")
    assert harness.observations(world_balance.id, date(2025, 1, 1)) == []
    assert harness.count(MacroSeries) == len(catalogue.IMF_COUNTRIES) * len(
        catalogue.IMF_INDICATORS
    )
    (request,) = harness.sources.requests
    assert request.headers["Accept"] == "application/json"
    with Session(harness.engine) as session:
        artifact = session.get_one(RawArtifact, point.raw_artifact_id)
    assert (artifact.source, artifact.name) == (
        Source.IMF,
        f"https://api.imf.org/external/sdmx/3.0/data/dataflow/IMF.RES/WEO/+/{IMF_KEY}"
        "?dimensionAtObservation=TIME_PERIOD",
    )


def test_a_new_weo_adds_a_row_on_the_same_series_for_each_revised_year(harness: Harness) -> None:
    harness.sources.imf = IMF.replace(b'"7.818816"', b'"7.8"').replace(b'"6.814271"', b'"6.8"')
    harness.run("macro_imf", ingest_imf)
    india = harness.series(Source.IMF, "NGDP_RPCH:IND")
    harness.sources.imf = IMF

    again = harness.run("macro_imf", ingest_imf)

    assert again.status is JobStatus.SUCCEEDED, again.error
    assert again.rows_changed == 2
    assert harness.series(Source.IMF, "NGDP_RPCH:IND").id == india.id
    for period, old, new in (
        (date(2025, 1, 1), "7.8", "7.818816"),
        (date(2031, 1, 1), "6.8", "6.814271"),
    ):
        first, second = harness.observations(india.id, period)
        assert (first.value, second.value) == (Decimal(old), Decimal(new))
        assert first.known_from < second.known_from


def test_a_rate_limited_imf_request_fails_the_run_saying_it_can_be_retried(
    harness: Harness,
) -> None:
    body = b'{"errorSource":"apim","statusCode":429,"message":"Rate limit is exceeded"}'
    harness.sources.fail_with = httpx2.Response(
        429, content=body, headers={"Content-Type": "application/json", "Retry-After": "30"}
    )

    result = harness.run("macro_imf", ingest_imf)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "answered HTTP 429 (rate limited, retry after 30 s)" in result.error
    assert "a later run can retry" in result.error
    assert len(harness.sources.requests) == 1
    assert (harness.count(MacroSeries), harness.count(RawArtifact)) == (0, 0)


def test_an_imf_series_nobody_asked_for_fails_the_run(harness: Harness) -> None:
    harness.sources.imf = IMF.replace(b'{"id":"G001"}', b'{"id":"JPN"}')

    result = harness.run("macro_imf", ingest_imf)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert (
        "the IMF sent series it was not asked for: ['NGDP_RPCH for JPN', 'PCPIPCH for JPN']"
        in result.error
    )
    assert harness.count(MacroObservation) == 0


def test_mospi_reads_every_page_of_every_year_on_the_first_run(harness: Harness) -> None:
    rows = MOSPI["data"]
    assert isinstance(rows, list)
    harness.sources.mospi = {
        (2026, 1): {"data": rows[:4], "meta_data": {"totalPages": 2}},
        (2026, 2): {"data": rows[4:], "meta_data": {"totalPages": 2}},
    }

    result = harness.run("macro_mospi_iip", ingest_mospi_iip)

    assert result.status is JobStatus.SUCCEEDED, result.error
    asked = [
        (int(r.url.params["year"]), int(r.url.params["page"])) for r in harness.sources.requests
    ]
    assert asked == [(2023, 1), (2024, 1), (2025, 1), (2026, 1), (2026, 2)]
    general = harness.series(Source.MOSPI, "iip:2022-23:General:General::index")
    assert (general.name, general.unit) == ("IIP, general index", "index, 2022-23 = 100")
    (september,) = harness.observations(general.id, date(2026, 9, 1))
    assert september.value == Decimal("124.3")
    growth = harness.series(Source.MOSPI, "iip:2022-23:Use-based category:Capital Goods::growth")
    assert growth.name == "IIP, Capital Goods, growth"
    assert harness.observations(growth.id, date(2026, 9, 1))[0].value == Decimal("10.4")


def test_mospi_reads_only_this_year_and_last_once_it_has_data(harness: Harness) -> None:
    harness.sources.mospi = {(2026, 1): {"data": MOSPI["data"], "meta_data": {"totalPages": 1}}}
    harness.run("macro_mospi_iip", ingest_mospi_iip)
    harness.sources.requests.clear()

    harness.run("macro_mospi_iip", ingest_mospi_iip)

    assert [int(r.url.params["year"]) for r in harness.sources.requests] == [2025, 2026]


def test_cpi_first_run_stores_every_current_month_of_the_headline(harness: Harness) -> None:
    harness.sources.cpi = {(None, 1): cpi_page(CPI_ROWS)}

    result = harness.run("macro_mospi_cpi", ingest_mospi_cpi)

    assert result.status is JobStatus.SUCCEEDED, result.error
    (request,) = harness.sources.requests
    assert dict(request.url.params) == {
        "base_year": "2024",
        "series": "Current",
        "state_code": "1",
        "sector_code": "3",
        "division_code": "0",
        "page": "1",
        "limit": "100",
    }
    index = harness.series(Source.MOSPI, CPI_INDEX)
    inflation = harness.series(Source.MOSPI, CPI_INFLATION)
    assert (index.name, index.unit, index.frequency, index.geography) == (
        "CPI, All India combined, 2024 base",
        "index, 2024 = 100",
        MacroFrequency.MONTHLY,
        "IND",
    )
    assert (inflation.name, inflation.unit) == (
        "CPI inflation, All India combined, 2024 base",
        "% on a year earlier",
    )
    # 22 months of index; MOSPI gives inflation on this base only from Jan 2026.
    assert result.rows_changed == 22 + 10
    (october,) = harness.observations(index.id, date(2026, 10, 1))
    assert (october.value, october.known_from) == (Decimal("110.05"), MONDAY)
    assert harness.observations(inflation.id, date(2026, 10, 1))[0].value == Decimal("6.09")
    assert harness.observations(index.id, date(2025, 1, 1))[0].value == Decimal("101.67")
    assert harness.observations(inflation.id, date(2025, 12, 1)) == []
    with Session(harness.engine) as session:
        artifact = session.get_one(RawArtifact, october.raw_artifact_id)
    assert (artifact.source, artifact.name) == (Source.MOSPI, str(request.url))


def test_cpi_later_runs_refetch_this_year_and_last_and_keep_each_revision(
    harness: Harness,
) -> None:
    harness.sources.cpi = {(None, 1): cpi_page(CPI_ROWS)}
    harness.run("macro_mospi_cpi", ingest_mospi_cpi)
    harness.sources.cpi = {("2025,2026", 1): cpi_page(CPI_ROWS)}

    again = harness.run("macro_mospi_cpi", ingest_mospi_cpi)

    assert (again.status, again.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert harness.cpi_requests() == [(None, 1), ("2025,2026", 1)]

    revised = [row | {"index": "110.20"} if row is CPI_ROWS[0] else row for row in CPI_ROWS]
    harness.sources.cpi = {("2025,2026", 1): cpi_page(revised)}
    result = harness.run("macro_mospi_cpi", ingest_mospi_cpi)

    assert result.rows_changed == 1
    index = harness.series(Source.MOSPI, CPI_INDEX)
    first, second = harness.observations(index.id, date(2026, 10, 1))
    assert (first.value, second.value) == (Decimal("110.05"), Decimal("110.2"))
    assert first.known_from < second.known_from
    assert first.raw_artifact_id != second.raw_artifact_id


def test_cpi_reads_every_page_it_is_told_about(harness: Harness) -> None:
    harness.sources.cpi = {
        (None, 1): cpi_page(CPI_ROWS[:10], total_pages=3, total_records=22),
        (None, 2): cpi_page(CPI_ROWS[10:20], page=2, total_pages=3, total_records=22),
        (None, 3): cpi_page(CPI_ROWS[20:], page=3, total_pages=3, total_records=22),
    }

    result = harness.run("macro_mospi_cpi", ingest_mospi_cpi)

    assert result.status is JobStatus.SUCCEEDED, result.error
    assert harness.cpi_requests() == [(None, 1), (None, 2), (None, 3)]
    assert result.rows_changed == 22 + 10


@pytest.mark.parametrize(
    ("pages", "reason"),
    [
        pytest.param(
            [cpi_page(CPI_ROWS[:20], total_pages=2, total_records=22), cpi_page([], page=2)],
            "came back as page 2 of 1 with 0 rows",
            id="count-changed-mid-read",
        ),
        pytest.param(
            [
                cpi_page(CPI_ROWS[:20], total_pages=2, total_records=22),
                cpi_page(CPI_ROWS[20:21], page=2, total_pages=2, total_records=22),
            ],
            "listed 22 CPI rows but sent 21",
            id="short-last-page",
        ),
        pytest.param(
            [
                cpi_page(CPI_ROWS[:11], total_pages=2, total_records=22),
                cpi_page(CPI_ROWS[10:21], page=2, total_pages=2, total_records=22),
            ],
            "MOSPI sent CPI for Dec 2025 twice",
            id="repeated-month",
        ),
        pytest.param(
            [cpi_page(CPI_ROWS, total_pages=11, total_records=1100)],
            "MOSPI lists 11 CPI pages, more than 10",
            id="too-many-pages",
        ),
        pytest.param(
            [cpi_page([*CPI_ROWS[:21], CPI_ROWS[21] | {"sector": "Rural"}])],
            "January 2025 row has sector 'Rural', not 'Combined'",
            id="rural-row",
        ),
        pytest.param(
            [cpi_page([*CPI_ROWS[:21], CPI_ROWS[21] | {"series": "Back"}])],
            "January 2025 row has series 'Back', not 'Current'",
            id="back-series-row",
        ),
        pytest.param(
            [b'{"msg": "Too many requests.", "statusCode": false, "retryAfter": 60}'],
            "MOSPI error: Too many requests.",
            id="refused",
        ),
    ],
)
def test_cpi_that_does_not_add_up_fails_the_run_and_stores_nothing(
    harness: Harness, pages: list[bytes], reason: str
) -> None:
    harness.sources.cpi = {(None, number): body for number, body in enumerate(pages, start=1)}

    result = harness.run("macro_mospi_cpi", ingest_mospi_cpi)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert reason in result.error
    assert len(harness.cpi_requests()) == len(pages)
    assert (harness.count(MacroSeries), harness.count(RawArtifact)) == (0, 0)


def test_iip_and_cpi_each_backfill_on_their_own_first_run(harness: Harness) -> None:
    harness.sources.mospi = {(2026, 1): {"data": MOSPI["data"], "meta_data": {"totalPages": 1}}}
    harness.sources.cpi = {(None, 1): cpi_page(CPI_ROWS)}

    harness.run("macro_mospi_cpi", ingest_mospi_cpi)
    harness.run("macro_mospi_iip", ingest_mospi_iip)

    iip_years = [int(r.url.params["year"]) for r in harness.requests_to("/api/iip/getIIPMonthly")]
    assert iip_years == [2023, 2024, 2025, 2026]
    assert harness.cpi_requests() == [(None, 1)]


def test_cpi_backfills_after_iip_has_data(harness: Harness) -> None:
    harness.sources.mospi = {(2026, 1): {"data": MOSPI["data"], "meta_data": {"totalPages": 1}}}
    harness.sources.cpi = {(None, 1): cpi_page(CPI_ROWS)}

    harness.run("macro_mospi_iip", ingest_mospi_iip)
    result = harness.run("macro_mospi_cpi", ingest_mospi_cpi)

    assert result.rows_changed == 22 + 10
    assert harness.cpi_requests() == [(None, 1)]


RECENT_WPI_ROWS = [row for row in WPI_ROWS if row["year"] in (2025, 2026)]


def revised(
    rows: list[dict[str, object]], month: str, year: int, value: object
) -> list[dict[str, object]]:
    return [
        row | {"index_value": value} if (row["month"], row["year"]) == (month, year) else row
        for row in rows
    ]


def test_wpi_first_run_stores_every_month_of_the_headline_on_its_base(harness: Harness) -> None:
    harness.sources.wpi = {(None, 1): WPI}

    result = harness.run("macro_mospi_wpi", ingest_mospi_wpi)

    assert result.status is JobStatus.SUCCEEDED, result.error
    (request,) = harness.sources.requests
    assert dict(request.url.params) == {
        "base_year": "2022-23",
        "major_group_code": "1000000000",
        "page": "1",
        "limit": "200",
    }
    index = harness.series(Source.MOSPI, WPI_INDEX)
    assert (index.name, index.unit, index.frequency, index.geography) == (
        "WPI, all commodities, 2022-23 base",
        "index, 2022-23 = 100",
        MacroFrequency.MONTHLY,
        "IND",
    )
    assert result.rows_changed == 43
    (october,) = harness.observations(index.id, date(2026, 10, 1))
    assert (october.value, october.known_from) == (Decimal("113.3"), MONDAY)
    assert harness.observations(index.id, date(2023, 4, 1))[0].value == Decimal("99.0")
    assert harness.observations(index.id, date(2023, 3, 1)) == []
    with Session(harness.engine) as session:
        artifact = session.get_one(RawArtifact, october.raw_artifact_id)
    assert (artifact.source, artifact.name) == (Source.MOSPI, str(request.url))
    assert harness.store.read(artifact.sha256) == WPI


def test_a_wpi_month_without_a_value_is_left_out_not_stored_as_zero(harness: Harness) -> None:
    rows = revised(revised(WPI_ROWS, "October", 2026, None), "September", 2026, "NA")
    harness.sources.wpi = {(None, 1): wpi_page(rows)}

    result = harness.run("macro_mospi_wpi", ingest_mospi_wpi)

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 41)
    index = harness.series(Source.MOSPI, WPI_INDEX)
    assert harness.observations(index.id, date(2026, 10, 1)) == []
    assert harness.observations(index.id, date(2026, 9, 1)) == []
    assert harness.observations(index.id, date(2026, 8, 1))[0].value == Decimal("110.8")


def test_wpi_later_runs_refetch_this_year_and_last_and_keep_each_revision(
    harness: Harness,
) -> None:
    harness.sources.wpi = {(None, 1): WPI}
    harness.run("macro_mospi_wpi", ingest_mospi_wpi)
    harness.sources.wpi = {("2025,2026", 1): wpi_page(RECENT_WPI_ROWS)}

    again = harness.run("macro_mospi_wpi", ingest_mospi_wpi)

    assert (again.status, again.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert harness.wpi_requests() == [(None, 1), ("2025,2026", 1)]

    final = revised(RECENT_WPI_ROWS, "August", 2026, "111.0")
    harness.sources.wpi = {("2025,2026", 1): wpi_page(final)}
    result = harness.run("macro_mospi_wpi", ingest_mospi_wpi)

    assert result.rows_changed == 1
    index = harness.series(Source.MOSPI, WPI_INDEX)
    first, second = harness.observations(index.id, date(2026, 8, 1))
    assert (first.value, second.value) == (Decimal("110.8"), Decimal("111.0"))
    assert first.known_from < second.known_from
    assert first.raw_artifact_id != second.raw_artifact_id


def test_wpi_reads_every_page_it_is_told_about(harness: Harness) -> None:
    harness.sources.wpi = {
        (None, 1): wpi_page(WPI_ROWS[:20], total_pages=3, total_records=43),
        (None, 2): wpi_page(WPI_ROWS[20:40], page=2, total_pages=3, total_records=43),
        (None, 3): wpi_page(WPI_ROWS[40:], page=3, total_pages=3, total_records=43),
    }

    result = harness.run("macro_mospi_wpi", ingest_mospi_wpi)

    assert result.status is JobStatus.SUCCEEDED, result.error
    assert harness.wpi_requests() == [(None, 1), (None, 2), (None, 3)]
    assert result.rows_changed == 43


@pytest.mark.parametrize(
    ("pages", "reason"),
    [
        pytest.param(
            [
                wpi_page(WPI_ROWS[:20], total_pages=2, total_records=43),
                wpi_page(WPI_ROWS[20:30], page=2, total_pages=2, total_records=30),
            ],
            "came back as page 2 of 2 with 30 rows, after 2 pages with 43 rows",
            id="count-changed-mid-read",
        ),
        pytest.param(
            [
                wpi_page(WPI_ROWS[:20], total_pages=2, total_records=43),
                wpi_page([], page=2, total_pages=2, total_records=43),
            ],
            "listed 43 WPI rows but sent 20",
            id="empty-last-page",
        ),
        pytest.param(
            [
                wpi_page(WPI_ROWS[:20], total_pages=2, total_records=43),
                wpi_page(WPI_ROWS[20:42], page=2, total_pages=2, total_records=43),
            ],
            "listed 43 WPI rows but sent 42",
            id="short-last-page",
        ),
        pytest.param(
            [
                wpi_page(WPI_ROWS[:21], total_pages=2, total_records=43),
                wpi_page(WPI_ROWS[20:42], page=2, total_pages=2, total_records=43),
            ],
            "MOSPI sent WPI for Feb 2025 twice",
            id="repeated-month",
        ),
        pytest.param(
            [wpi_page(WPI_ROWS, total_pages=11, total_records=2200)],
            "MOSPI lists 11 WPI pages, more than 10",
            id="too-many-pages",
        ),
        pytest.param(
            [wpi_page([*WPI_ROWS[:42], WPI_ROWS[42] | {"group": "Food articles"}])],
            "April 2023 row has group 'Food articles', not None",
            id="group-row",
        ),
        pytest.param([NO_DATA], "No Data Found", id="no-data"),
        pytest.param(
            [b'{"msg": "Too many requests.", "statusCode": false, "retryAfter": 60}'],
            "MOSPI error: Too many requests.",
            id="refused",
        ),
    ],
)
def test_wpi_that_does_not_add_up_fails_the_run_and_stores_nothing(
    harness: Harness, pages: list[bytes], reason: str
) -> None:
    harness.sources.wpi = {(None, number): body for number, body in enumerate(pages, start=1)}

    result = harness.run("macro_mospi_wpi", ingest_mospi_wpi)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert reason in result.error
    assert len(harness.wpi_requests()) == len(pages)
    assert (harness.count(MacroSeries), harness.count(RawArtifact)) == (0, 0)


def test_a_failed_wpi_refetch_keeps_the_values_already_stored(harness: Harness) -> None:
    harness.sources.wpi = {(None, 1): WPI}
    harness.run("macro_mospi_wpi", ingest_mospi_wpi)
    final = revised(RECENT_WPI_ROWS, "October", 2026, "113.6")
    harness.sources.wpi = {
        ("2025,2026", 1): wpi_page(final[:11], total_pages=2, total_records=22),
        ("2025,2026", 2): wpi_page(final[11:21], page=2, total_pages=2, total_records=22),
    }

    result = harness.run("macro_mospi_wpi", ingest_mospi_wpi)

    assert result.status is JobStatus.FAILED
    index = harness.series(Source.MOSPI, WPI_INDEX)
    (october,) = harness.observations(index.id, date(2026, 10, 1))
    assert october.value == Decimal("113.3")
    assert (harness.count(MacroObservation), harness.count(RawArtifact)) == (43, 1)


def test_wpi_backfills_on_its_first_run_after_iip_and_cpi_have_data(harness: Harness) -> None:
    harness.sources.mospi = {(2026, 1): {"data": MOSPI["data"], "meta_data": {"totalPages": 1}}}
    harness.sources.cpi = {(None, 1): cpi_page(CPI_ROWS)}
    harness.sources.wpi = {(None, 1): WPI}

    harness.run("macro_mospi_iip", ingest_mospi_iip)
    harness.run("macro_mospi_cpi", ingest_mospi_cpi)
    result = harness.run("macro_mospi_wpi", ingest_mospi_wpi)

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 43)
    assert harness.wpi_requests() == [(None, 1)]


def test_iip_and_cpi_backfill_on_their_first_run_after_wpi_has_data(harness: Harness) -> None:
    harness.sources.mospi = {(2026, 1): {"data": MOSPI["data"], "meta_data": {"totalPages": 1}}}
    harness.sources.cpi = {(None, 1): cpi_page(CPI_ROWS)}
    harness.sources.wpi = {(None, 1): WPI}

    harness.run("macro_mospi_wpi", ingest_mospi_wpi)
    harness.run("macro_mospi_cpi", ingest_mospi_cpi)
    harness.run("macro_mospi_iip", ingest_mospi_iip)

    assert harness.cpi_requests() == [(None, 1)]
    iip_years = [int(r.url.params["year"]) for r in harness.requests_to("/api/iip/getIIPMonthly")]
    assert iip_years == [2023, 2024, 2025, 2026]


GVA_CODES = [1, 2, 3, 4, 5, 6, 9, 12, 15]


def gva_series_code(code: int) -> str:
    return f"nas:2022-23:gva:quarterly:{code}:constant"


def test_gva_first_run_stores_every_quarter_of_each_industry_from_its_own_request(
    harness: Harness,
) -> None:
    harness.sources.gva = gva_pages()

    result = harness.run("macro_mospi_gva", ingest_mospi_gva)

    assert result.status is JobStatus.SUCCEEDED, result.error
    requests = harness.requests_to(GVA_PATH)
    assert [dict(request.url.params) for request in requests] == [
        {
            "indicator_code": "1",
            "base_year": "2022-23",
            "series": "Current",
            "frequency_code": "Quarterly",
            "industry_code": str(code),
            "page": "1",
            "limit": "200",
        }
        for code in GVA_CODES
    ]
    # Nine series of 17 quarters each, Q1 2022-23 to Q1 2026-27.
    assert (result.rows_changed, harness.count(MacroSeries)) == (153, 9)
    manufacturing = harness.series(Source.MOSPI, gva_series_code(3))
    assert (
        manufacturing.name,
        manufacturing.unit,
        manufacturing.frequency,
        manufacturing.year_start_month,
        manufacturing.geography,
    ) == (
        "Real GVA, Manufacturing",
        "₹ crore at 2022-23 prices",
        MacroFrequency.QUARTERLY,
        4,
        "IND",
    )
    # Q4 of 2025-26 is January to March 2026.
    (q4,) = harness.observations(manufacturing.id, date(2026, 1, 1))
    assert (q4.value, q4.known_from) == (Decimal("1347502"), MONDAY)
    assert harness.observations(manufacturing.id, date(2022, 4, 1))[0].value == Decimal("747011")
    total = harness.series(Source.MOSPI, gva_series_code(15))
    assert total.name == "Real GVA, Total Gross Value Added"
    assert harness.observations(total.id, date(2026, 4, 1))[0].value == Decimal("7382453")
    with Session(harness.engine) as session:
        for code, request in zip(GVA_CODES, requests, strict=True):
            series = harness.series(Source.MOSPI, gva_series_code(code))
            (artifact_id,) = session.scalars(
                select(MacroObservation.raw_artifact_id)
                .where(MacroObservation.series_id == series.id)
                .group_by(MacroObservation.raw_artifact_id)
            ).all()
            artifact = session.get_one(RawArtifact, artifact_id)
            assert (artifact.source, artifact.name) == (Source.MOSPI, str(request.url))
            assert harness.store.read(artifact.sha256) == harness.sources.gva[(code, 1)]


def test_gva_rereads_every_quarter_and_an_unchanged_repeat_adds_nothing(harness: Harness) -> None:
    harness.sources.gva = gva_pages()
    harness.run("macro_mospi_gva", ingest_mospi_gva)

    again = harness.run("macro_mospi_gva", ingest_mospi_gva)

    assert (again.status, again.rows_changed) == (JobStatus.SUCCEEDED, 0)
    requests = harness.requests_to(GVA_PATH)
    assert len(requests) == 18
    assert [r.url.params["industry_code"] for r in requests[9:]] == [str(c) for c in GVA_CODES]
    assert not [request for request in requests if "year" in request.url.params]
    assert harness.count(MacroObservation) == 153


def test_a_revised_oldest_gva_quarter_adds_one_row_from_its_own_response(
    harness: Harness,
) -> None:
    harness.sources.gva = gva_pages()
    harness.run("macro_mospi_gva", ingest_mospi_gva)
    harness.sources.gva[(1, 1)] = revised_gva(1, "2022-23", "Q1", "1068730")

    result = harness.run("macro_mospi_gva", ingest_mospi_gva)

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1)
    agriculture = harness.series(Source.MOSPI, gva_series_code(1))
    first, second = harness.observations(agriculture.id, date(2022, 4, 1))
    assert (first.value, second.value) == (Decimal("1068722"), Decimal("1068730"))
    assert first.known_from < second.known_from
    assert first.raw_artifact_id != second.raw_artifact_id
    with Session(harness.engine) as session:
        artifact = session.get_one(RawArtifact, second.raw_artifact_id)
    assert "industry_code=1&" in artifact.name
    assert harness.store.read(artifact.sha256) == harness.sources.gva[(1, 1)]
    assert harness.count(MacroObservation) == 154


def test_a_failed_ninth_gva_request_keeps_none_of_the_run(harness: Harness) -> None:
    harness.sources.gva = gva_pages()
    harness.run("macro_mospi_gva", ingest_mospi_gva)
    harness.sources.gva[(1, 1)] = revised_gva(1, "2022-23", "Q1", "1068730")
    harness.sources.gva[(15, 1)] = b'{"msg": "Too many requests.", "statusCode": false}'

    result = harness.run("macro_mospi_gva", ingest_mospi_gva)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "MOSPI error: Too many requests." in result.error
    assert len(harness.requests_to(GVA_PATH)) == 18
    agriculture = harness.series(Source.MOSPI, gva_series_code(1))
    (kept,) = harness.observations(agriculture.id, date(2022, 4, 1))
    assert kept.value == Decimal("1068722")
    assert (harness.count(MacroObservation), harness.count(RawArtifact)) == (153, 9)


def without_newest_quarter(code: int) -> bytes:
    return wpi_page([row for row in gva_rows(code) if row["year"] != "2026-27"])


def with_repeated_quarter(code: int) -> bytes:
    rows = gva_rows(code)
    return wpi_page([*rows, rows[0] | {"constant_price": "192000"}])


@pytest.mark.parametrize(
    ("code", "body", "reason"),
    [
        pytest.param(
            15,
            b'{"msg": "Too many requests.", "statusCode": false, "retryAfter": 60}',
            "MOSPI error: Too many requests.",
            id="ninth-refused",
        ),
        pytest.param(9, NO_DATA, "No Data Found", id="no-data"),
        pytest.param(
            6,
            wpi_page(GVA_ROWS),
            "row has industry 'Agriculture, Livestock, Forestry and Fishing', not 'Trade, Hotels",
            id="industry-filter-ignored",
        ),
        pytest.param(
            4,
            with_repeated_quarter(4),
            "MOSPI sent Electricity, Gas, Water Supply & Other Utility Services GVA for Apr 2026 "
            "twice",
            id="repeated-quarter",
        ),
        pytest.param(
            2,
            wpi_page(gva_rows(2), total_records=18),
            "MOSPI listed 18 Mining and Quarrying GVA rows but sent 17",
            id="short-of-its-count",
        ),
        pytest.param(
            12,
            without_newest_quarter(12),
            "MOSPI GVA for Public Administration, Defence & Other Services has quarters [] and "
            "lacks ['2026-04-01']",
            id="fewer-quarters",
        ),
        pytest.param(
            5,
            wpi_page([row | {"revision": "Provisional Estimates"} for row in gva_rows(5)]),
            "row has revision 'Provisional Estimates', not None",
            id="estimate-label",
        ),
    ],
)
def test_gva_that_does_not_add_up_fails_the_run_and_stores_nothing(
    harness: Harness, code: int, body: bytes, reason: str
) -> None:
    harness.sources.gva = gva_pages() | {(code, 1): body}

    result = harness.run("macro_mospi_gva", ingest_mospi_gva)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert reason in result.error
    assert (
        harness.count(MacroSeries),
        harness.count(MacroObservation),
        harness.count(RawArtifact),
    ) == (0, 0, 0)


def test_a_source_that_sends_html_fails_the_run_and_stores_nothing(harness: Harness) -> None:
    harness.sources.fail_with = httpx2.Response(
        200, content=b"<html>Access Denied</html>", headers={"Content-Type": "text/html"}
    )

    result = harness.run("macro_imf", ingest_imf)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "not JSON" in result.error
    assert harness.count(MacroSeries) == 0


def test_a_refused_request_fails_the_run_with_the_status(harness: Harness) -> None:
    harness.sources.fail_with = httpx2.Response(403)

    result = harness.run("macro_world_bank", ingest_world_bank)

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "HTTP 403" in result.error


def fred(key: str) -> Ingest:
    def ingest(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
        return ingest_fred(context, client, store, key)

    return ingest


def test_fred_stores_monthly_averages_without_the_key_anywhere(harness: Harness) -> None:
    result = harness.run("macro_fred", fred(FRED_KEY))

    assert result.status is JobStatus.SUCCEEDED, result.error
    ten_year = harness.series(Source.FRED, "DGS10")
    assert (ten_year.name, ten_year.geography, ten_year.frequency) == (
        "US 10-year Treasury yield",
        "USA",
        MacroFrequency.MONTHLY,
    )
    (october,) = harness.observations(ten_year.id, date(2026, 10, 1))
    assert october.value == Decimal("5.13")
    assert harness.observations(ten_year.id, date(2026, 11, 1)) == []
    request = harness.sources.requests[0]
    assert request.url.params["frequency"] == "m"
    with Session(harness.engine) as session:
        names = list(session.scalars(select(RawArtifact.name)))
    assert names
    assert not [name for name in names if FRED_KEY in name or "api_key" in name]


def test_a_refused_fred_key_fails_the_run_without_showing_the_key(harness: Harness) -> None:
    result = harness.run("macro_fred", fred("0" * 32))

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "The api_key is invalid" in result.error
    assert "0" * 32 not in result.error


def test_the_fred_job_fails_clearly_without_a_key_file(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FRED_API_KEY_FILE", raising=False)
    runner = Runner(harness.engine, clock=harness.clock)

    result = runner.run_now(JOBS["macro_fred"])

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "FRED_API_KEY_FILE is not set" in result.error
    assert harness.sources.requests == []
