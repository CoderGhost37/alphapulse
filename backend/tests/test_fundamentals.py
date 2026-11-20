import json
import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
from fundamental_fakes import FakeFundamentals, Lines, StatementKey, statement
from sqlalchemy import Engine, func, insert, select
from sqlalchemy.orm import Session
from test_upstox_client import fake_jwt

from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import FundamentalSnapshot, Instrument, RawArtifact, UpstoxInstrument
from alphapulse.models.enums import (
    FundamentalLine,
    JobStatus,
    PeriodKind,
    Source,
    StatementBasis,
    UpstoxSegment,
)
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents
from alphapulse.upstox import open_client
from alphapulse.upstox.fundamentals import refresh_all
from alphapulse.upstox.limiter import UPSTOX_WINDOWS, RateLimiter

RELIANCE = "INE002A01018"
HYUNDAI = "INE0V6F01027"
STANDALONE_ONLY = "INE467B01029"
NO_ACCOUNTS = "INE0BV301023"
NOT_ON_UPSTOX = "INE118H01025"
ON_UPSTOX = (RELIANCE, HYUNDAI, STANDALONE_ONLY, NO_ACCOUNTS)
CONSTITUENTS = b"Company Name,Industry,Symbol,Series,ISIN Code\n" + b"".join(
    f"Company {isin},Capital Goods,S{n},EQ,{isin}\n".encode()
    for n, isin in enumerate((*ON_UPSTOX, NOT_ON_UPSTOX))
)
SUNDAY = datetime(2026, 11, 22, 6, 30, tzinfo=IST)

CONSOLIDATED, STANDALONE = StatementBasis.CONSOLIDATED, StatementBasis.STANDALONE
QUARTERLY, YEARLY = PeriodKind.QUARTERLY, PeriodKind.YEARLY
REVENUE, OPERATING, NET = (
    FundamentalLine.REVENUE,
    FundamentalLine.OPERATING_PROFIT,
    FundamentalLine.NET_PROFIT,
)

QUARTERS = {
    "Sep 2026": ("336394", "58012.5", "21350"),
    "Jun 2026": ("316018", "55020", "-120.75"),
    "Mar 2026": ("300100", "50001", "19000"),
    "Dec 2025": ("290000", "49000", "18500"),
}
YEARS = {
    "Mar 2026": ("1200000", "200000", "80000"),
    "Mar 2025": ("1100000", "190000", "75000"),
}


def statements() -> dict[StatementKey, Lines]:
    return {
        (RELIANCE, CONSOLIDATED, QUARTERLY): statement(QUARTERS),
        (RELIANCE, CONSOLIDATED, YEARLY): statement(YEARS),
        # Standalone accounts too, which are never read while consolidated ones exist.
        (RELIANCE, STANDALONE, QUARTERLY): statement({"Sep 2026": ("1", "1", "1")}),
        (HYUNDAI, CONSOLIDATED, QUARTERLY): statement({"Sep 2026": ("17000", "2000", "1300")}),
        (STANDALONE_ONLY, STANDALONE, QUARTERLY): statement({"Jun 2025": ("900", "90", "9")}),
        (STANDALONE_ONLY, STANDALONE, YEARLY): statement({"Mar 2025": ("3600", "360", "36")}),
    }


Stored = dict[
    tuple[StatementBasis, PeriodKind, date, FundamentalLine], list[tuple[datetime, Decimal]]
]


class Harness:
    def __init__(self, engine: Engine, tmp_path: Path) -> None:
        self.engine = engine
        self.store = RawStore(tmp_path / "raw")
        self.upstox = FakeFundamentals(statements())
        self.login = tmp_path / "upstox_analytics_token"
        self.login.write_text(fake_jwt(SUNDAY + timedelta(days=300)))
        with Session(engine) as session, session.begin():
            import_constituents(
                session,
                self.store,
                index_code=NIFTY_500,
                as_of=date(2026, 9, 30),
                file_name="ind_nifty500list.csv",
                content=CONSTITUENTS,
                now=SUNDAY,
            )
            artifact = self.store.put(
                session,
                source=Source.UPSTOX,
                name="catalogue",
                content=b"{}",
                content_type="application/x-ndjson",
                fetched_at=SUNDAY,
            )
            session.execute(
                insert(UpstoxInstrument),
                [
                    {
                        "instrument_key": f"NSE_EQ|{isin}",
                        "segment": UpstoxSegment.NSE_EQ,
                        "isin": isin,
                        "trading_symbol": isin,
                        "name": isin,
                        "series": "EQ",
                        "security_type": None,
                        "first_seen_on": SUNDAY.date(),
                        "raw_artifact_id": artifact.id,
                    }
                    for isin in ON_UPSTOX
                ],
            )

    def run(self, at: datetime) -> RunResult:
        def body(context: JobContext) -> int:
            settings = Settings(upstox_analytics_token_file=self.login)
            limiter = RateLimiter(UPSTOX_WINDOWS, clock=lambda: at, sleep=lambda _: None)
            with open_client(
                settings,
                transport=httpx2.MockTransport(self.upstox),
                limiter=limiter,
                clock=lambda: at,
            ) as client:
                return refresh_all(context, client, self.store)

        self.upstox.requests.clear()
        job = JOBS["fundamentals"]
        clock = FakeClock(at, step=timedelta(0))
        return Runner(self.engine, clock=clock).run_now(Job(job.name, "test", job.schedule, body))

    def stored(self, isin: str) -> Stored:
        row = FundamentalSnapshot
        with Session(self.engine) as session:
            rows = session.execute(
                select(
                    row.basis,
                    row.period_kind,
                    row.period_month,
                    row.line,
                    row.known_from,
                    row.value,
                )
                .join(Instrument, Instrument.id == row.instrument_id)
                .where(Instrument.isin == isin)
                .order_by(row.known_from)
            ).all()
        found: Stored = {}
        for basis, kind, month, line, known_from, value in rows:
            found.setdefault((basis, kind, month, line), []).append((known_from, value))
        return found

    def artifacts(self) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(RawArtifact)) or 0


def as_stored(
    basis: StatementBasis, kind: PeriodKind, lines: Lines, known_from: datetime
) -> Stored:
    months = {"Mar": 3, "Jun": 6, "Sep": 9, "Dec": 12}
    return {
        (basis, kind, date(int(label[4:]), months[label[:3]], 1), line): [
            (known_from, Decimal(value))
        ]
        for line, values in lines.items()
        for label, value in values.items()
    }


def summary(caplog: pytest.LogCaptureFixture) -> dict[str, object]:
    (record,) = [r for r in caplog.records if r.getMessage() == "fundamentals stored"]
    return vars(record)


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def test_each_member_keeps_its_consolidated_statements_or_else_its_standalone_ones(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.fundamentals"):
        result = harness.run(SUNDAY)

    assert result.status is JobStatus.SUCCEEDED
    held = statements()
    assert harness.stored(RELIANCE) == as_stored(
        CONSOLIDATED, QUARTERLY, held[(RELIANCE, CONSOLIDATED, QUARTERLY)], SUNDAY
    ) | as_stored(CONSOLIDATED, YEARLY, held[(RELIANCE, CONSOLIDATED, YEARLY)], SUNDAY)
    assert harness.stored(HYUNDAI) == as_stored(
        CONSOLIDATED, QUARTERLY, held[(HYUNDAI, CONSOLIDATED, QUARTERLY)], SUNDAY
    )
    assert harness.stored(STANDALONE_ONLY) == as_stored(
        STANDALONE, QUARTERLY, held[(STANDALONE_ONLY, STANDALONE, QUARTERLY)], SUNDAY
    ) | as_stored(STANDALONE, YEARLY, held[(STANDALONE_ONLY, STANDALONE, YEARLY)], SUNDAY)
    assert harness.stored(NO_ACCOUNTS) == {}
    assert harness.stored(NOT_ON_UPSTOX) == {}
    assert result.rows_changed == (4 + 2 + 1 + 1 + 1) * 3

    asked = harness.upstox.asked()
    assert (RELIANCE, STANDALONE, QUARTERLY) not in asked
    assert (HYUNDAI, STANDALONE, YEARLY) in asked
    assert {key for key in asked if key[0] == NO_ACCOUNTS} == {
        (NO_ACCOUNTS, basis, kind) for basis in StatementBasis for kind in PeriodKind
    }
    assert not any(key[0] == NOT_ON_UPSTOX for key in asked)
    logged = summary(caplog)
    assert {
        field: logged[field]
        for field in ("members", "with_data", "standalone", "empty", "not_on_upstox")
    } == {"members": 4, "with_data": 3, "standalone": 1, "empty": 1, "not_on_upstox": 1}
    assert (logged["rows"], logged["restated"]) == (result.rows_changed, 0)
    assert logged["requests"] == len(asked) == 2 + 3 + 4 + 4


def test_a_stale_consolidated_statement_is_kept_and_the_standalone_one_is_read_too(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    held = {
        (HYUNDAI, CONSOLIDATED, QUARTERLY): statement({"Mar 2026": ("16000", "1900", "1200")}),
        (HYUNDAI, STANDALONE, QUARTERLY): statement({"Sep 2026": ("17500", "2050", "1350")}),
        (HYUNDAI, CONSOLIDATED, YEARLY): statement(
            {"Mar 2010": ("4000", "400", "40"), "Mar 2009": ("3500", "350", "35")}
        ),
        (HYUNDAI, STANDALONE, YEARLY): statement(
            {"Mar 2026": ("69000", "8000", "5600"), "Mar 2025": ("66000", "7700", "5400")}
        ),
    }
    harness.upstox.statements |= held
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.fundamentals"):
        result = harness.run(SUNDAY)

    assert result.status is JobStatus.SUCCEEDED
    expected: Stored = {}
    for (_, basis, kind), lines in held.items():
        expected |= as_stored(basis, kind, lines, SUNDAY)
    assert harness.stored(HYUNDAI) == expected
    assert summary(caplog)["stale_consolidated"] == 2
    assert harness.run(SUNDAY + timedelta(days=7)).rows_changed == 0


@pytest.mark.parametrize(
    ("newest", "kind", "standalone_read"),
    [
        ("May 2026", QUARTERLY, False),
        ("Apr 2026", QUARTERLY, True),
        ("May 2025", YEARLY, False),
        ("Apr 2025", YEARLY, True),
    ],
)
def test_consolidated_is_stale_once_its_newest_period_ended_too_long_before_the_run_month(
    harness: Harness, newest: str, kind: PeriodKind, standalone_read: bool
) -> None:
    harness.upstox.statements[(HYUNDAI, CONSOLIDATED, kind)] = statement(
        {newest: ("100", "10", "1")}
    )
    harness.run(SUNDAY)
    assert ((HYUNDAI, STANDALONE, kind) in harness.upstox.asked()) is standalone_read


def test_each_value_points_at_the_stored_response_it_came_from(harness: Harness) -> None:
    harness.run(SUNDAY)
    with Session(harness.engine) as session:
        rows = session.execute(
            select(FundamentalSnapshot, RawArtifact)
            .join(RawArtifact, RawArtifact.id == FundamentalSnapshot.raw_artifact_id)
            .join(Instrument, Instrument.id == FundamentalSnapshot.instrument_id)
            .where(Instrument.isin == RELIANCE, FundamentalSnapshot.period_kind == QUARTERLY)
        ).all()
    assert len(rows) == 12
    for snapshot, artifact in rows:
        assert artifact.name == (
            f"GET /v2/fundamentals/{RELIANCE}/income-statement"
            "?type=consolidated&time_period=quarterly"
        )
        blocks = json.loads(harness.store.read(artifact.sha256))["data"]["income_statement"]
        (history,) = [b["history"] for b in blocks if b["category"] == snapshot.line]
        label = snapshot.period_month.strftime("%b %Y")
        assert [Decimal(str(h["value"])) for h in history if h["period"] == label] == [
            snapshot.value
        ]


def test_a_rerun_that_sees_the_same_values_writes_nothing(harness: Harness) -> None:
    harness.run(SUNDAY)
    before = harness.stored(RELIANCE), harness.artifacts()
    result = harness.run(SUNDAY + timedelta(days=7))
    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert (harness.stored(RELIANCE), harness.artifacts()) == before


def test_a_restated_value_adds_a_row_known_from_the_later_run_and_keeps_the_old_one(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.run(SUNDAY)
    restated = dict(QUARTERS) | {"Jun 2026": ("316018", "55020", "-98.5")}
    harness.upstox.statements[(RELIANCE, CONSOLIDATED, QUARTERLY)] = statement(restated)
    later = SUNDAY + timedelta(days=7)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.fundamentals"):
        result = harness.run(later)

    assert result.rows_changed == 1
    stored = harness.stored(RELIANCE)
    assert stored[(CONSOLIDATED, QUARTERLY, date(2026, 6, 1), NET)] == [
        (SUNDAY, Decimal("-120.75")),
        (later, Decimal("-98.5")),
    ]
    assert stored[(CONSOLIDATED, QUARTERLY, date(2026, 6, 1), REVENUE)] == [
        (SUNDAY, Decimal(316018))
    ]
    assert (summary(caplog)["rows"], summary(caplog)["restated"]) == (1, 1)


def test_a_new_quarter_adds_its_values_and_the_quarter_upstox_drops_stays(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    rolled = {"Dec 2026": ("350000", "60000", "22000")} | {
        label: values for label, values in QUARTERS.items() if label != "Dec 2025"
    }
    harness.upstox.statements[(RELIANCE, CONSOLIDATED, QUARTERLY)] = statement(rolled)
    later = datetime(2027, 1, 24, 6, 30, tzinfo=IST)

    assert harness.run(later).rows_changed == 3
    stored = harness.stored(RELIANCE)
    quarters = sorted({month for _, kind, month, _ in stored if kind is QUARTERLY})
    assert quarters == [date(2025, 12, 1), *(date(2026, month, 1) for month in (3, 6, 9, 12))]
    assert stored[(CONSOLIDATED, QUARTERLY, date(2026, 12, 1), OPERATING)] == [
        (later, Decimal(60000))
    ]


def test_a_run_stopped_part_way_keeps_what_it_stored_and_the_next_run_completes(
    harness: Harness,
) -> None:
    harness.upstox.fail_on = HYUNDAI
    failed = harness.run(SUNDAY)
    assert failed.status is JobStatus.FAILED
    assert harness.stored(RELIANCE) != {}
    assert harness.stored(HYUNDAI) == {}
    assert harness.stored(STANDALONE_ONLY) == {}, "members after the failure are not reached"

    harness.upstox.fail_on = None
    later = SUNDAY + timedelta(hours=1)
    resumed = harness.run(later)
    assert resumed.status is JobStatus.SUCCEEDED
    assert resumed.rows_changed == (1 + 1 + 1) * 3
    assert {known for values in harness.stored(RELIANCE).values() for known, _ in values} == {
        SUNDAY
    }
    assert {known for values in harness.stored(HYUNDAI).values() for known, _ in values} == {later}


def test_a_statement_upstox_sends_in_another_shape_fails_its_member_only(
    harness: Harness,
) -> None:
    harness.upstox.statements[(HYUNDAI, CONSOLIDATED, QUARTERLY)] = statement(
        {"Q2 FY27": ("17000", "2000", "1300")}
    )
    result = harness.run(SUNDAY)
    assert result.status is JobStatus.FAILED
    assert result.error is not None and HYUNDAI in result.error
    assert harness.stored(HYUNDAI) == {}
    assert harness.stored(RELIANCE) != {}
    assert harness.stored(STANDALONE_ONLY) != {}


def test_fundamentals_runs_weekly_on_sunday_morning_and_catches_up_within_the_week() -> None:
    job = JOBS["fundamentals"]
    slot = job.trigger.get_next_fire_time(None, datetime(2026, 11, 20, 12, 0, tzinfo=IST))
    assert slot is not None
    assert slot.astimezone(IST) == datetime.combine(date(2026, 11, 22), time(6, 30), IST)
    assert job.catch_up == timedelta(days=6)
    assert not job.trading_days_only
