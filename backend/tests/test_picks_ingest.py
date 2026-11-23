"""The `fund_holdings` job: month files from the mutual fund consensus build, stored by month."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from conftest import FakeClock
from picks_seed import isin, month, row, standard_rows, write
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from upstox_listing import list_on_upstox

from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import FundMonth, FundStock, Instrument
from alphapulse.models.enums import JobStatus

NOW = datetime(2026, 11, 12, 7, 10, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MF_CONSENSUS_DIR", str(tmp_path))
    return tmp_path


def run(engine: Engine, at: datetime = NOW) -> RunResult:
    return Runner(engine, clock=FakeClock(at, step=timedelta(0))).run_now(JOBS["fund_holdings"])


def months(engine: Engine) -> list[FundMonth]:
    with Session(engine) as session:
        return list(session.scalars(select(FundMonth).order_by(FundMonth.month)))


def stocks(engine: Engine, of: date) -> dict[str, FundStock]:
    with Session(engine) as session:
        found = session.scalars(select(FundStock).where(FundStock.month == of))
        return {stock.isin: stock for stock in found}


def test_a_month_file_is_stored_with_its_coverage_and_comparison_month(
    clean_ops: Engine, store: Path
) -> None:
    rows = [*standard_rows(30), row(99, "50.0000", foreign=True)]
    write(store, month("2026-10", rows, previous="2026-09"))

    result = run(clean_ops)

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1 + 31)
    (stored,) = months(clean_ops)
    assert (
        stored.month,
        stored.previous_month,
        stored.schemes_read,
        stored.schemes_expected,
        stored.schemes_compared,
        stored.imported_at,
        stored.job_run_id,
    ) == (date(2026, 10, 1), date(2026, 9, 1), 330, 333, 327, NOW, result.run_id)
    found = stocks(clean_ops, date(2026, 10, 1))
    assert len(found) == 31
    first = found[isin(1)]
    assert (
        first.name,
        first.total_weight_pct,
        first.schemes,
        first.added,
        first.increased,
        first.reduced,
        first.removed,
        first.previous_total_weight_pct,
        first.previous_schemes,
    ) == ("Stock 1 Limited", Decimal("990.0000"), 10, 1, 2, 1, 0, Decimal(100), 10)
    assert found[f"US{99:09d}0"].foreign


def test_running_the_job_again_writes_nothing(clean_ops: Engine, store: Path) -> None:
    write(store, month("2026-10", standard_rows(), previous="2026-09"))
    run(clean_ops)

    again = run(clean_ops, NOW + timedelta(hours=1))

    assert (again.status, again.rows_changed) == (JobStatus.SUCCEEDED, 0)
    (stored,) = months(clean_ops)
    assert stored.imported_at == NOW


def test_a_corrected_file_replaces_the_month_whole(clean_ops: Engine, store: Path) -> None:
    write(store, month("2026-10", standard_rows(30), previous="2026-09"))
    run(clean_ops)
    corrected = standard_rows(29)
    corrected[0] = row(1, "2000.0000")
    write(store, month("2026-10", corrected, previous="2026-09", read=331))

    later = NOW + timedelta(hours=1)
    result = run(clean_ops, later)

    assert result.rows_changed == 1 + 29
    (stored,) = months(clean_ops)
    assert (stored.schemes_read, stored.imported_at) == (331, later)
    found = stocks(clean_ops, date(2026, 10, 1))
    assert isin(30) not in found
    assert found[isin(1)].total_weight_pct == Decimal(2000)


def test_a_file_that_reads_too_few_schemes_never_replaces_a_month_that_reads_enough(
    clean_ops: Engine, store: Path
) -> None:
    write(store, month("2026-10", standard_rows(30), previous="2026-09"))
    run(clean_ops)
    before = stocks(clean_ops, date(2026, 10, 1))
    write(store, month("2026-10", standard_rows(29), previous="2026-09", read=200))

    result = run(clean_ops, NOW + timedelta(hours=1))

    assert result.status is JobStatus.FAILED
    assert "too few to act on" in (result.error or "")
    assert stocks(clean_ops, date(2026, 10, 1)).keys() == before.keys()


def test_a_file_with_fewer_than_25_weighted_stocks_is_refused(
    clean_ops: Engine, store: Path
) -> None:
    rows = standard_rows(30)
    for i in range(9, 30):
        rows[i] = row(i + 1, "0.0000")
    write(store, month("2026-10", rows, previous="2026-09"))

    result = run(clean_ops)

    assert result.status is JobStatus.FAILED
    assert months(clean_ops) == []


def test_a_file_whose_name_and_month_disagree_is_refused_and_nothing_is_written(
    clean_ops: Engine, store: Path
) -> None:
    write(store, month("2026-10", standard_rows()), name="fund-consensus-2026-11.json")

    result = run(clean_ops)

    assert result.status is JobStatus.FAILED
    assert result.error is not None and "fund-consensus-2026-11.json" in result.error
    assert months(clean_ops) == []


@pytest.mark.parametrize(
    "rows",
    [
        [*standard_rows(30), row(1, "5.0000")],
        [*standard_rows(24), row(25, "1.0000", foreign=True), row(26, "0.0000", schemes=0)],
    ],
    ids=["repeated_isin", "fewer_than_25_held"],
)
def test_a_file_with_a_repeated_isin_or_fewer_than_25_stocks_is_refused(
    clean_ops: Engine, store: Path, rows: list[dict[str, object]]
) -> None:
    write(store, month("2026-10", rows))

    assert run(clean_ops).status is JobStatus.FAILED
    assert months(clean_ops) == []


def test_a_bad_file_fails_the_run_and_leaves_earlier_months_untouched(
    clean_ops: Engine, store: Path
) -> None:
    write(store, month("2026-09", standard_rows()))
    run(clean_ops)
    (september,) = months(clean_ops)
    broken = month("2026-10", standard_rows(), previous="2026-09")
    broken["schemes_compared"] = 0
    write(store, broken)

    assert run(clean_ops, NOW + timedelta(hours=1)).status is JobStatus.FAILED

    (stored,) = months(clean_ops)
    assert (stored.month, stored.file_sha256, stored.imported_at) == (
        september.month,
        september.file_sha256,
        september.imported_at,
    )


def test_no_store_directory_means_nothing_to_do(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MF_CONSENSUS_DIR", raising=False)

    result = run(clean_ops)

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 0)


def test_a_stock_down_to_rank_35_gets_an_instrument_when_upstox_lists_it(
    clean_ops: Engine, store: Path
) -> None:
    with Session(clean_ops) as session:
        list_on_upstox(session, isin(35), "THIRTYFIVE", "Stock 35 Limited")
        list_on_upstox(session, isin(36), "THIRTYSIX", "Stock 36 Limited")
        session.commit()
    write(store, month("2026-10", standard_rows()))

    run(clean_ops)

    with Session(clean_ops) as session:
        made = session.scalars(select(Instrument.symbol).order_by(Instrument.symbol)).all()
    assert made == ["THIRTYFIVE"]
