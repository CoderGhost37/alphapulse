from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from conftest import FakeClock
from fastapi.testclient import TestClient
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
    ResearchRun,
    Sector,
    SectorScore,
)
from alphapulse.models.enums import CapCategory, Source, Timeframe
from alphapulse.raw_store import RawStore
from alphapulse.scoring.allocation import (
    AllocationMode,
    AllocationSettings,
    set_allocation_settings,
)
from alphapulse.screen.funnel import Bucket, Held, Screen, ScreenStep, screen_run
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents

TAKEN = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)
EARLIER = datetime(2026, 8, 14, 4, 30, tzinfo=UTC)
TOP_TWO = AllocationSettings(top_n=2)

# The run's composites and early flags. With N = 2, concentrated holds capital goods and IT (the
# top two) and FMCG (early, above 0). Power is 4th and not early; chemicals is early with a
# composite below 0; healthcare has none.
COMPOSITES: Mapping[str, tuple[str | None, bool]] = {
    "capital_goods": ("1.0", False),
    "it": ("0.8", False),
    "fmcg": ("0.5", True),
    "power": ("0.3", False),
    "chemicals": ("-0.2", True),
    "healthcare": (None, False),
}


class Member(NamedTuple):
    industry: str
    # AMFI rank, or None for not on the list.
    rank: int | None
    # Daily traded values in crore, newest last, on the weekdays before the run's date.
    traded: Sequence[str]


def flat(value: str, sessions: int = 20) -> list[str]:
    return [value] * sessions


MEMBERS: Mapping[str, Member] = {
    # 21 sessions: an old 1000 is ignored, and the newest 20 are 40 to 59 in a shuffled order,
    # so the median is the mean of 49 and 50.
    "BIGCAP": Member("Capital Goods", 5, ["1000", *(str(40 + (n * 7) % 20) for n in range(20))]),
    "MIDCAP": Member("Capital Goods", 150, flat("9.999")),
    "TOPSMALL": Member("Capital Goods", 300, flat("30")),
    "EARLYSMALL": Member("Fast Moving Consumer Goods", 400, flat("30")),
    "THINSMALL": Member("Information Technology", 350, flat("20")),
    "UNLISTED": Member("Information Technology", None, flat("100")),
    "POWERBIG": Member("Power", 20, flat("100")),
    "POWERSMALL": Member("Power", 450, flat("40")),
    "CHEMSMALL": Member("Chemicals", 460, flat("40")),
    "HEALTHMID": Member("Healthcare", 200, flat("100")),
    "QUIET": Member("Fast Moving Consumer Goods", 30, flat("100", 19)),
}
# In the March file and not the September one, so it left the index on 30 Sep 2026.
LEFT = Member("Information Technology", 60, flat("100"))


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def weekdays_before(day: date, count: int) -> list[date]:
    found: list[date] = []
    while len(found) < count:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            found.append(day)
    return found[::-1]


def constituents(members: Mapping[str, Member]) -> bytes:
    rows = "".join(
        f"{symbol} Ltd,{member.industry},{symbol},EQ,{isin(n)}\n"
        for n, (symbol, member) in enumerate(members.items(), start=1)
    )
    return f"Company Name,Industry,Symbol,Series,ISIN Code\n{rows}".encode()


def bar(instrument_id: int, day: date, crore: str) -> PriceBar:
    # Close 100, so volume is crore times 10^5.
    return PriceBar(
        instrument_id=instrument_id,
        timeframe=Timeframe.DAY,
        starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
        open=Decimal(100),
        high=Decimal(100),
        low=Decimal(100),
        close=Decimal(100),
        volume=int(Decimal(crore) * 10**5),
    )


def add_run(session: Session, taken_at: datetime) -> int:
    run = ResearchRun(taken_at=taken_at, method="test", fingerprint=f"{taken_at:%Y%m%d}".zfill(64))
    session.add(run)
    session.flush()
    for code in session.scalars(select(Sector.code)):
        composite, early = COMPOSITES.get(code, (None, False))
        session.add(
            SectorScore(
                run_id=run.id,
                sector_code=code,
                composite=None if composite is None else Decimal(composite),
                weight_used=Decimal(0) if composite is None else Decimal(1),
                factors_used=0 if composite is None else 1,
                stage_detail="Not staged in this test.",
                early=early,
            )
        )
    session.flush()
    return run.id


def seed(session: Session, store: RawStore) -> int:
    """The members, the AMFI list, the bars and a run at TAKEN. Returns the run's id."""
    everyone = {**MEMBERS, "LEFT": LEFT}
    for as_of, members in ((date(2026, 3, 31), everyone), (date(2026, 9, 30), MEMBERS)):
        import_constituents(
            session,
            store,
            index_code=NIFTY_500,
            as_of=as_of,
            file_name="ind_nifty500list.csv",
            content=constituents(members),
            now=TAKEN,
        )
    artifact = RawArtifact(
        source=Source.AMFI, name="caps", sha256="0" * 64, content_type="x", size_bytes=0
    )
    listed = {symbol: member for symbol, member in everyone.items() if member.rank is not None}
    cap_list = CapList(sha256="1" * 64, period_end=date(2026, 6, 30), entries=len(listed))
    session.add_all([artifact, cap_list])
    session.flush()
    categories = [(100, CapCategory.LARGE), (250, CapCategory.MID)]
    ids = dict(session.execute(select(Instrument.symbol, Instrument.id)).all())
    numbers = {symbol: n for n, symbol in enumerate(everyone, start=1)}
    for symbol, member in listed.items():
        assert member.rank is not None
        session.add(
            CapListEntry(
                list_id=cap_list.id,
                isin=isin(numbers[symbol]),
                rank=member.rank,
                company_name=symbol,
                category=next(
                    (c for top, c in categories if member.rank <= top), CapCategory.SMALL
                ),
                average_crore=Decimal(1000),
            )
        )
        # A bar in the list's six months gives the member units for benchmark tilt.
        session.add(bar(ids[symbol], date(2026, 3, 2), "1"))
    session.add(
        CapListCapture(
            list_id=cap_list.id,
            raw_artifact_id=artifact.id,
            captured_at=datetime(2026, 7, 15, tzinfo=UTC),
        )
    )
    for symbol, member in everyone.items():
        days = weekdays_before(TAKEN.astimezone(IST).date(), len(member.traded))
        session.add_all(
            bar(ids[symbol], day, value) for day, value in zip(days, member.traded, strict=True)
        )
    # Old bars outside the 40 days do not make up QUIET's missing session.
    session.add(bar(ids["QUIET"], date(2026, 9, 1), "100"))
    session.flush()
    return add_run(session, TAKEN)


@pytest.fixture
def seeded(session: Session, tmp_path: Path) -> int:
    run_id = seed(session, RawStore(tmp_path / "raw"))
    set_allocation_settings(session, TOP_TWO, now=TAKEN)
    return run_id


def outcomes(found: Screen) -> dict[str, tuple[ScreenStep | None, str | None]]:
    return {name.symbol or "": (name.dropped_at, name.reason) for name in found.names}


def test_concentrated_walks_each_member_to_its_first_failed_step(
    session: Session, seeded: int
) -> None:
    found = screen_run(session, seeded)

    assert outcomes(found) == {
        "BIGCAP": (None, None),
        "MIDCAP": (
            ScreenStep.LIQUIDITY,
            "Median traded value ₹9.99 crore over the last 20 sessions is below the ₹10 crore "
            "floor for mid caps.",
        ),
        "TOPSMALL": (None, None),
        "EARLYSMALL": (None, None),
        "THINSMALL": (
            ScreenStep.LIQUIDITY,
            "Median traded value ₹20.00 crore over the last 20 sessions is below the ₹25 crore "
            "floor for small caps.",
        ),
        "UNLISTED": (
            ScreenStep.MARKET_CAP,
            "Not on the AMFI list in use (six months to 30 Jun 2026), so it has no market-cap "
            "bucket.",
        ),
        "POWERBIG": (
            ScreenStep.SECTORS,
            "Power is 4th by composite (+0.30), outside the top 2, and not early, so it has no "
            "weight.",
        ),
        "POWERSMALL": (
            ScreenStep.SECTORS,
            "Power is 4th by composite (+0.30), outside the top 2, and not early, so it has no "
            "weight.",
        ),
        "CHEMSMALL": (
            ScreenStep.SECTORS,
            "Chemicals is 5th by composite (-0.20), outside the top 2, and early but its "
            "composite is -0.20, not above 0, so it has no weight.",
        ),
        "HEALTHMID": (ScreenStep.SECTORS, "Healthcare has no composite in this run, so no weight."),
        "QUIET": (
            ScreenStep.LIQUIDITY,
            "Not enough recent trading: 19 sessions in the 40 days to 20 Nov 2026, 20 needed.",
        ),
    }
    held = {s.sector_code: s.held_as for s in found.sectors if s.held_as is not None}
    assert held == {"capital_goods": Held.TOP_N, "it": Held.TOP_N, "fmcg": Held.EARLY}


def test_the_median_is_the_mean_of_the_middle_two_of_the_newest_20_sessions(
    session: Session, seeded: int
) -> None:
    by_symbol = {name.symbol: name for name in screen_run(session, seeded).names}

    big = by_symbol["BIGCAP"].liquidity
    assert (big.median, big.sessions, big.last_session) == (Decimal("49.5"), 20, date(2026, 11, 19))
    assert by_symbol["MIDCAP"].liquidity.median == Decimal("9.999")
    assert by_symbol["QUIET"].liquidity.median is None
    assert (by_symbol["BIGCAP"].bucket, by_symbol["THINSMALL"].bucket) == (
        Bucket.LARGE,
        Bucket.SMALL,
    )


def test_membership_is_read_on_the_runs_date(session: Session, seeded: int) -> None:
    earlier = add_run(session, EARLIER)

    now = {name.symbol for name in screen_run(session, seeded).names}
    then = {name.symbol for name in screen_run(session, earlier).names}

    assert "LEFT" not in now
    assert then == now | {"LEFT"}


def test_benchmark_tilt_holds_every_weighted_sector_and_gates_small_caps_by_rank_or_early(
    session: Session, seeded: int
) -> None:
    set_allocation_settings(
        session, AllocationSettings(AllocationMode.BENCHMARK_TILT, top_n=2), now=TAKEN
    )

    found = screen_run(session, seeded)
    result = outcomes(found)

    assert result["POWERSMALL"] == (
        ScreenStep.MARKET_CAP,
        "Small cap (AMFI rank 450) in Power, which is neither in the top 2 sectors by composite "
        "nor early.",
    )
    assert result["CHEMSMALL"] == (None, None)
    assert result["POWERBIG"] == (None, None)
    assert result["HEALTHMID"] == (None, None)
    held = {s.sector_code: s.held_as for s in found.sectors if s.held_as is not None}
    assert set(held) == {"capital_goods", "it", "fmcg", "power", "chemicals", "healthcare"}
    assert set(held.values()) == {Held.BENCHMARK_TILT}


def test_counts_add_up_step_by_step(session: Session, seeded: int) -> None:
    steps = screen_run(session, seeded).steps

    assert [(s.step, s.entered, s.dropped, s.passed) for s in steps] == [
        (ScreenStep.NIFTY_500, 11, 0, 11),
        (ScreenStep.SECTORS, 11, 4, 7),
        (ScreenStep.MARKET_CAP, 7, 1, 6),
        (ScreenStep.LIQUIDITY, 6, 3, 3),
        (ScreenStep.QUALITY, 3, None, None),
        (ScreenStep.WITHIN_SECTOR, 3, None, None),
    ]
    assert [s.built for s in steps] == [True, True, True, True, False, False]
    assert all(s.needs for s in steps if not s.built)


def test_without_an_amfi_list_every_held_name_drops_at_the_market_cap_step(
    session: Session, seeded: int
) -> None:
    for capture in session.scalars(select(CapListCapture)):
        capture.captured_at = TAKEN + timedelta(days=1)
    session.flush()

    found = screen_run(session, seeded)

    reasons = {name.reason for name in found.names if name.dropped_at == ScreenStep.MARKET_CAP}
    assert reasons == {"No AMFI market-cap list had been loaded by the run's moment."}
    assert found.cap_list is None
    assert found.steps[2].passed == 0


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"))
        set_allocation_settings(session, TOP_TWO, now=TAKEN)
        session.commit()
    clock = FakeClock(TAKEN, step=timedelta(0))
    with TestClient(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def audited(engine: Engine) -> list[AuditLog]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(AuditLog).where(AuditLog.action == "set_screen").order_by(AuditLog.id)
            )
        )


def run_id(engine: Engine) -> int:
    with Session(engine) as session:
        return session.scalars(select(ResearchRun.id)).one()


def test_the_screen_uses_the_floors_in_force_when_read(
    client: TestClient, clean_ops: Engine
) -> None:
    before = client.get(f"/api/screen/runs/{run_id(clean_ops)}").json()
    client.put("/api/screen/settings", json={"large_mid_floor": "9", "small_floor": "20"})
    after = client.get(f"/api/screen/runs/{run_id(clean_ops)}").json()

    def passed(screen: dict[str, Any]) -> set[str]:
        return {name["symbol"] for name in screen["names"] if name["dropped_at"] is None}

    assert passed(after) - passed(before) == {"MIDCAP", "THINSMALL"}
    assert (before["settings"], after["settings"]) == (
        {"large_mid_floor": "10", "small_floor": "25"},
        {"large_mid_floor": "9", "small_floor": "20"},
    )
    assert before["allocation"] == {"mode": "concentrated", "top_n": 2}
    assert before["day"] == "2026-11-20"
    assert before["cap_list"]["period_end"] == "2026-06-30"
    big = next(name for name in before["names"] if name["symbol"] == "BIGCAP")
    assert (big["traded_value"], big["bucket"], big["amfi_rank"]) == ("49.5", "large", 5)
    (row,) = audited(clean_ops)
    assert (row.entity_id, row.before, row.after) == (
        "screen",
        {"large_mid_floor": 10, "small_floor": 25},
        {"large_mid_floor": 9, "small_floor": 20},
    )


def test_settings_start_at_the_plans_floors_and_the_same_again_writes_nothing(
    client: TestClient, clean_ops: Engine
) -> None:
    assert client.get("/api/screen/settings").json() == {
        "large_mid_floor": "10",
        "small_floor": "25",
    }

    same = client.put("/api/screen/settings", json={"large_mid_floor": "10", "small_floor": "25"})

    assert same.status_code == 200
    assert audited(clean_ops) == []


@pytest.mark.parametrize(
    "change",
    [
        {"large_mid_floor": "0"},
        {"small_floor": "1001"},
        {"small_floor": 25},
        {"large_mid_floor": "10.5"},
        {"large_mid_floor": "\uff11\uff10"},
        {"extra": 1},
    ],
)
def test_refused_settings_change_nothing(
    client: TestClient, clean_ops: Engine, change: dict[str, Any]
) -> None:
    response = client.put(
        "/api/screen/settings", json={"large_mid_floor": "12", "small_floor": "30"} | change
    )

    assert response.status_code == 422
    assert audited(clean_ops) == []
    assert client.get("/api/screen/settings").json() == {
        "large_mid_floor": "10",
        "small_floor": "25",
    }


def test_an_unknown_run_is_not_found(client: TestClient) -> None:
    assert client.get("/api/screen/runs/999").status_code == 404
