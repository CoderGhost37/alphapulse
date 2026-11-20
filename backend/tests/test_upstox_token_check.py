"""The daily Upstox token check. Tokens here are fakes from `fake_jwt`; Upstox is a
MockTransport.
"""

import base64
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_upstox_client import error_body, fake_jwt, status_body

from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import JobRun, ProviderStatus
from alphapulse.models.enums import JobStatus, LoginStatus
from alphapulse.settings import Settings
from alphapulse.upstox.errors import UpstoxLoginUnreadableError
from alphapulse.upstox.login import login_expiry
from alphapulse.upstox.token_check import expiry_status, run_check

# Friday 20 Nov 2026, 07:00 IST, the job's slot.
SLOT = datetime(2026, 11, 20, 7, 0, tzinfo=IST)
# Upstox's Analytics Tokens expire at 03:30 IST.
EXPIRY_TIME = (3, 30)
JSON = {"Content-Type": "application/json"}


def expiring_in(days: int, hour: int = EXPIRY_TIME[0], minute: int = EXPIRY_TIME[1]) -> datetime:
    return (SLOT + timedelta(days=days)).replace(hour=hour, minute=minute)


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


# exp decoding


def test_the_expiry_is_read_from_the_payload_without_a_signature_check() -> None:
    expires = expiring_in(287)
    assert login_expiry(f"{fake_jwt(expires)}\n") == expires


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", "does not hold a JWT"),
        ("not a jwt", "does not hold a JWT"),
        ("a.b", "does not hold a JWT"),
        ("a.b.c.d", "does not hold a JWT"),
        ("header..signature", "does not hold a JWT"),
        ("header.a.signature", "not base64url-encoded JSON"),
        (f"header.{b64(b'not json')}.signature", "not base64url-encoded JSON"),
        (f"header.{b64(bytes([0xFF, 0xFE]))}.signature", "not base64url-encoded JSON"),
        (f"header.{b64(b'[1]')}.signature", "has no exp claim"),
        (f"header.{b64(json.dumps({'sub': 'x'}).encode())}.signature", "has no exp claim"),
        (f"header.{b64(json.dumps({'exp': '1'}).encode())}.signature", "not a whole number"),
        (f"header.{b64(json.dumps({'exp': True}).encode())}.signature", "not a whole number"),
        (f"header.{b64(json.dumps({'exp': 1.5}).encode())}.signature", "not a whole number"),
        (f"header.{b64(json.dumps({'exp': 10**20}).encode())}.signature", "out of range"),
    ],
)
def test_text_without_a_readable_expiry_says_why(text: str, reason: str) -> None:
    with pytest.raises(UpstoxLoginUnreadableError, match=reason):
        login_expiry(text)


# Status by days to expiry


@pytest.mark.parametrize(
    ("expires", "status"),
    [
        (expiring_in(15), LoginStatus.OK),
        (expiring_in(14), LoginStatus.EXPIRING),
        (expiring_in(3), LoginStatus.EXPIRING),
        (expiring_in(1), LoginStatus.EXPIRING),
        # The expiry day: gone at 03:30, still good until a later hour.
        (expiring_in(0), LoginStatus.EXPIRED),
        (expiring_in(0, 23, 0), LoginStatus.EXPIRING),
        (expiring_in(-1), LoginStatus.EXPIRED),
    ],
)
def test_the_status_follows_the_days_left(expires: datetime, status: LoginStatus) -> None:
    assert expiry_status(expires, SLOT) is status


# The job


class FakeUpstox:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.answer: Callable[[httpx2.Request], httpx2.Response] = lambda _: httpx2.Response(
            200, content=status_body(), headers=JSON
        )

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.answer(request)


class Harness:
    def __init__(self, engine: Engine, tmp_path: Path) -> None:
        self.engine = engine
        self.login = tmp_path / "upstox_analytics_token"
        self.token = fake_jwt(expiring_in(287))
        self.login.write_text(f"{self.token}\n")
        self.settings = Settings(upstox_analytics_token_file=self.login)
        self.upstox = FakeUpstox()

    def write(self, expires: datetime) -> None:
        self.token = fake_jwt(expires)
        self.login.write_text(f"{self.token}\n")

    def run(self) -> RunResult:
        def body(context: JobContext) -> int:
            return run_check(context, self.settings, transport=httpx2.MockTransport(self.upstox))

        job = JOBS["upstox_token_check"]
        runner = Runner(self.engine, clock=FakeClock(SLOT, step=timedelta(0)))
        return runner.run_now(Job(job.name, "test", job.schedule, body))

    def stored(self) -> ProviderStatus:
        with Session(self.engine) as session:
            row = session.scalars(select(ProviderStatus)).one()
            session.expunge(row)
            return row

    def paths(self) -> list[str]:
        return [request.url.path for request in self.upstox.requests]


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def test_the_job_runs_daily_at_seven_in_ist_and_catches_up() -> None:
    job = JOBS["upstox_token_check"]
    slot = job.trigger.get_next_fire_time(None, SLOT - timedelta(minutes=1))
    assert slot == SLOT
    assert job.trigger.get_next_fire_time(slot, slot + timedelta(seconds=1)) == slot + timedelta(
        days=1
    )
    assert (job.catch_up, job.trading_days_only) == (timedelta(hours=12), False)


def test_a_working_token_is_ok_after_one_market_status_read(harness: Harness) -> None:
    result = harness.run()

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1)
    assert harness.paths() == ["/v2/market/status/NSE"]
    assert harness.upstox.requests[0].method == "GET"
    row = harness.stored()
    assert (row.status, row.http_status, row.detail) == (LoginStatus.OK, 200, None)
    assert row.expires_at == expiring_in(287)
    assert row.checked_at == SLOT


def test_a_second_check_replaces_the_first(harness: Harness) -> None:
    harness.run()
    harness.write(expiring_in(10))
    harness.run()
    row = harness.stored()
    assert (row.status, row.expires_at) == (LoginStatus.EXPIRING, expiring_in(10))


@pytest.mark.parametrize("days", [14, 3, 1])
def test_reminder_days_warn_and_the_run_still_succeeds(
    harness: Harness, caplog: pytest.LogCaptureFixture, days: int
) -> None:
    harness.write(expiring_in(days, 23, 0))
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.token_check"):
        result = harness.run()

    assert result.status is JobStatus.SUCCEEDED
    assert harness.stored().status is LoginStatus.EXPIRING
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert f"in {days} day" in warning.getMessage()
    assert "replace the token file" in warning.getMessage()


@pytest.mark.parametrize("days", [13, 4, 2])
def test_other_days_inside_the_window_do_not_warn(
    harness: Harness, caplog: pytest.LogCaptureFixture, days: int
) -> None:
    harness.write(expiring_in(days, 23, 0))
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.token_check"):
        harness.run()
    assert harness.stored().status is LoginStatus.EXPIRING
    assert not [r for r in caplog.records if r.levelno == logging.WARNING]


def test_the_expiry_day_warns_and_an_expired_token_fails_without_a_request(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.write(expiring_in(0))
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.token_check"):
        result = harness.run()

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "expired" in result.error
    assert harness.paths() == []
    row = harness.stored()
    assert (row.status, row.http_status) == (LoginStatus.EXPIRED, None)
    assert row.detail == "It expired on 20 Nov 2026 03:30 IST."
    assert any("today" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


@pytest.mark.parametrize("http_status", [401, 403])
def test_a_token_upstox_refuses_is_rejected_and_fails_the_run(
    harness: Harness, http_status: int
) -> None:
    harness.upstox.answer = lambda _: httpx2.Response(
        http_status, content=error_body("UDAPI100050", "Invalid token used to access API")
    )
    result = harness.run()

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "rejected" in result.error
    assert harness.paths() == ["/v2/market/status/NSE"]
    row = harness.stored()
    assert (row.status, row.http_status) == (LoginStatus.REJECTED, http_status)
    assert row.expires_at == expiring_in(287)


def test_upstox_failing_to_answer_leaves_the_token_unconfirmed(harness: Harness) -> None:
    harness.upstox.answer = lambda _: httpx2.Response(503, content=b"down")
    result = harness.run()

    assert result.status is JobStatus.FAILED
    row = harness.stored()
    assert (row.status, row.http_status) == (LoginStatus.UNCONFIRMED, 503)
    assert row.detail == "GET /v2/market/status/NSE answered HTTP 503"


def test_a_network_error_leaves_the_token_unconfirmed_without_a_status(harness: Harness) -> None:
    def unreachable(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route", request=request)

    harness.upstox.answer = unreachable
    assert harness.run().status is JobStatus.FAILED
    row = harness.stored()
    assert (row.status, row.http_status) == (LoginStatus.UNCONFIRMED, None)


def test_a_missing_file_is_missing_and_sends_nothing(harness: Harness) -> None:
    harness.login.unlink()
    result = harness.run()

    assert result.status is JobStatus.FAILED
    assert harness.paths() == []
    row = harness.stored()
    assert (row.status, row.expires_at, row.http_status) == (LoginStatus.MISSING, None, None)
    assert row.detail == f"There is no file at {harness.login}."


def test_no_file_setting_is_missing(harness: Harness) -> None:
    harness.settings = Settings(upstox_analytics_token_file=None)
    assert harness.run().status is JobStatus.FAILED
    row = harness.stored()
    assert (row.status, row.detail) == (
        LoginStatus.MISSING,
        "UPSTOX_ANALYTICS_TOKEN_FILE is not set.",
    )


def test_a_file_without_a_jwt_is_unreadable_and_sends_nothing(harness: Harness) -> None:
    harness.login.write_text("pasted the wrong thing\n")
    assert harness.run().status is JobStatus.FAILED
    assert harness.paths() == []
    row = harness.stored()
    assert (row.status, row.detail) == (
        LoginStatus.UNREADABLE,
        "The Upstox login file does not hold a JWT.",
    )


def test_no_part_of_the_token_reaches_the_logs_the_row_or_the_run(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    # Upstox echoing the bearer back is the worst case for what reaches the row and the logs.
    harness.upstox.answer = lambda request: httpx2.Response(
        401, content=error_body("UDAPI100050", f"bad {request.headers['Authorization']}")
    )
    stored: list[str] = []

    def snapshot() -> None:
        with Session(harness.engine) as session:
            stored.extend(repr(vars(row)) for row in session.scalars(select(ProviderStatus)))
            stored.extend(repr(vars(run)) for run in session.scalars(select(JobRun)))

    first = harness.token
    with caplog.at_level(logging.DEBUG):
        assert harness.run().status is JobStatus.FAILED
        snapshot()
        harness.write(expiring_in(3, 23, 0))
        harness.upstox.answer = lambda _: httpx2.Response(200, content=status_body())
        assert harness.run().status is JobStatus.SUCCEEDED
        snapshot()

    logged = [caplog.text] + [repr(vars(record)) for record in caplog.records]
    for token in (first, harness.token):
        for part in token.split("."):
            for text in stored + logged:
                assert part not in text
