"""The `fund_scheme_changes` job: what each fund scheme did with each stock, stored by month."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeClock
from scheme_change_seed import change, change_file, isin, scheme, write_changes
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import FundChangeMonth, FundSchemeChange
from alphapulse.models.enums import JobStatus, SchemeChangeStatus

NOW = datetime(2026, 11, 12, 7, 20, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MF_CONSENSUS_DIR", str(tmp_path))
    return tmp_path


def run(engine: Engine, at: datetime = NOW) -> RunResult:
    return Runner(engine, clock=FakeClock(at, step=timedelta(0))).run_now(
        JOBS["fund_scheme_changes"]
    )


def months(engine: Engine) -> list[FundChangeMonth]:
    with Session(engine) as session:
        return list(session.scalars(select(FundChangeMonth).order_by(FundChangeMonth.month)))


def pairs(engine: Engine) -> dict[tuple[str, str], FundSchemeChange]:
    with Session(engine) as session:
        return {(c.scheme, c.isin): c for c in session.scalars(select(FundSchemeChange))}


def october() -> dict[str, Any]:
    return change_file(
        "2026-10",
        [
            scheme("Flexi One", [change(1, "5.0000", "7.0000"), change(2, None, "2.1000")]),
            scheme(
                "Banking Two",
                [change(1, "9.0000", "8.5000", "held"), change(3, "3.2000", None)],
                category="Sectoral & Thematic",
            ),
        ],
        not_compared=("Carnelian Mutual Fund",),
    )


def test_a_change_file_is_stored_one_row_per_scheme_and_stock_with_both_weights(
    clean_ops: Engine, store: Path
) -> None:
    write_changes(store, october())

    result = run(clean_ops)

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1 + 3 + 4)
    (stored,) = months(clean_ops)
    assert (
        stored.month,
        stored.previous_month,
        stored.schemes_compared,
        stored.schemes_expected,
        stored.amcs_not_compared,
        stored.imported_at,
        stored.job_run_id,
    ) == (
        date(2026, 10, 1),
        date(2026, 9, 1),
        2,
        589,
        ["Carnelian Mutual Fund"],
        NOW,
        result.run_id,
    )
    found = pairs(clean_ops)
    bought = found[("Flexi One", isin(1))]
    assert (
        bought.status,
        bought.previous_weight_pct,
        bought.weight_pct,
        bought.shares_change_pct,
        bought.diversified,
    ) == (SchemeChangeStatus.INCREASED, Decimal(5), Decimal(7), Decimal(10), True)
    sold = found[("Banking Two", isin(3))]
    assert (sold.status, sold.weight_pct, sold.diversified) == (
        SchemeChangeStatus.REMOVED,
        None,
        False,
    )
    assert found[("Flexi One", isin(2))].previous_weight_pct is None


def test_running_the_job_again_writes_nothing(clean_ops: Engine, store: Path) -> None:
    write_changes(store, october())
    run(clean_ops)

    again = run(clean_ops, NOW + timedelta(hours=1))

    assert (again.status, again.rows_changed) == (JobStatus.SUCCEEDED, 0)
    (stored,) = months(clean_ops)
    assert stored.imported_at == NOW


def test_a_corrected_file_replaces_the_month_whole(clean_ops: Engine, store: Path) -> None:
    write_changes(store, october())
    run(clean_ops)
    write_changes(
        store, change_file("2026-10", [scheme("Flexi One", [change(1, "5.0000", "6.0000")])])
    )

    result = run(clean_ops, NOW + timedelta(hours=1))

    assert result.rows_changed == 1 + 1 + 1
    assert list(pairs(clean_ops)) == [("Flexi One", isin(1))]
    assert pairs(clean_ops)[("Flexi One", isin(1))].weight_pct == Decimal(6)
    (stored,) = months(clean_ops)
    assert (stored.schemes_compared, stored.amcs_not_compared) == (1, [])


def _added_with_a_previous_weight(document: dict[str, Any]) -> None:
    document["schemes"][0]["changes"][1]["previous_weight_pct"] = "1.0000"


def _removed_with_a_weight(document: dict[str, Any]) -> None:
    document["schemes"][1]["changes"][1]["weight_pct"] = "1.0000"


def _held_with_no_previous_weight(document: dict[str, Any]) -> None:
    document["schemes"][1]["changes"][0]["previous_weight_pct"] = None


def _stock_twice_in_a_scheme(document: dict[str, Any]) -> None:
    document["schemes"][0]["changes"].append(change(1, "1.0000", "2.0000"))


def _scheme_twice(document: dict[str, Any]) -> None:
    document["schemes"].append(document["schemes"][0])


def _unlisted_stock(document: dict[str, Any]) -> None:
    document["stocks"].pop()


def _not_earlier(document: dict[str, Any]) -> None:
    document["previous_month"] = "2026-10"


def _no_schemes(document: dict[str, Any]) -> None:
    document["schemes"] = []


def _unknown_status(document: dict[str, Any]) -> None:
    document["schemes"][0]["changes"][0]["status"] = "doubled"


@pytest.mark.parametrize(
    "spoil",
    [
        _added_with_a_previous_weight,
        _removed_with_a_weight,
        _held_with_no_previous_weight,
        _stock_twice_in_a_scheme,
        _scheme_twice,
        _unlisted_stock,
        _not_earlier,
        _no_schemes,
        _unknown_status,
    ],
)
def test_a_file_that_cannot_be_trusted_fails_the_run_and_writes_nothing(
    clean_ops: Engine, store: Path, spoil: Callable[[dict[str, Any]], None]
) -> None:
    document = october()
    spoil(document)
    write_changes(store, document)

    result = run(clean_ops)

    assert result.status is JobStatus.FAILED
    assert months(clean_ops) == []


def test_a_file_whose_name_and_month_disagree_is_refused(clean_ops: Engine, store: Path) -> None:
    write_changes(store, october(), name="fund-scheme-changes-2026-11.json")

    result = run(clean_ops)

    assert result.status is JobStatus.FAILED
    assert result.error is not None and "fund-scheme-changes-2026-11.json" in result.error
    assert months(clean_ops) == []


def test_a_bad_file_leaves_earlier_months_untouched(clean_ops: Engine, store: Path) -> None:
    write_changes(store, change_file("2026-09", october()["schemes"], previous="2026-08"))
    run(clean_ops)
    broken = october()
    _scheme_twice(broken)
    write_changes(store, broken)

    assert run(clean_ops, NOW + timedelta(hours=1)).status is JobStatus.FAILED

    assert [m.month for m in months(clean_ops)] == [date(2026, 9, 1)]


def test_no_store_directory_means_nothing_to_do(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MF_CONSENSUS_DIR", raising=False)

    result = run(clean_ops)

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 0)
