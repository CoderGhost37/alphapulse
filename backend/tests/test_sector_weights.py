from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from scoring_seed import NOW, add_all_activity, add_themes
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.models import (
    AuditLog,
    CapList,
    CapListCapture,
    CapListEntry,
    Instrument,
    PriceBar,
    RawArtifact,
)
from alphapulse.models.enums import CapCategory, Source, Timeframe
from alphapulse.raw_store import RawStore
from alphapulse.scoring.allocation import (
    AllocationMode,
    AllocationSettings,
    Bound,
    Candidate,
    NoCandidate,
    Selection,
    Unfielded,
    benchmark_tilt,
    benchmark_weights,
    concentrated,
)
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents

DEFAULTS = AllocationSettings()
TILT = AllocationSettings(AllocationMode.BENCHMARK_TILT, 6, Decimal(1), 30)


def candidates(composites: Sequence[str | None], early: Sequence[int] = ()) -> list[Candidate]:
    return [
        Candidate(
            f"s{n}",
            f"Sector {n}",
            None if composite is None else Decimal(composite),
            n in early,
        )
        for n, composite in enumerate(composites)
    ]


def weights(rows: Sequence[Any]) -> dict[str, str]:
    return {row.sector_code: f"{row.weight:f}" for row in rows}


def test_concentrated_weighs_the_top_six_by_exp_of_half_z() -> None:
    # exp(0.5 z) for z = 1.2 to 0.2 is 1.8221, 1.6487, 1.4918, 1.3499, 1.2214 and 1.1052, which
    # sum to 8.6391: 21.0915, 19.0844, 17.2683, 15.6250, 14.1381 and 12.7927 percent. Rounded
    # down they sum to 99.97, so the three largest remainders (17.268, 14.138, 15.625) gain a
    # hundredth each.
    found = concentrated(
        DEFAULTS, candidates(["1.2", "1.0", "0.8", "0.6", "0.4", "0.2", "0.1", "-1"])
    )

    assert weights(found.rows) == {
        "s0": "21.09",
        "s1": "19.08",
        "s2": "17.27",
        "s3": "15.63",
        "s4": "14.14",
        "s5": "12.79",
    }
    assert [f"{row.exp_term:f}" for row in found.rows] == [
        "1.8221",
        "1.6487",
        "1.4918",
        "1.3499",
        "1.2214",
        "1.1052",
    ]
    assert {row.selected_as for row in found.rows} == {Selection.TOP_N}
    assert found.unallocated == Decimal("0.00")
    assert sum(row.weight for row in found.rows) == 100


def test_an_early_sector_outside_the_top_n_joins_only_with_a_composite_above_0() -> None:
    found = concentrated(
        AllocationSettings(top_n=2, sector_cap=100),
        candidates(["1", "0.5", "0.2", "-0.3", "0.8"], early=(2, 3, 4)),
    )

    assert {row.sector_code: row.selected_as for row in found.rows} == {
        "s0": Selection.TOP_N,
        "s4": Selection.TOP_N_AND_EARLY,
        "s2": Selection.EARLY,
    }


def test_the_cap_spreads_the_excess_and_repeats_until_none_exceeds_it() -> None:
    # exp(z) is 20.09, 7.39 and 1 four times: 63.8% and 23.5% at first. The first is capped at
    # 30 and the 70 left gives the second 70 x 7.39 / 11.39 = 45.4, so it is capped too, and the
    # last four share 40.
    found = concentrated(
        AllocationSettings(lam=Decimal(1)), candidates(["3", "2", "0", "0", "0", "0"])
    )

    assert weights(found.rows) == {
        "s0": "30.00",
        "s1": "30.00",
        "s2": "10.00",
        "s3": "10.00",
        "s4": "10.00",
        "s5": "10.00",
    }
    assert [row.bound for row in found.rows] == [Bound.HIGH, Bound.HIGH, None, None, None, None]


def test_too_few_sectors_for_the_cap_leave_the_rest_unallocated() -> None:
    found = concentrated(AllocationSettings(top_n=3), candidates(["2", "1", "0", "-1"]))

    assert weights(found.rows) == {"s0": "30.00", "s1": "30.00", "s2": "30.00"}
    assert found.unallocated == Decimal("10.00")


def test_a_sector_without_a_composite_is_never_selected() -> None:
    found = concentrated(DEFAULTS, candidates([None, "0.5", None], early=(0,)))
    nothing = concentrated(DEFAULTS, candidates([None, None]))

    assert [row.sector_code for row in found.rows] == ["s1"]
    assert found.unallocated == Decimal("70.00")
    assert (nothing.rows, nothing.unallocated, nothing.detail) == (
        (),
        Decimal("100.00"),
        "No sector has a composite.",
    )


def test_equal_weights_round_by_largest_remainder_to_exactly_100() -> None:
    found = concentrated(
        AllocationSettings(top_n=3, sector_cap=100), candidates(["0.4", "0.4", "0.4"])
    )

    assert weights(found.rows) == {"s0": "33.34", "s1": "33.33", "s2": "33.33"}


NO_SCORE = Unfielded(NoCandidate.NO_COMPANY_SCORE, "no company in Sector 0 can have a score")
NONE_PASSED = Unfielded(NoCandidate.NONE_PASSED, "no company in Sector 1 passed the screen")


def test_a_sector_that_cannot_field_a_candidate_gets_no_weight_and_the_rest_share_it() -> None:
    # exp(0.5 z) for z 1, 0.5, 0 and -0.5 is 1.6487, 1.2840, 1 and 0.7788. Without s0 and s1
    # the other two share 100 as 1 to 0.7788, 56.22 and 43.78, under a cap of 100.
    found = concentrated(
        AllocationSettings(top_n=4, sector_cap=100),
        candidates(["1", "0.5", "0", "-0.5"]),
        {"s0": NO_SCORE, "s1": NONE_PASSED},
    )

    assert weights(found.rows) == {"s2": "56.22", "s3": "43.78", "s0": "0.00", "s1": "0.00"}
    by_code = {row.sector_code: row for row in found.rows}
    assert by_code["s0"].detail == "No weight: no company in Sector 0 can have a score."
    assert by_code["s1"].no_candidate == NONE_PASSED
    assert (by_code["s0"].selected_as, by_code["s0"].bound) == (Selection.TOP_N, None)
    assert by_code["s2"].no_candidate is None
    assert found.unallocated == Decimal("0.00")
    assert found.detail is None


def test_the_rest_share_a_skipped_weight_under_the_same_cap() -> None:
    # Five equal sectors give 20 each. Without two, three share 100 but the 30% cap holds each,
    # so 10 is unallocated, from the cap, and no seventh sector is brought in.
    found = concentrated(
        AllocationSettings(top_n=5),
        candidates(["0", "0", "0", "0", "0", "-1"]),
        {"s0": NO_SCORE, "s1": NONE_PASSED},
    )

    assert weights(found.rows) == {
        "s2": "30.00",
        "s3": "30.00",
        "s4": "30.00",
        "s0": "0.00",
        "s1": "0.00",
    }
    assert [row.bound for row in found.rows[:3]] == [Bound.HIGH] * 3
    assert found.unallocated == Decimal("10.00")


def test_when_no_selected_sector_can_field_a_candidate_the_book_is_unallocated() -> None:
    found = concentrated(
        AllocationSettings(top_n=1), candidates(["1", "0"]), {"s0": NO_SCORE, "s1": NONE_PASSED}
    )

    assert weights(found.rows) == {"s0": "0.00"}
    assert found.unallocated == Decimal("100.00")
    assert found.detail == (
        "No selected sector can field a candidate, so the whole book is unallocated."
    )


def test_tilt_keeps_the_weight_of_a_sector_that_cannot_field_a_candidate() -> None:
    benchmark = {"s0": Decimal(60), "s1": Decimal(40)}
    plain = benchmark_tilt(TILT, candidates(["0", "0"]), benchmark)

    found = benchmark_tilt(TILT, candidates(["0", "0"]), benchmark, {"s1": NONE_PASSED})

    assert weights(found.rows) == weights(plain.rows) == {"s0": "60.00", "s1": "40.00"}
    s1 = found.rows[1]
    assert s1.no_candidate == NONE_PASSED
    assert s1.detail == (
        "Keeps its weight, as benchmark tilt follows the index, though nothing can be "
        "shortlisted: no company in Sector 1 passed the screen."
    )


def test_tilt_holds_each_sector_between_half_and_twice_its_benchmark() -> None:
    # Five sectors of 20%, lambda 1, z 2, 0, 0, 0 and -2: raw 147.8, 20, 20, 20 and 2.7, or 70.2%
    # and 1.3% at first. The first is held at 40, the last at 10, and the middle three share 50.
    benchmark = dict.fromkeys(["s0", "s1", "s2", "s3", "s4"], Decimal(20))

    found = benchmark_tilt(TILT, candidates(["2", "0", "0", "0", "-2"]), benchmark)

    assert weights(found.rows) == {
        "s0": "40.00",
        "s1": "16.67",
        "s2": "16.67",
        "s3": "16.66",
        "s4": "10.00",
    }
    assert {row.sector_code: row.bound for row in found.rows} == {
        "s0": Bound.HIGH,
        "s1": None,
        "s2": None,
        "s3": None,
        "s4": Bound.LOW,
    }
    assert {row.benchmark_weight for row in found.rows} == {Decimal("20.0000")}


def test_tilt_frees_a_sector_a_lower_bound_would_wrongly_keep() -> None:
    # Benchmarks 10, 45 and 45, lambda 1, z 3, 0 and -0.5: raw 200.86, 45 and 27.29, or 73.5%,
    # 16.5% and 10.0% at first, so all three start outside their bounds. Holding the last two at
    # their lows of 22.5 would leave 20 + 22.5 + 22.5 = 65. Only the first stays at its bound,
    # 20, and the other two share 80 as 45 to 27.29: 49.80 and 30.20.
    benchmark = {"s0": Decimal(10), "s1": Decimal(45), "s2": Decimal(45)}

    found = benchmark_tilt(TILT, candidates(["3", "0", "-0.5"]), benchmark)

    assert weights(found.rows) == {"s0": "20.00", "s1": "49.80", "s2": "30.20"}
    assert [row.bound for row in found.rows] == [None, None, Bound.HIGH]


def test_tilt_counts_a_missing_composite_as_0_and_says_so() -> None:
    benchmark = {"s0": Decimal(60), "s1": Decimal(40)}

    found = benchmark_tilt(TILT, candidates([None, None, "1"]), benchmark)

    by_code = {row.sector_code: row for row in found.rows}
    assert weights(found.rows) == {"s0": "60.00", "s1": "40.00", "s2": "0.00"}
    assert by_code["s0"].detail == "No composite in this run, so its Z counts as 0."
    assert by_code["s2"].detail == "No member with a weight and a close on the run's date."
    assert by_code["s2"].benchmark_weight == Decimal("0.0000")


def test_tilt_without_benchmark_weights_says_why() -> None:
    found = benchmark_tilt(TILT, candidates(["1"]), {})

    assert found.rows == ()
    assert found.detail is not None
    assert found.detail.startswith("No Nifty 500 member has a weight and a close")


# A run's moment and the members of the benchmark test: average caps 400, 300, 200 and 100
# crore and a flat close, so units are cap / 100 and each sector's share is its cap over 1,000.
# A fifth member has no bar, so it has no units and no close.
TAKEN = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)
MEMBERS: Mapping[str, tuple[str, int | None]] = {
    "Capital Goods": ("capital_goods", 400),
    "Information Technology": ("it", 300),
    "Fast Moving Consumer Goods": ("fmcg", 200),
    "Power": ("power", 100),
    "Healthcare": ("healthcare", None),
}


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def seed_benchmark(session: Session, store: RawStore) -> None:
    rows = "".join(
        f"Company {n},{industry},S{n},EQ,{isin(n)}\n" for n, industry in enumerate(MEMBERS, start=1)
    )
    import_constituents(
        session,
        store,
        index_code=NIFTY_500,
        as_of=date(2026, 9, 30),
        file_name="ind_nifty500list.csv",
        content=f"Company Name,Industry,Symbol,Series,ISIN Code\n{rows}".encode(),
        now=TAKEN,
    )
    artifact = RawArtifact(
        source=Source.UPSTOX, name="bars", sha256="0" * 64, content_type="x", size_bytes=0
    )
    cap_list = CapList(sha256="1" * 64, period_end=date(2026, 6, 30), entries=len(MEMBERS))
    session.add_all([artifact, cap_list])
    session.flush()
    session.add_all(
        CapListEntry(
            list_id=cap_list.id,
            isin=isin(n),
            rank=n,
            company_name=f"Company {n}",
            category=CapCategory.LARGE,
            average_crore=Decimal(cap or 1),
        )
        for n, (_, cap) in enumerate(MEMBERS.values(), start=1)
    )
    session.add(
        CapListCapture(
            list_id=cap_list.id,
            raw_artifact_id=artifact.id,
            captured_at=datetime(2026, 7, 15, tzinfo=UTC),
        )
    )
    ids = dict(session.execute(select(Instrument.isin, Instrument.id)).all())
    days = [date(2026, 1, 2) + timedelta(weeks=n) for n in range(47)]
    session.add_all(
        PriceBar(
            instrument_id=ids[isin(n)],
            timeframe=Timeframe.DAY,
            starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
            open=Decimal(100),
            high=Decimal(100),
            low=Decimal(100),
            close=Decimal(100),
            volume=1,
        )
        for n, (_, cap) in enumerate(MEMBERS.values(), start=1)
        if cap is not None
        for day in days
    )
    session.flush()


def test_benchmark_weights_are_each_sectors_share_of_units_times_close(
    session: Session, tmp_path: Path
) -> None:
    seed_benchmark(session, RawStore(tmp_path / "raw"))

    found = benchmark_weights(session, TAKEN)

    assert found == {
        "capital_goods": Decimal(40),
        "it": Decimal(30),
        "fmcg": Decimal(20),
        "power": Decimal(10),
    }


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW, step=timedelta(0))


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        add_themes(session)
        add_all_activity(session)
        session.commit()
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def audited(engine: Engine) -> list[AuditLog]:
    with Session(engine) as session:
        return list(session.scalars(select(AuditLog).order_by(AuditLog.id)))


TILTED = {"mode": "benchmark_tilt", "top_n": 4, "lambda": "1.5", "sector_cap": 25}


def test_settings_start_at_the_plans_defaults_and_are_audited_when_changed(
    client: TestClient, clean_ops: Engine
) -> None:
    assert client.get("/api/sectors/allocation").json() == {
        "mode": "concentrated",
        "top_n": 6,
        "lambda": "0.50",
        "sector_cap": 30,
        "tilt_low": "0.5",
        "tilt_high": "2",
    }

    saved = client.put("/api/sectors/allocation", json=TILTED)
    again = client.put("/api/sectors/allocation", json=TILTED | {"lambda": "1.50"})

    assert saved.status_code == 200
    assert saved.json() == again.json()
    assert client.get("/api/sectors/allocation").json()["lambda"] == "1.50"
    (row,) = audited(clean_ops)
    assert (row.action, row.entity_id, row.before, row.after) == (
        "set_allocation",
        "allocation",
        {"mode": "concentrated", "top_n": 6, "lambda": "0.50", "sector_cap": 30},
        {"mode": "benchmark_tilt", "top_n": 4, "lambda": "1.50", "sector_cap": 25},
    )


@pytest.mark.parametrize(
    "change",
    [
        {"top_n": 0},
        {"top_n": 25},
        {"top_n": "6"},
        {"lambda": "2.01"},
        {"lambda": "0.555"},
        {"lambda": "-1"},
        {"sector_cap": 4},
        {"sector_cap": 101},
        {"sector_cap": 30.5},
        {"mode": "equal"},
    ],
)
def test_refused_settings_change_nothing(
    client: TestClient, clean_ops: Engine, change: dict[str, Any]
) -> None:
    response = client.put("/api/sectors/allocation", json=TILTED | change)

    assert response.status_code == 422
    assert audited(clean_ops) == []
    assert client.get("/api/sectors/allocation").json()["mode"] == "concentrated"


def test_a_run_shows_weights_under_the_settings_in_force_when_read(client: TestClient) -> None:
    run = client.post("/api/sectors/runs").json()["result"]
    composites = {s["sector_code"]: s["composite"] for s in run["sectors"]}
    top = sorted(
        (code for code, value in composites.items() if value is not None),
        key=lambda code: -Decimal(composites[code]),
    )

    before = run["allocation"]
    client.put("/api/sectors/allocation", json={**TILTED, "mode": "concentrated"})
    after = client.get(f"/api/sectors/runs/{run['run']['id']}").json()["allocation"]

    assert before["settings"]["top_n"] == 6
    assert [row["sector_code"] for row in before["rows"]] == top[:6]
    assert [row["sector_code"] for row in after["rows"]] == top[:4]
    assert after["settings"] == {
        "mode": "concentrated",
        "top_n": 4,
        "lambda": "1.50",
        "sector_cap": 25,
        "tilt_low": "0.5",
        "tilt_high": "2",
    }
    for found in (before, after):
        total = sum(Decimal(row["weight"]) for row in found["rows"])
        assert total + Decimal(found["unallocated"]) == Decimal("100.00")


def test_a_tilted_run_without_prices_says_there_are_no_benchmark_weights(
    client: TestClient,
) -> None:
    client.put("/api/sectors/allocation", json=TILTED)

    found = client.post("/api/sectors/runs").json()["result"]["allocation"]

    assert found["rows"] == []
    assert found["settings"]["mode"] == "benchmark_tilt"
    assert found["detail"].startswith("No Nifty 500 member has a weight and a close")
