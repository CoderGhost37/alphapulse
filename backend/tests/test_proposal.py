from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from company_seed import NOW
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_candidates import at
from test_screen_gates import metric_sets, seed  # noqa: F401

from alphapulse.api import create_app
from alphapulse.candidates.proposal import (
    MixTarget,
    Name,
    Proposal,
    ProposalSettings,
    ProposalSource,
    Shortfall,
    StockWeighting,
    propose,
)
from alphapulse.models import AuditLog
from alphapulse.models.enums import CandidateState
from alphapulse.raw_store import RawStore
from alphapulse.scoring.allocation import (
    Allocation,
    AllocationMode,
    AllocationSettings,
    NoCandidate,
    Row,
    Unfielded,
)
from alphapulse.screen.funnel import Bucket
from alphapulse.settings import Settings

CANDIDATES = ProposalSource.CANDIDATES
SHORTLIST = ProposalSource.SHORTLIST
OPEN = ProposalSettings(stock_cap=100, sector_cap=100)


def run_weights(sectors: dict[str, str], unallocated: str = "0.00") -> Allocation:
    """The run's sector weights as the allocation shows them, largest first."""
    return Allocation(
        AllocationSettings(),
        tuple(
            Row(code, code.title(), None, Decimal(1), None, Decimal(weight), None, None, None)
            for code, weight in sectors.items()
        ),
        Decimal(unallocated),
        None,
    )


def name(
    symbol: str, sector: str, composite: str | None = None, bucket: Bucket = Bucket.LARGE
) -> Name:
    return Name(
        instrument_id=hash(symbol),
        isin=f"INE{symbol}",
        symbol=symbol,
        name=f"{symbol} Ltd",
        sector_code=sector,
        sector_name=sector.title(),
        composite=None if composite is None else Decimal(composite),
        bucket=bucket,
    )


def weights(found: Proposal) -> dict[str, str]:
    return {
        stock.name.symbol or "": f"{stock.weight}"
        for sector in found.sectors
        for stock in sector.stocks
    }


def shortfalls(found: Proposal) -> list[tuple[Shortfall, str | None, str, str]]:
    return [
        (part.shortfall, part.sector_code, f"{part.weight}", part.detail)
        for part in found.shortfalls
    ]


def total(found: Proposal) -> Decimal:
    stocks = sum((stock.weight for sector in found.sectors for stock in sector.stocks), Decimal(0))
    return stocks + found.unallocated


def test_equal_weighting_splits_a_sector_by_largest_remainder() -> None:
    found = propose(
        OPEN,
        CANDIDATES,
        run_weights({"autos": "20.00", "it": "80.00"}),
        [name("A", "autos"), name("B", "autos"), name("C", "autos"), name("I", "it")],
        run=None,
    )

    assert weights(found) == {"A": "6.67", "B": "6.67", "C": "6.66", "I": "80.00"}
    assert [sector.weight for sector in found.sectors] == [Decimal("20.00"), Decimal("80.00")]
    assert found.unallocated == Decimal(0)
    assert total(found) == Decimal("100.00")


def test_score_weighting_is_in_proportion_to_exp_of_the_composite() -> None:
    found = propose(
        ProposalSettings(StockWeighting.SCORE, stock_cap=100, sector_cap=100),
        CANDIDATES,
        run_weights({"autos": "20.00", "it": "80.00"}),
        [
            name("LOW", "autos", "-1"),
            name("MID", "autos", "0"),
            name("TOP", "autos", "1"),
            name("I", "it", "0.5"),
        ],
        run=None,
    )

    # 20 * e^z / (e + 1 + 1/e): 13.3048, 4.8946 and 1.8006, the spare cent to the largest
    # remainder.
    assert weights(found) == {"TOP": "13.31", "MID": "4.89", "LOW": "1.80", "I": "80.00"}
    autos = found.sectors[0]
    assert [stock.term for stock in autos.stocks] == [
        Decimal("2.7183"),
        Decimal("1.0000"),
        Decimal("0.3679"),
    ]
    assert all(stock.detail is None for stock in autos.stocks)


def test_a_name_without_a_composite_takes_the_equal_share_and_says_so() -> None:
    found = propose(
        ProposalSettings(StockWeighting.SCORE, stock_cap=100, sector_cap=100),
        CANDIDATES,
        run_weights({"autos": "30.00"}, unallocated="70.00"),
        [name("TOP", "autos", "1"), name("MID", "autos", "0"), name("NEW", "autos")],
        run=None,
    )

    # NEW takes 30 / 3; the others share 20 as e to 1.
    assert weights(found) == {"TOP": "14.62", "NEW": "10.00", "MID": "5.38"}
    new = next(stock for stock in found.sectors[0].stocks if stock.name.symbol == "NEW")
    assert new.detail == (
        "No company score at the run's moment, so it takes the sector's equal share before caps."
    )


def test_a_capped_stock_passes_its_excess_to_the_rest_of_its_sector() -> None:
    found = propose(
        ProposalSettings(StockWeighting.SCORE, stock_cap=12, sector_cap=100),
        CANDIDATES,
        run_weights({"autos": "30.00", "it": "70.00"}),
        [
            name("BIG", "autos", "2"),
            name("A", "autos", "0"),
            name("B", "autos", "0"),
            name("I1", "it"),
            name("I2", "it"),
            name("I3", "it"),
        ],
        run=None,
    )

    # BIG's raw 23.61 is held at 12; A and B split the other 18 equally. IT's 70 cannot fit
    # three names at 12, so 34 is unallocated.
    assert weights(found) == {
        "BIG": "12.00",
        "A": "9.00",
        "B": "9.00",
        "I1": "12.00",
        "I2": "12.00",
        "I3": "12.00",
    }
    big = found.sectors[0].stocks[0]
    assert (big.capped, big.detail) == (True, "Held at the 12% stock cap.")
    assert shortfalls(found) == [
        (
            Shortfall.STOCK_CAP,
            "it",
            "34.00",
            "Every name in It is at the 12% stock cap, so the sector places 36.00% of its "
            "70.00%: 34.00% unallocated.",
        )
    ]
    assert f"{found.sectors[1].weight}" == "36.00"
    assert total(found) == Decimal("100.00")


def test_the_sector_cap_holds_the_runs_weight_and_leaves_the_rest() -> None:
    found = propose(
        ProposalSettings(),
        CANDIDATES,
        run_weights({"banks": "45.50", "it": "30.00"}, unallocated="24.50"),
        [name(f"B{n}", "banks") for n in range(1, 7)] + [name(f"I{n}", "it") for n in range(5)],
        run=None,
    )

    banks = found.sectors[0]
    assert (f"{banks.run_weight}", f"{banks.weight}", banks.capped) == ("45.50", "30.00", True)
    assert {stock.weight for stock in banks.stocks} == {Decimal("5.00")}
    assert shortfalls(found) == [
        (Shortfall.RUN, None, "24.50", "The run's sector weights leave 24.50% unallocated."),
        (
            Shortfall.SECTOR_CAP,
            "banks",
            "15.50",
            "Banks is held at the 30% sector cap, below its 45.50% in the run: 15.50% unallocated.",
        ),
    ]
    assert found.unallocated == Decimal("40.00")
    assert total(found) == Decimal("100.00")


@pytest.mark.parametrize(
    ("source", "detail"),
    [
        (CANDIDATES, "No candidate yet in Autos: 14.02% unallocated."),
        (SHORTLIST, "No shortlisted name in Autos: 14.02% unallocated."),
    ],
)
def test_a_held_sector_with_no_chosen_name_is_unallocated(
    source: ProposalSource, detail: str
) -> None:
    found = propose(
        ProposalSettings(),
        source,
        run_weights({"it": "29.98", "banks": "28.00", "fmcg": "28.00", "autos": "14.02"}),
        [name(f"I{n}", "it") for n in range(4)]
        + [name(f"B{n}", "banks") for n in range(4)]
        + [name(f"F{n}", "fmcg") for n in range(4)],
        run=None,
    )

    assert [sector.sector_code for sector in found.sectors] == ["it", "banks", "fmcg"]
    assert shortfalls(found) == [(Shortfall.NO_NAME, "autos", "14.02", detail)]
    assert (found.invested, found.unallocated) == (Decimal("85.98"), Decimal("14.02"))


def test_a_chosen_name_in_a_sector_without_weight_gets_none_and_says_why() -> None:
    found = propose(
        ProposalSettings(),
        CANDIDATES,
        run_weights({"it": "30.00"}, unallocated="70.00"),
        [name("TCS", "it"), name("SUN", "pharma")],
        run=None,
    )

    assert [(item.name.symbol, item.detail) for item in found.outside] == [
        ("SUN", "Pharma has no weight in this run, so SUN gets none.")
    ]
    assert weights(found) == {"TCS": "8.00"}


def test_a_sector_that_cannot_field_a_candidate_leaves_nothing_unallocated() -> None:
    missing = Unfielded(NoCandidate.NONE_PASSED, "no company in Media passed the screen")
    sectors = run_weights({"it": "30.00", "autos": "30.00", "fmcg": "30.00", "banks": "10.00"})
    skipped = Row("media", "Media", None, Decimal(1), None, Decimal("0.00"), None, None, None)
    found = propose(
        ProposalSettings(),
        SHORTLIST,
        Allocation(
            sectors.settings,
            (*sectors.rows, replace(skipped, no_candidate=missing)),
            Decimal("0.00"),
            None,
        ),
        [name(f"{code}{n}", code) for code in ("it", "autos", "fmcg", "banks") for n in range(4)]
        + [name("TV", "media")],
        run=None,
    )

    assert (found.invested, found.unallocated, found.shortfalls) == (
        Decimal("100.00"),
        Decimal("0.00"),
        (),
    )
    assert [(item.name.symbol, item.detail) for item in found.outside] == [
        (
            "TV",
            "Media has no weight in this run (no company in Media passed the screen), so TV "
            "gets none.",
        )
    ]


def test_in_benchmark_tilt_a_sector_with_nothing_shortlisted_keeps_its_weight_as_cash() -> None:
    missing = Unfielded(NoCandidate.NO_COMPANY_SCORE, "no company in Media can have a score")
    rows = run_weights({"it": "99.74", "media": "0.26"}).rows
    tilted = Allocation(
        AllocationSettings(AllocationMode.BENCHMARK_TILT),
        (rows[0], replace(rows[1], no_candidate=missing)),
        Decimal("0.00"),
        None,
    )

    found = propose(OPEN, SHORTLIST, tilted, [name("TCS", "it")], run=None)

    assert shortfalls(found) == [
        (Shortfall.NO_NAME, "media", "0.26", "No shortlisted name in Media: 0.26% unallocated.")
    ]
    assert (found.invested, found.unallocated) == (Decimal("99.74"), Decimal("0.26"))


def test_weights_and_unallocated_sum_to_exactly_100() -> None:
    sectors = {"a": "33.34", "b": "33.33", "c": "21.11", "d": "12.22"}
    found = propose(
        ProposalSettings(StockWeighting.SCORE, stock_cap=9, sector_cap=30),
        CANDIDATES,
        run_weights(sectors),
        [name(f"{code}{n}", code, f"0.{n}") for code in sectors for n in range(1, 4)]
        + [name("d4", "d", "-2.9")],
        run=None,
    )

    assert total(found) == Decimal("100.00")
    for sector in found.sectors:
        assert sum((stock.weight for stock in sector.stocks), Decimal(0)) == sector.weight
        assert all(
            stock.weight == stock.weight.quantize(Decimal("0.01")) for stock in sector.stocks
        )
    assert sum((part.weight for part in found.shortfalls), Decimal(0)) == found.unallocated


def test_the_mix_shows_each_bucket_and_the_gap_only_with_a_target() -> None:
    chosen = [
        name("L1", "it", bucket=Bucket.LARGE),
        name("L2", "it", bucket=Bucket.LARGE),
        name("M1", "it", bucket=Bucket.MID),
        name("X1", "it", bucket=Bucket.NOT_IN_LIST),
    ]
    sectors = run_weights({"it": "30.00"}, unallocated="70.00")

    plain = propose(ProposalSettings(), CANDIDATES, sectors, chosen, run=None)
    target = ProposalSettings(mix_target=MixTarget(60, 30, 10))
    aimed = propose(target, CANDIDATES, sectors, chosen, run=None)

    assert [(row.bucket, f"{row.weight}", f"{row.share}", row.gap) for row in plain.mix] == [
        (Bucket.LARGE, "15.00", "50.00", None),
        (Bucket.MID, "7.50", "25.00", None),
        (Bucket.SMALL, "0.00", "0.00", None),
        (Bucket.NOT_IN_LIST, "7.50", "25.00", None),
    ]
    assert [(row.bucket, row.target, f"{row.gap}") for row in aimed.mix] == [
        (Bucket.LARGE, 60, "-10.00"),
        (Bucket.MID, 30, "-5.00"),
        (Bucket.SMALL, 10, "-10.00"),
        (Bucket.NOT_IN_LIST, None, "None"),
    ]


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"))
        for symbol, state in (
            ("S2", CandidateState.CANDIDATE),
            ("S3", CandidateState.WATCHLIST),
            ("S5", CandidateState.RESEARCHING),
            ("S6", CandidateState.REJECTED),
            ("S9", CandidateState.CANDIDATE),
        ):
            at(session, symbol, state)
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def summary(body: dict[str, Any]) -> tuple[dict[str, str], list[tuple[str, str | None, str]]]:
    return (
        {
            stock["symbol"]: stock["weight"]
            for sector in body["sectors"]
            for stock in sector["stocks"]
        },
        [(part["shortfall"], part["sector_code"], part["weight"]) for part in body["shortfalls"]],
    )


def test_candidates_take_the_runs_weights_and_the_shortlist_previews_them(
    client: TestClient,
) -> None:
    # The run selects capital goods and banks, but no bank can have a company score, so banks
    # gets no weight and capital goods alone is held, at the 30% cap: 70% is cash.
    candidates = client.get("/api/proposal").json()
    shortlist = client.get("/api/proposal", params={"run_id": 1, "source": "shortlist"}).json()

    assert candidates["run"] == {"id": 1, "taken_at": "2026-11-20T10:00:00+05:30"}
    assert summary(candidates) == (
        {"S2": "8.00", "S3": "8.00"},
        [("run", None, "70.00"), ("stock_cap", "capital_goods", "14.00")],
    )
    assert [item["symbol"] for item in candidates["outside"]] == ["S9"]
    assert candidates["outside"][0]["detail"].startswith(
        "Banks has no weight in this run (no company in Banks can have a company score"
    )
    assert summary(shortlist) == (
        {"S2": "6.00", "S3": "6.00", "S5": "6.00", "S6": "6.00", "S7": "6.00"},
        [("run", None, "70.00")],
    )
    assert (shortlist["invested"], shortlist["unallocated"]) == ("30.00", "70.00")
    assert [row["bucket"] for row in candidates["mix"]] == ["large", "mid", "small"]
    assert candidates["mix"][0]["share"] == "100.00"
    assert [item["item"] for item in candidates["waiting"]] == ["drift", "review_thesis"]
    assert client.get("/api/proposal", params={"run_id": 99}).status_code == 404


def test_without_a_run_nothing_is_proposed(clean_ops: Engine, tmp_path: Path) -> None:
    with api_client(create_app(Settings(raw_data_dir=tmp_path))) as client:
        body = client.get("/api/proposal").json()

    assert (body["run"], body["sectors"], body["unallocated"], body["detail"]) == (
        None,
        [],
        "100.00",
        "No research run yet. Take one on the Sectors screen.",
    )


SCORED = {
    "stock_weighting": "score",
    "stock_cap": "10",
    "sector_cap": "40",
    "mix_target": {"large": "60", "mid": "30", "small": "10"},
}


def test_settings_start_at_the_defaults_and_each_change_is_audited_once(
    client: TestClient, clean_ops: Engine
) -> None:
    default = client.get("/api/proposal/settings").json()
    saved = client.put("/api/proposal/settings", json=SCORED)
    again = client.put("/api/proposal/settings", json=SCORED)
    proposed = client.get("/api/proposal").json()

    assert default == {
        "stock_weighting": "equal",
        "stock_cap": 8,
        "sector_cap": 30,
        "mix_target": None,
    }
    expected = {
        "stock_weighting": "score",
        "stock_cap": 10,
        "sector_cap": 40,
        "mix_target": {"large": 60, "mid": 30, "small": 10},
    }
    assert saved.json() == again.json() == expected
    assert proposed["settings"] == expected
    with Session(clean_ops) as session:
        audit = session.scalars(
            select(AuditLog).where(AuditLog.entity_type == "user_settings")
        ).all()
    assert [(row.action, row.entity_id, row.before, row.after) for row in audit] == [
        (
            "set_proposal",
            "proposal",
            {"stock_weighting": "equal", "stock_cap": 8, "sector_cap": 30, "mix_target": None},
            expected,
        )
    ]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"stock_cap": "0"}, "The stock cap is '0'. Choose a whole percent from 1 to 100."),
        ({"stock_cap": "8.5"}, "The stock cap is '8.5'. Choose a whole percent from 1 to 100."),
        ({"sector_cap": "4"}, "The sector cap is '4'. Choose a whole percent from 5 to 100."),
        (
            {"mix_target": {"large": "60", "mid": "20", "small": "10"}},
            "The target mix sums to 90%. Make large, mid and small caps sum to 100%.",
        ),
        (
            {"mix_target": {"large": "x", "mid": "90", "small": "10"}},
            "The large cap target is 'x'. Choose a whole percent from 0 to 100.",
        ),
    ],
)
def test_refused_settings_say_why_and_change_nothing(
    client: TestClient, change: dict[str, Any], message: str
) -> None:
    refused = client.put("/api/proposal/settings", json=SCORED | change)

    assert (refused.status_code, refused.json()["detail"]) == (422, message)
    assert client.get("/api/proposal/settings").json()["stock_weighting"] == "equal"
