"""The macro jobs end to end against Postgres, with each source played by a mock transport."""

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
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
    ingest_mospi_iip,
    ingest_world_bank,
)
from alphapulse.models import MacroObservation, MacroSeries, RawArtifact
from alphapulse.models.enums import JobStatus, MacroFrequency, Source
from alphapulse.raw_store import RawStore

FIXTURES = Path(__file__).parent / "fixtures" / "macro"
WORLD_BANK = (FIXTURES / "wb-gdp-ind.json").read_bytes()
IMF = (FIXTURES / "imf-ngdp-rpch.json").read_bytes()
FRED = (FIXTURES / "fred-dgs10-monthly.json").read_bytes()
FRED_KEY = "fred-test-key"
MOSPI = json.loads((FIXTURES / "mospi-iip-2026.json").read_bytes())
MONDAY = datetime(2026, 11, 16, 6, 15, tzinfo=IST)
JSON = {"Content-Type": "application/json;charset=utf-8"}

Ingest = Callable[[JobContext, httpx2.Client, RawStore], int]


def imf_body(indicator: str, values: dict[str, dict[str, float]] | None = None) -> bytes:
    data = json.loads(IMF)
    series = data["values"].pop("NGDP_RPCH")
    data["values"][indicator] = values if values is not None else series
    return json.dumps(data).encode()


class FakeSources:
    """Answers each source's URL from fixtures. Tests swap bodies to publish revisions."""

    def __init__(self) -> None:
        self.world_bank = WORLD_BANK
        self.imf = {
            indicator.code: imf_body(indicator.code) for indicator in catalogue.IMF_INDICATORS
        }
        # MOSPI pages by (year, page); a year with no entry answers an empty page.
        self.mospi: dict[tuple[int, int], dict[str, object]] = {}
        self.requests: list[httpx2.Request] = []
        self.fail_with: httpx2.Response | None = None

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.fail_with is not None:
            return self.fail_with
        host, path = request.url.host, request.url.path
        if host == "api.worldbank.org":
            return httpx2.Response(200, content=self.world_bank, headers=JSON)
        if host == "www.imf.org":
            return httpx2.Response(200, content=self.imf[path.rsplit("/", 1)[1]], headers=JSON)
        if host == "api.stlouisfed.org":
            if request.url.params.get("api_key") != FRED_KEY:
                body = {"error_code": 400, "error_message": "Bad Request.  The api_key is invalid."}
                return httpx2.Response(400, content=json.dumps(body).encode(), headers=JSON)
            return httpx2.Response(200, content=FRED, headers=JSON)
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

    def count(self, model: type[MacroObservation] | type[MacroSeries]) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def test_the_macro_jobs_are_scheduled_with_catch_up() -> None:
    for name in ("macro_world_bank", "macro_imf", "macro_mospi_iip"):
        assert JOBS[name].catch_up is not None
    slot = JOBS["macro_mospi_iip"].trigger.get_next_fire_time(None, MONDAY)
    assert slot is not None
    assert slot.astimezone(IST).strftime("%a %H:%M") == "Mon 19:00"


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


def test_imf_keeps_projections_per_country_and_names_the_world_wld(harness: Harness) -> None:
    result = harness.run("macro_imf", ingest_imf)

    assert result.status is JobStatus.SUCCEEDED, result.error
    india = harness.series(Source.IMF, "NGDP_RPCH:IND")
    (point,) = harness.observations(india.id, date(2026, 1, 1))
    assert point.value == Decimal("7")
    assert harness.series(Source.IMF, "NGDP_RPCH:WEOWORLD").geography == "WLD"
    # China is in the catalogue but not in the fixture, so its series exists and stays empty.
    china = harness.series(Source.IMF, "NGDP_RPCH:CHN")
    assert harness.observations(china.id, date(2026, 1, 1)) == []
    assert len(harness.sources.requests) == len(catalogue.IMF_INDICATORS)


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
