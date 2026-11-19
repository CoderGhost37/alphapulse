import gzip
import json
from collections.abc import Collection
from datetime import UTC, date, datetime, timedelta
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
from alphapulse.models import RawArtifact, UpstoxInstrument
from alphapulse.models.enums import JobStatus, UpstoxSegment
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox import open_client
from alphapulse.upstox.catalogue import (
    InstrumentsFileError,
    NotListedError,
    equity_keys,
    index_key,
    parse_instruments_file,
    sync_from,
)
from alphapulse.upstox.keys import EquityKey, IndexKey

MONDAY = datetime(2026, 11, 16, 3, 0, tzinfo=UTC)
LISTINGS = 6_000
NIFTY_500 = {
    "segment": "NSE_INDEX",
    "name": "Nifty 500",
    "exchange": "NSE",
    "instrument_type": "INDEX",
    "instrument_key": "NSE_INDEX|Nifty 500",
    "exchange_token": "26004",
    "trading_symbol": "NIFTY 500",
}
INDIA_VIX = {**NIFTY_500, "name": "India VIX", "trading_symbol": "INDIA VIX"} | {
    "instrument_key": "NSE_INDEX|India VIX",
    "exchange_token": "26017",
}
FUTURE = {
    "segment": "NSE_FO",
    "name": "RELIANCE",
    "exchange": "NSE",
    "instrument_type": "FUT",
    "instrument_key": "NSE_FO|51498",
    "trading_symbol": "RELIANCE FUT 30 DEC 26",
    "underlying_key": "NSE_EQ|INE002A01018",
}


def isin(n: int) -> str:
    return f"INE{n:06d}A01"


def listing(n: int, **changes: object) -> dict[str, object]:
    record: dict[str, object] = {
        "segment": "NSE_EQ",
        "name": f"COMPANY {n} LIMITED",
        "exchange": "NSE",
        "isin": isin(n),
        "instrument_type": "EQ",
        "instrument_key": f"NSE_EQ|{isin(n)}",
        "lot_size": 1,
        "freeze_quantity": 100000.0,
        "exchange_token": str(n),
        "tick_size": 5.0,
        "trading_symbol": f"CO{n}",
        "qty_multiplier": 1.0,
        "security_type": "NORMAL",
    }
    return record | changes


def records(count: int = LISTINGS, *, without: Collection[int] = ()) -> list[dict[str, object]]:
    return [listing(n) for n in range(1, count + 1) if n not in without]


def nse_file(entries: list[dict[str, object]], *, index: bool = True) -> bytes:
    extra = [NIFTY_500, INDIA_VIX] if index else [INDIA_VIX]
    return gzip.compress(json.dumps([FUTURE, *extra, *entries]).encode())


def catalogue_file(isins: Collection[str]) -> bytes:
    named = [listing(0, isin=code, instrument_key=f"NSE_EQ|{code}") for code in isins]
    return nse_file(named + records(LISTINGS - len(named)))


def modified(day: date) -> str:
    """Upstox writes the file about 05:20 IST, which is the evening before in GMT."""
    written = datetime(day.year, day.month, day.day, 5, 21, 25, tzinfo=IST).astimezone(UTC)
    return written.strftime("%a, %d %b %Y %H:%M:%S GMT")


class Harness:
    def __init__(self, engine: Engine, root: Path) -> None:
        self.engine = engine
        self.store = RawStore(root)
        self.clock = FakeClock(MONDAY, step=timedelta(hours=1))
        self.content = nse_file(records())
        self.day = date(2026, 11, 16)

    def serve(self, request: httpx2.Request) -> httpx2.Response:
        headers = {"Content-Type": "application/gzip", "Last-Modified": modified(self.day)}
        return httpx2.Response(200, content=self.content, headers=headers)

    def run(self, content: bytes | None = None, day: date | None = None) -> RunResult:
        self.content = content or self.content
        self.day = day or self.day

        def body(context: JobContext) -> int:
            settings = Settings(upstox_analytics_token_file=None)
            with open_client(settings, transport=httpx2.MockTransport(self.serve)) as client:
                return sync_from(context, client, self.store)

        job = JOBS["upstox_instruments"]
        return Runner(self.engine, clock=self.clock).run_now(
            Job(job.name, "test", job.schedule, body)
        )

    def row(self, key: str) -> UpstoxInstrument:
        with Session(self.engine) as session:
            return session.get_one(UpstoxInstrument, key)

    def counts(self) -> tuple[int, int, int]:
        with Session(self.engine) as session:
            listed = session.scalar(
                select(func.count()).where(UpstoxInstrument.removed_on.is_(None))
            )
            rows = session.scalar(select(func.count()).select_from(UpstoxInstrument))
            artifacts = session.scalar(select(func.count()).select_from(RawArtifact))
        return listed or 0, rows or 0, artifacts or 0


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def succeeded(result: RunResult) -> int:
    assert result.status is JobStatus.SUCCEEDED, result.error
    assert result.rows_changed is not None
    return result.rows_changed


def test_the_job_runs_daily_at_eight_in_ist_and_catches_up() -> None:
    job = JOBS["upstox_instruments"]
    slot = job.trigger.get_next_fire_time(None, MONDAY)
    assert slot is not None
    following = job.trigger.get_next_fire_time(slot, slot + timedelta(seconds=1))
    assert slot.astimezone(IST).strftime("%a %H:%M") == "Tue 08:00"
    assert following == slot + timedelta(days=1)
    assert job.catch_up == timedelta(hours=12)


def test_a_second_sync_of_the_same_file_changes_nothing(harness: Harness) -> None:
    assert succeeded(harness.run()) == LISTINGS + 2
    assert harness.counts() == (LISTINGS + 2, LISTINGS + 2, 1)

    assert succeeded(harness.run()) == 0
    assert harness.counts() == (LISTINGS + 2, LISTINGS + 2, 1)


def test_listings_and_indices_are_kept_and_derivatives_dropped(harness: Harness) -> None:
    succeeded(harness.run())
    company = harness.row(f"NSE_EQ|{isin(7)}")
    assert (company.segment, company.isin, company.trading_symbol, company.series) == (
        UpstoxSegment.NSE_EQ,
        isin(7),
        "CO7",
        "EQ",
    )
    assert (company.security_type, company.first_seen_on, company.removed_on) == (
        "NORMAL",
        date(2026, 11, 16),
        None,
    )
    index = harness.row("NSE_INDEX|Nifty 500")
    assert (index.segment, index.isin, index.series, index.security_type) == (
        UpstoxSegment.NSE_INDEX,
        None,
        "INDEX",
        None,
    )
    with Session(harness.engine) as session:
        assert session.get(UpstoxInstrument, "NSE_FO|51498") is None


def test_a_dropped_key_is_removed_on_the_file_date_and_comes_back_as_returned(
    harness: Harness,
) -> None:
    key = f"NSE_EQ|{isin(42)}"
    succeeded(harness.run())

    assert succeeded(harness.run(nse_file(records(without={42})), date(2026, 11, 17))) == 1
    assert harness.row(key).removed_on == date(2026, 11, 17)
    with Session(harness.engine) as session:
        assert equity_keys(session, [isin(41), isin(42)]) == {isin(41): EquityKey(isin(41))}

    assert succeeded(harness.run(nse_file(records()), date(2026, 11, 18))) == 1
    returned = harness.row(key)
    assert (returned.first_seen_on, returned.removed_on) == (date(2026, 11, 16), None)
    assert harness.counts()[:2] == (LISTINGS + 2, LISTINGS + 2)


def test_a_renamed_listing_is_one_change(harness: Harness) -> None:
    succeeded(harness.run())
    renamed = [
        listing(n, name="NEW NAME LIMITED") if n == 9 else listing(n) for n in range(1, 6001)
    ]
    assert succeeded(harness.run(nse_file(renamed), date(2026, 11, 17))) == 1
    assert harness.row(f"NSE_EQ|{isin(9)}").name == "NEW NAME LIMITED"


@pytest.mark.parametrize(
    "content",
    [
        nse_file(records(LISTINGS // 2)),
        nse_file(records(5_399)),
        nse_file(records(), index=False),
        b"<html>not the file</html>",
        gzip.compress(b'{"not": "an array"}'),
    ],
    ids=["half size", "under 90 percent", "no nifty 500", "not gzip", "not an array"],
)
def test_a_file_that_fails_the_gate_writes_nothing(harness: Harness, content: bytes) -> None:
    succeeded(harness.run())
    before = harness.counts()

    result = harness.run(content, date(2026, 11, 17))

    assert result.status is JobStatus.FAILED
    assert harness.counts() == before
    assert harness.row(f"NSE_EQ|{isin(6_000)}").removed_on is None


def test_a_first_file_under_the_floor_writes_nothing(harness: Harness) -> None:
    assert harness.run(nse_file(records(4_999))).status is JobStatus.FAILED
    assert harness.counts() == (0, 0, 0)


def test_the_join_reads_listed_isins_and_the_index_by_its_code(harness: Harness) -> None:
    succeeded(harness.run())
    with Session(harness.engine) as session:
        assert equity_keys(session, [isin(1), "INE999999Z99"]) == {isin(1): EquityKey(isin(1))}
        nifty = index_key(session, "NIFTY 500")
        assert nifty == IndexKey("Nifty 500")
        assert nifty.wire() == "NSE_INDEX|Nifty 500"
        with pytest.raises(NotListedError):
            index_key(session, "NIFTY 50")


def test_records_that_break_the_key_rule_are_dropped_and_counted() -> None:
    entries = [
        listing(1),
        listing(2, isin="US0378331005", instrument_key="NSE_EQ|US0378331005"),
        listing(3, instrument_key=f"NSE_EQ|{isin(4)}"),
        listing(1),
    ]
    parsed = parse_instruments_file(nse_file(entries))
    assert [item.key for item in parsed.listings] == [
        EquityKey(isin(1)),
        IndexKey("India VIX"),
        IndexKey("Nifty 500"),
    ]
    assert parsed.problems == {"not_indian_isin": 1, "key_not_isin": 1, "repeated_key": 1}


def test_a_record_without_a_name_refuses_the_file() -> None:
    with pytest.raises(InstrumentsFileError):
        parse_instruments_file(nse_file([listing(1, name="")]))
