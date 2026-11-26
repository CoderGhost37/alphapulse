"""The history backfill against Postgres, with AMFI played by a mock transport."""

import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import httpx2
import pytest
from conftest import host_limit
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.amfi.backfill import MAX_WINDOW, Scope, WindowOutcome, backfill, plan_windows
from alphapulse.amfi.http import amfi_client
from alphapulse.amfi.parse import HISTORY, parse
from alphapulse.amfi.store import Authority, write_rows
from alphapulse.models import AmfiHistoryWindow, AuditLog, NavSnapshot, Scheme
from alphapulse.models.enums import HistoryWindowStatus, Source
from alphapulse.raw_store import RawStore

FIXTURE = (Path(__file__).parent / "fixtures" / "amfi" / "history-sample.txt").read_bytes()
CLI = str(Path(sys.executable).parent / "alphapulse")
NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
# 97 days, so two windows: 1 Aug to 29 Oct, then 30 Oct to 5 Nov.
SCOPE = Scope(amc_id=3, start=date(2026, 8, 1), end=date(2026, 11, 5))


class FakeHistory:
    """Serves the history fixture, or AMFI's 302 for the windows named in `refuse`."""

    def __init__(
        self, refuse: frozenset[str] = frozenset(), content_type: str = "text/plain"
    ) -> None:
        self.refuse = refuse
        self.content_type = content_type
        self.requests: list[httpx2.Request] = []

    def windows(self) -> list[tuple[str, str, str]]:
        return [
            (r.url.params["frmdt"], r.url.params["todt"], r.url.params["mf"]) for r in self.requests
        ]

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.params["frmdt"] in self.refuse:
            return httpx2.Response(
                302,
                content=b"<html><head><title>Object moved</title></head></html>",
                headers={
                    "Location": "https://www.amfiindia.com/net-asset-value/nav-download",
                    "Content-Type": "text/html",
                },
            )
        return httpx2.Response(200, content=FIXTURE, headers={"Content-Type": self.content_type})


class Backfill:
    def __init__(self, engine: Engine, root: Path) -> None:
        self.engine = engine
        self.store = RawStore(root)
        self.sleeps: list[float] = []

    def run(self, amfi: FakeHistory, scope: Scope = SCOPE) -> list[WindowOutcome]:
        with (
            self.engine.connect() as connection,
            Session(bind=connection) as session,
            amfi_client(httpx2.MockTransport(amfi)) as client,
        ):
            return backfill(
                session,
                scope,
                client=client,
                store=self.store,
                clock=lambda: NOW,
                sleep=self.sleeps.append,
                delay_seconds=5.0,
            )

    def navs(self) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(NavSnapshot)) or 0


@pytest.fixture
def runner(clean_ops: Engine, tmp_path: Path) -> Iterator[Backfill]:
    yield Backfill(clean_ops, tmp_path)


def test_windows_cover_the_range_in_at_most_90_inclusive_days() -> None:
    windows = list(plan_windows(date(2026, 1, 1), date(2026, 12, 31)))

    assert windows[0][0] == date(2026, 1, 1)
    assert windows[-1][1] == date(2026, 12, 31)
    assert all(last - first < MAX_WINDOW for first, last in windows)
    assert all(b[0] - a[1] == timedelta(days=1) for a, b in pairwise(windows))
    assert list(plan_windows(date(2026, 11, 5), date(2026, 11, 5))) == [
        (date(2026, 11, 5), date(2026, 11, 5))
    ]


def test_a_backfill_fetches_each_window_once_spaced_by_the_delay(runner: Backfill) -> None:
    amfi = FakeHistory()
    outcomes = runner.run(amfi)

    assert amfi.windows() == [
        ("01-Aug-2026", "29-Oct-2026", "3"),
        ("30-Oct-2026", "05-Nov-2026", "3"),
    ]
    assert runner.sleeps == [5.0]
    assert [(o.status, o.fetched) for o in outcomes] == [(HistoryWindowStatus.DONE, True)] * 2
    assert outcomes[0].rows_changed == 8 + 29
    assert outcomes[1].rows_changed == 0
    assert runner.navs() == 29


def test_a_scheme_filter_stores_only_those_schemes(runner: Backfill) -> None:
    runner.run(FakeHistory(), Scope(3, date(2026, 11, 1), date(2026, 11, 5), (148921,)))

    with Session(runner.engine) as session:
        stored = session.execute(
            select(Scheme.amfi_code, func.count()).join(NavSnapshot).group_by(Scheme.amfi_code)
        ).all()
    assert [tuple(row) for row in stored] == [(148921, 4)]


def test_an_html_redirect_fails_the_window_and_a_rerun_resumes_after_the_done_one(
    runner: Backfill,
) -> None:
    refusing = FakeHistory(refuse=frozenset({"30-Oct-2026"}))
    first = runner.run(refusing)

    assert [o.status for o in first] == [HistoryWindowStatus.DONE, HistoryWindowStatus.FAILED]
    assert first[1].error is not None
    assert "redirected" in first[1].error
    with Session(runner.engine) as session:
        failed = session.scalars(
            select(AmfiHistoryWindow).where(AmfiHistoryWindow.status == "failed")
        ).one()
    assert (failed.from_date, failed.attempts) == (date(2026, 10, 30), 1)

    serving = FakeHistory()
    second = runner.run(serving)

    assert serving.windows() == [("30-Oct-2026", "05-Nov-2026", "3")]
    assert runner.sleeps == [5.0]
    assert [(o.status, o.fetched) for o in second] == [
        (HistoryWindowStatus.DONE, False),
        (HistoryWindowStatus.DONE, True),
    ]
    with Session(runner.engine) as session:
        retried = session.get_one(AmfiHistoryWindow, failed.id)
    assert (retried.status, retried.attempts, retried.error) == (
        HistoryWindowStatus.DONE,
        2,
        None,
    )


def test_the_text_file_is_stored_even_when_amfi_calls_it_html(runner: Backfill) -> None:
    outcomes = runner.run(FakeHistory(content_type="text/html; charset=utf-8"))

    assert [o.status for o in outcomes] == [HistoryWindowStatus.DONE] * 2


def test_history_never_renames_a_scheme_or_overwrites_a_stored_nav(runner: Backfill) -> None:
    daily = FIXTURE.replace(
        b"148921;Aditya Birla Sun Life Multi-Cap Fund-Direct Growth;Direct Plan;GROWTH;"
        b"INF209KB1Y49;;21.91;02-Nov-2026",
        b"148921;Aditya Birla Sun Life Multi-Cap Fund;Direct Plan;GROWTH;"
        b"INF209KB1Y49;;21.95;02-Nov-2026",
    )
    with Session(runner.engine) as session:
        seeded = parse(daily, HISTORY).rows[:1]
        artifact = runner.store.put(
            session,
            source=Source.AMFI,
            name="seed",
            content=daily,
            content_type="text/plain",
            fetched_at=NOW,
        )
        write_rows(
            session,
            seeded,
            artifact_id=artifact.id,
            authority=Authority.LATEST,
            actor="test",
            at=NOW,
        )
        session.commit()

    (outcome,) = runner.run(FakeHistory(), Scope(3, date(2026, 11, 1), date(2026, 11, 5)))

    assert outcome.disagreements == 1
    with Session(runner.engine) as session:
        scheme = session.scalars(select(Scheme).where(Scheme.amfi_code == 148921)).one()
        nav = session.get_one(NavSnapshot, (scheme.id, date(2026, 11, 2)))
        audits = session.scalar(select(func.count()).select_from(AuditLog))
    assert scheme.name == "Aditya Birla Sun Life Multi-Cap Fund"
    assert nav.nav == Decimal("21.95")
    assert audits == 0


def test_the_cli_refuses_an_end_before_the_start() -> None:
    result = subprocess.run(
        [CLI, "amfi", "backfill", "--amc-id", "3", "--from", "2026-11-10", "--to", "2026-11-01"],
        capture_output=True,
        text=True,
        timeout=host_limit(30),
    )
    assert result.returncode == 2
    assert "is before --from" in result.stderr
