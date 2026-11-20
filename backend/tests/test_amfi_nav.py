"""The `amfi_nav` job end to end against Postgres, with AMFI played by a mock transport."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest
from conftest import FakeClock
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.amfi.http import USER_AGENT, amfi_client
from alphapulse.amfi.nav_job import ingest_navall
from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import AmfiNavFetch, AuditLog, NavSnapshot, RawArtifact, Scheme
from alphapulse.models.enums import JobStatus, Source
from alphapulse.raw_store import RawStore

FIXTURE = (Path(__file__).parent / "fixtures" / "amfi" / "navall-sample.txt").read_bytes()
# Monday 16 Nov 2026, 10:30 IST: Friday 13 Nov is the business day whose NAVs are due.
MONDAY_MORNING = datetime(2026, 11, 16, 10, 30, tzinfo=IST)
LAST_MODIFIED = "Mon, 16 Nov 2026 09:24:31 GMT"
SCHEMES_IN_FIXTURE = 149
NAVS_IN_FIXTURE = 128  # 149 rows less 21 zero NAVs


class FakeAmfi:
    """Serves one NAVAll.txt body and answers a matching If-None-Match with 304."""

    def __init__(
        self,
        body: bytes = FIXTURE,
        *,
        honours_conditional: bool = True,
        content_type: str = "text/plain",
    ) -> None:
        self.body = body
        self.content_type = content_type
        self.version = 1
        self.honours_conditional = honours_conditional
        self.requests: list[httpx2.Request] = []

    def publish(self, body: bytes) -> None:
        self.body = body
        self.version += 1

    @property
    def etag(self) -> str:
        return f'"v{self.version}"'

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.honours_conditional and request.headers.get("If-None-Match") == self.etag:
            return httpx2.Response(304, headers={"ETag": self.etag})
        return httpx2.Response(
            200,
            content=self.body,
            headers={
                "Content-Type": self.content_type,
                "ETag": self.etag,
                "Last-Modified": LAST_MODIFIED,
            },
        )


def edited(old: str, new: str) -> bytes:
    assert FIXTURE.count(old.encode()) == 1
    return FIXTURE.replace(old.encode(), new.encode())


class Harness:
    def __init__(self, engine: Engine, root: Path, amfi: FakeAmfi) -> None:
        self.engine = engine
        self.store = RawStore(root)
        self.amfi = amfi
        self.runner = Runner(engine, clock=FakeClock(MONDAY_MORNING))

    def run(self) -> RunResult:
        def body(context: JobContext) -> int:
            with amfi_client(httpx2.MockTransport(self.amfi)) as client:
                return ingest_navall(context, client, self.store)

        return self.runner.run_now(Job("amfi_nav", "test", JOBS["amfi_nav"].schedule, body))

    def fetches(self) -> list[AmfiNavFetch]:
        with Session(self.engine) as session:
            return list(session.scalars(select(AmfiNavFetch).order_by(AmfiNavFetch.id)))

    def count(self, model: type[Any]) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(model)) or 0

    def nav(self, code: int, day: date) -> NavSnapshot:
        with Session(self.engine) as session:
            return session.scalars(
                select(NavSnapshot)
                .join(Scheme)
                .where(Scheme.amfi_code == code, NavSnapshot.nav_date == day)
            ).one()

    def audits(self) -> list[AuditLog]:
        with Session(self.engine) as session:
            return list(session.scalars(select(AuditLog).order_by(AuditLog.id)))


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path, FakeAmfi())


def test_the_job_is_scheduled_at_the_four_ist_slots_with_catch_up() -> None:
    job = JOBS["amfi_nav"]
    slots = []
    at = datetime(2026, 11, 16, 12, 0, tzinfo=IST)
    for _ in range(4):
        slot = job.trigger.get_next_fire_time(None, at)
        assert slot is not None
        slots.append(slot.astimezone(IST).strftime("%a %H:%M"))
        at = slot.replace(second=1)
    assert slots == ["Mon 21:30", "Mon 23:30", "Tue 07:30", "Tue 10:30"]
    assert job.catch_up is not None


def test_a_first_fetch_keeps_the_file_and_stores_every_scheme_and_nonzero_nav(
    harness: Harness, tmp_path: Path
) -> None:
    result = harness.run()

    assert result.status is JobStatus.SUCCEEDED, result.error
    # Each scheme, each nonzero NAV and each scheme's tax class.
    assert result.rows_changed == 2 * SCHEMES_IN_FIXTURE + NAVS_IN_FIXTURE
    assert harness.count(Scheme) == SCHEMES_IN_FIXTURE
    assert harness.count(NavSnapshot) == NAVS_IN_FIXTURE
    sha256 = hashlib.sha256(FIXTURE).hexdigest()
    assert (tmp_path / sha256[:2] / sha256).read_bytes() == FIXTURE
    with Session(harness.engine) as session:
        artifact = session.scalars(select(RawArtifact)).one()
        artifact_ids = set(session.scalars(select(NavSnapshot.raw_artifact_id)))
    assert (artifact.source, artifact.sha256, artifact.size_bytes) == (
        Source.AMFI,
        sha256,
        len(FIXTURE),
    )
    assert artifact_ids == {artifact.id}
    (fetch,) = harness.fetches()
    assert (fetch.job_run_id, fetch.http_status, fetch.raw_artifact_id) == (
        result.run_id,
        200,
        artifact.id,
    )
    assert fetch.data_rows == SCHEMES_IN_FIXTURE
    assert fetch.problems == {"invalid_isin": 5, "zero_nav": 21}
    assert fetch.last_modified == datetime(2026, 11, 16, 9, 24, 31, tzinfo=UTC)
    assert fetch.newest_nav_date == date(2026, 11, 15)
    assert fetch.business_date == date(2026, 11, 16)
    assert harness.amfi.requests[0].headers["User-Agent"] == USER_AGENT
    assert harness.nav(135762, date(2026, 11, 13)).nav == Decimal("31.0814")


def test_zero_nav_schemes_are_stored_without_a_nav(harness: Harness) -> None:
    harness.run()
    with Session(harness.engine) as session:
        franklin = session.scalars(select(Scheme).where(Scheme.amfi_code == 148304)).one()
        navs = session.scalar(select(func.count()).where(NavSnapshot.scheme_id == franklin.id))
    assert (franklin.amc, franklin.category) == (
        "Franklin Templeton Mutual Fund",
        "Debt Scheme - Credit Risk Fund",
    )
    assert navs == 0


def test_an_unchanged_file_is_a_304_that_changes_nothing_but_is_recorded(
    harness: Harness,
) -> None:
    harness.run()
    second = harness.run()

    assert (second.status, second.rows_changed) == (JobStatus.SUCCEEDED, 0)
    conditional = harness.amfi.requests[1].headers
    assert conditional["If-None-Match"] == '"v1"'
    assert conditional["If-Modified-Since"] == LAST_MODIFIED
    first_fetch, second_fetch = harness.fetches()
    assert (second_fetch.http_status, second_fetch.raw_artifact_id) == (304, None)
    assert second_fetch.last_modified == first_fetch.last_modified
    assert second_fetch.checks["row_count"]["outcome"] == "skipped"
    assert second_fetch.checks["freshness"]["outcome"] == "passed"
    assert harness.count(RawArtifact) == 1
    assert harness.count(NavSnapshot) == NAVS_IN_FIXTURE


def test_an_identical_refetch_reuses_the_stored_artifact(clean_ops: Engine, tmp_path: Path) -> None:
    harness = Harness(clean_ops, tmp_path, FakeAmfi(honours_conditional=False))
    harness.run()
    second = harness.run()

    assert second.rows_changed == 0
    first_fetch, second_fetch = harness.fetches()
    assert second_fetch.http_status == 200
    assert second_fetch.raw_artifact_id == first_fetch.raw_artifact_id
    assert harness.count(RawArtifact) == 1
    assert len([path for path in tmp_path.rglob("*") if path.is_file()]) == 1
    assert harness.count(Scheme) == SCHEMES_IN_FIXTURE


def test_a_changed_nav_for_a_stored_date_is_kept_as_an_audited_correction(
    harness: Harness,
) -> None:
    harness.run()
    harness.amfi.publish(edited(";31.0814;13-Nov-2026", ";31.0900;13-Nov-2026"))
    result = harness.run()

    assert result.rows_changed == 1
    corrected = harness.nav(135762, date(2026, 11, 13))
    assert corrected.nav == Decimal("31.0900")
    assert corrected.raw_artifact_id == harness.fetches()[1].raw_artifact_id
    (audit,) = harness.audits()
    assert (audit.actor, audit.action, audit.entity_id) == (
        "amfi_nav",
        "nav_corrected",
        "135762:2026-11-13",
    )
    assert audit.before == {"nav": "31.08140000"}
    assert audit.after == {"nav": "31.09000000", "raw_artifact_id": corrected.raw_artifact_id}


def test_a_renamed_scheme_is_updated_with_an_audit_entry(harness: Harness) -> None:
    harness.run()
    harness.amfi.publish(
        edited(
            "135762;INF846K01WO1;-;Axis Children's Fund;",
            "135762;INF846K01WO1;INF846K01WZ9;Axis Childrens Gift Fund;",
        )
    )
    result = harness.run()

    assert result.rows_changed == 1
    (audit,) = harness.audits()
    assert (audit.action, audit.entity_type, audit.entity_id) == (
        "scheme_changed",
        "scheme",
        "135762",
    )
    assert audit.before == {"name": "Axis Children's Fund", "isin_reinvestment": None}
    assert audit.after == {"name": "Axis Childrens Gift Fund", "isin_reinvestment": "INF846K01WZ9"}


def test_a_large_one_day_move_is_stored_and_flagged(harness: Harness) -> None:
    harness.run()
    harness.amfi.publish(edited(";31.0814;13-Nov-2026", ";40.0000;16-Nov-2026"))
    harness.run()

    assert harness.nav(135762, date(2026, 11, 16)).nav == Decimal("40.0000")
    check = harness.fetches()[1].checks["nav_moves"]
    assert (check["outcome"], check["details"]["flagged"]) == ("failed", 1)
    assert check["details"]["largest"][0]["amfi_code"] == 135762
    assert check["details"]["largest"][0]["change"] == "0.2869"


def test_a_changed_header_fails_the_run_and_stores_nothing(harness: Harness) -> None:
    harness.amfi.publish(FIXTURE.replace(b"Scheme Name", b"Name"))
    result = harness.run()

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "NAVAll.txt header changed" in result.error
    assert "The file is at" in result.error
    assert harness.count(Scheme) == 0
    assert harness.fetches() == []


def test_an_html_page_in_place_of_the_file_fails_the_run(clean_ops: Engine, tmp_path: Path) -> None:
    page = FakeAmfi(b"<html>Object moved</html>", content_type="text/html")

    result = Harness(clean_ops, tmp_path, page).run()

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "HTML page" in result.error
