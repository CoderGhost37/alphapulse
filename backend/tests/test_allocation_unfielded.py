"""A selected sector the screen can shortlist no name in gets no weight in concentrated mode,
and the screen, the Sectors screen and the proposal all read those weights.
"""

from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from api_client import api_client
from company_seed import NOW
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from test_screen_gates import metric_sets, seed  # noqa: F401

from alphapulse.api import create_app
from alphapulse.models import ResearchRunFactor
from alphapulse.models.enums import Factor, FactorRunStatus, ZKind
from alphapulse.raw_store import RawStore
from alphapulse.scoring.allocation import NoCandidate
from alphapulse.screen.funnel import ScreenSettings, ScreenStep, screen_run, set_screen_settings
from alphapulse.settings import Settings

BANKS_NO_SCORE = "no company in Banks can have a company score: it has 1 member, and a Z needs 5"


@pytest.fixture
def seeded(session: Session, tmp_path: Path) -> int:
    return seed(session, RawStore(tmp_path / "raw"))


def test_a_sector_no_member_of_which_can_be_scored_gets_no_weight(
    session: Session, seeded: int
) -> None:
    # The run selects capital goods and banks. Banks has one member, so no bank can have a
    # company score; capital goods alone is weighed, at the 30% cap.
    found = screen_run(session, seeded)

    sectors = {sector.sector_code: sector for sector in found.sectors}
    banks = sectors["banks"]
    assert banks.weight == Decimal("0.00")
    assert banks.no_candidate is not None
    assert (banks.no_candidate.reason, banks.no_candidate.detail) == (
        NoCandidate.NO_COMPANY_SCORE,
        BANKS_NO_SCORE,
    )
    assert banks.held_as is not None
    assert (sectors["capital_goods"].weight, sectors["capital_goods"].no_candidate) == (
        Decimal("30.00"),
        None,
    )
    assert found.weights.unallocated == Decimal("70.00")
    # The bank still shows where it stopped, not a step 2 drop.
    (bank,) = (name for name in found.names if name.sector_code == "banks")
    assert bank.dropped_at == ScreenStep.WITHIN_SECTOR


def test_a_sector_whose_every_company_fails_the_screen_gets_no_weight(
    session: Session, seeded: int
) -> None:
    # Every member trades ₹100 crore a day, below a floor of ₹1,000 crore.
    set_screen_settings(session, ScreenSettings(large_mid_floor=1000), now=NOW)

    found = screen_run(session, seeded)

    capital_goods = next(row for row in found.weights.rows if row.sector_code == "capital_goods")
    assert capital_goods.weight == Decimal("0.00")
    assert capital_goods.no_candidate is not None
    assert (capital_goods.no_candidate.reason, capital_goods.no_candidate.detail) == (
        NoCandidate.NONE_PASSED,
        "no company in Capital goods passed the screen in this run (of its 9 members, 9 at "
        "liquidity)",
    )
    assert capital_goods.detail == f"No weight: {capital_goods.no_candidate.detail}."
    assert [row.weight for row in found.weights.rows] == [Decimal("0.00")] * 2
    assert found.weights.unallocated == Decimal("100.00")
    assert found.weights.detail == (
        "No selected sector can field a candidate, so the whole book is unallocated."
    )


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        run_id = seed(session, RawStore(tmp_path / "raw"))
        # The Sectors screen reads a run through its factor rows; none built is enough here.
        session.add_all(
            ResearchRunFactor(
                run_id=run_id,
                factor=factor,
                weight=Decimal(1),
                status=FactorRunStatus.NOT_BUILT,
                z_kind=ZKind.ACROSS_SECTORS,
                scale_rule=None,
                values_count=0,
            )
            for factor in Factor
        )
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def newest(client: TestClient) -> int:
    return int(client.get("/api/sectors/runs").json()["runs"][0]["id"])


def test_the_sectors_screen_lists_a_sector_with_no_weight_and_why(client: TestClient) -> None:
    run_id = newest(client)
    rows = client.get(f"/api/sectors/runs/{run_id}").json()["allocation"]["rows"]

    assert [(row["sector_code"], row["weight"]) for row in rows] == [
        ("capital_goods", "30.00"),
        ("banks", "0.00"),
    ]
    assert rows[1]["no_candidate"] == {"reason": "no_company_score", "detail": BANKS_NO_SCORE}
    assert rows[1]["selected_as"] == "top_n"
    screened = client.get(f"/api/screen/runs/{run_id}").json()["sectors"]
    banks = next(sector for sector in screened if sector["sector_code"] == "banks")
    assert (banks["held_as"], banks["weight"], banks["no_candidate"]["reason"]) == (
        "top_n",
        "0.00",
        "no_company_score",
    )
