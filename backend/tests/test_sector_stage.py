from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from scoring_seed import RECENT_GROWTH, add_activity_series
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.models import (
    CapList,
    CapListCapture,
    CapListEntry,
    IndexBar,
    Instrument,
    PriceBar,
    RawArtifact,
)
from alphapulse.models.enums import CapCategory, SectorStage, Source, Timeframe
from alphapulse.raw_store import RawStore
from alphapulse.scoring import stage
from alphapulse.scoring.runs import TakeOutcome, run_view, take_run
from alphapulse.scoring.stage import Rs, StageReading
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents

# 10:00 IST on Friday 20 Nov 2026, so the newest week ends that day.
NOW = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)
WEEK = date(2026, 11, 20)
WEEKS = 77

INDUSTRIES = {
    "fmcg": "Fast Moving Consumer Goods",
    "autos": "Automobile and Auto Components",
    "capital_goods": "Capital Goods",
    "power": "Power",
    "it": "Information Technology",
    "metals_mining": "Metals & Mining",
    "chemicals": "Chemicals",
    "textiles": "Textiles",
    "healthcare": "Healthcare",
    "oil_gas": "Oil Gas & Consumable Fuels",
}
STARTING_UP = (SectorStage.STARTING, SectorStage.JUST_STARTED)


def friday(n: int) -> date:
    return WEEK - timedelta(weeks=n)


def weekly(tail: Sequence[int], weeks: int = WEEKS, base: int = 100) -> dict[date, int]:
    """A close every Friday, newest first: `tail`, then `base` back to the oldest week read."""
    return {friday(n): tail[n] if n < len(tail) else base for n in range(weeks)}


# One member per sector and a flat Nifty 500, so RS is the member's close over its oldest.
#   fmcg: flat, so the trend is exactly 1 now and 4 weeks before: not started.
#   autos: 80 four weeks ago, 95 now. Before 80 x 26 / 2,580 = 0.8062, now 95 x 26 / 2,575 =
#     0.9592: below 1 and rising, starting.
#   capital_goods: 101 to 108 over the last 8 weeks. Now 108 x 26 / 2,636 = 1.0653, before
#     104 x 26 / 2,610 = 1.0360, above 1 for 8 weeks: just started.
#   power: 101 to 109 over 9 weeks. Now 1.0715, before 1.0440, above 1 for 9 weeks: underway.
#   it: 120 for three weeks, then 110 for four. Now 110 x 26 / 2,700 = 1.0593, before
#     120 x 26 / 2,660 = 1.1729: above 1 and falling, fading.
#   metals_mining: doubles every week for 29 weeks, so the trend is 13.0000 both now and 4 weeks
#     before: momentum exactly 0 is not rising, fading.
#   chemicals: 90 four weeks ago, 110 then 100 since, so now 100 x 26 / 2,600 is exactly 1,
#     which is not above: starting, before 90 x 26 / 2,590 = 0.9035.
#   textiles: closes for 29 Fridays, 29 RS values. healthcare: 30, just enough.
#   oil_gas: no close on 26 Jun or 3 Jul, so its series stops at 10 Jul.
CLOSES: Mapping[str, Mapping[date, int]] = {
    "fmcg": weekly([]),
    "autos": weekly([95, 100, 100, 100, 80]),
    "capital_goods": weekly(list(range(108, 100, -1))),
    "power": weekly(list(range(109, 100, -1))),
    "it": weekly([110] * 4 + [120] * 3),
    "metals_mining": weekly([2 ** (29 - n) for n in range(30)], base=1),
    "chemicals": weekly([100, 110, 100, 100, 90]),
    "textiles": weekly([], weeks=29),
    "healthcare": weekly([], weeks=30),
    "oil_gas": {
        day: close for day, close in weekly([]).items() if day not in (friday(20), friday(21))
    },
}
BENCHMARK = weekly([], base=1000)


@dataclass(frozen=True)
class Expected:
    stage: SectorStage
    trend: str
    trend_before: str
    weeks_above: int


EXPECTED = {
    "fmcg": Expected(SectorStage.NOT_STARTED, "1.0000", "1.0000", 0),
    "autos": Expected(SectorStage.STARTING, "0.9592", "0.8062", 0),
    "capital_goods": Expected(SectorStage.JUST_STARTED, "1.0653", "1.0360", 8),
    "power": Expected(SectorStage.UNDERWAY, "1.0715", "1.0440", 9),
    "it": Expected(SectorStage.FADING, "1.0593", "1.1729", 7),
    "metals_mining": Expected(SectorStage.FADING, "13.0000", "13.0000", 29),
    "chemicals": Expected(SectorStage.STARTING, "1.0000", "0.9035", 0),
    "healthcare": Expected(SectorStage.NOT_STARTED, "1.0000", "1.0000", 0),
}


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def seed(
    session: Session,
    store: RawStore,
    closes: Mapping[str, Mapping[date, int]] = CLOSES,
    benchmark: Mapping[date, int] = BENCHMARK,
    *,
    listed: bool = True,
) -> None:
    codes = list(closes)
    rows = "".join(
        f"Company {n},{INDUSTRIES[code]},S{n},EQ,{isin(n)}\n"
        for n, code in enumerate(codes, start=1)
    )
    import_constituents(
        session,
        store,
        index_code=NIFTY_500,
        as_of=date(2026, 9, 30),
        file_name="ind_nifty500list.csv",
        content=f"Company Name,Industry,Symbol,Series,ISIN Code\n{rows}".encode(),
        now=NOW,
    )
    artifact = RawArtifact(
        source=Source.UPSTOX,
        name="bars",
        sha256="0" * 64,
        content_type="application/json",
        size_bytes=0,
    )
    session.add(artifact)
    session.flush()
    if listed:
        cap_list = CapList(sha256="1" * 64, period_end=date(2026, 6, 30), entries=len(codes))
        session.add(cap_list)
        session.flush()
        session.add_all(
            CapListEntry(
                list_id=cap_list.id,
                isin=isin(n),
                rank=n,
                company_name=f"Company {n}",
                category=CapCategory.LARGE,
                average_crore=Decimal(100),
            )
            for n in range(1, len(codes) + 1)
        )
        session.add(
            CapListCapture(
                list_id=cap_list.id,
                raw_artifact_id=artifact.id,
                captured_at=datetime(2026, 7, 15, tzinfo=UTC),
            )
        )
    ids = dict(session.execute(select(Instrument.isin, Instrument.id)).all())
    session.add_all(
        PriceBar(
            instrument_id=ids[isin(n)],
            timeframe=Timeframe.DAY,
            starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
            open=Decimal(close),
            high=Decimal(close),
            low=Decimal(close),
            close=Decimal(close),
            volume=1,
        )
        for n, code in enumerate(codes, start=1)
        for day, close in closes[code].items()
    )
    session.add_all(
        IndexBar(
            index_code=NIFTY_500,
            day=day,
            open=Decimal(close),
            high=Decimal(close),
            low=Decimal(close),
            close=Decimal(close),
            volume=0,
            raw_artifact_id=artifact.id,
        )
        for day, close in benchmark.items()
    )
    session.flush()


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def staged(expected: Expected) -> StageReading:
    return StageReading(
        WEEK,
        Rs(Decimal(expected.trend), Decimal(expected.trend_before), expected.weeks_above),
    )


def test_each_sector_takes_its_stage_from_rs_trend_momentum_and_weeks_above(
    session: Session, store: RawStore
) -> None:
    seed(session, store)

    found = stage.read(session, NOW)

    assert {code: found[code] for code in EXPECTED} == {
        code: staged(expected) for code, expected in EXPECTED.items()
    }
    assert {code: found[code].stage for code in EXPECTED} == {
        code: expected.stage for code, expected in EXPECTED.items()
    }
    autos = found["autos"].rs
    assert isinstance(autos, Rs)
    assert autos.momentum == Decimal("0.1530")


def test_more_than_8_weeks_above_is_underway() -> None:
    def rising(weeks_above: int) -> SectorStage:
        return stage.classify(Rs(Decimal("1.05"), Decimal("1.02"), weeks_above))

    assert [rising(weeks) for weeks in (0, 1, 8, 9, 52)] == [
        SectorStage.JUST_STARTED,
        SectorStage.JUST_STARTED,
        SectorStage.JUST_STARTED,
        SectorStage.UNDERWAY,
        SectorStage.UNDERWAY,
    ]


def test_a_trend_of_exactly_1_is_not_above_and_a_momentum_of_exactly_0_is_not_rising() -> None:
    def at(trend: str, before: str) -> SectorStage:
        return stage.classify(Rs(Decimal(trend), Decimal(before), 0))

    assert at("1.0000", "0.9000") == SectorStage.STARTING
    assert at("1.0000", "1.0000") == SectorStage.NOT_STARTED
    assert at("1.1000", "1.1000") == SectorStage.FADING
    assert at("0.9000", "0.9000") == SectorStage.NOT_STARTED


def test_too_few_weeks_give_no_stage_and_say_why(session: Session, store: RawStore) -> None:
    seed(session, store)

    found = stage.read(session, NOW)

    textiles = found["textiles"]
    assert (textiles.stage, textiles.week) == (None, WEEK)
    assert textiles.detail == (
        "Only 29 weekly RS values end on 20 Nov 2026, and a stage needs 30. No member had a "
        "weight and a close within 7 days up to both 01 May 2026 and 08 May 2026."
    )
    assert found["healthcare"].stage == SectorStage.NOT_STARTED
    assert found["banks"].detail == "No Nifty 500 member is in this sector."


def test_a_week_without_a_return_ends_the_series_and_older_weeks_are_not_used(
    session: Session, store: RawStore
) -> None:
    seed(session, store)

    oil_gas = stage.read(session, NOW)["oil_gas"]

    assert oil_gas.stage is None
    assert oil_gas.detail == (
        "Only 20 weekly RS values end on 20 Nov 2026, and a stage needs 30. No member had a "
        "weight and a close within 7 days up to both 03 Jul 2026 and 10 Jul 2026."
    )


def test_a_week_without_a_nifty_500_close_ends_every_series(
    session: Session, store: RawStore
) -> None:
    gap = {day: close for day, close in BENCHMARK.items() if day not in (friday(10), friday(11))}
    seed(session, store, benchmark=gap)

    found = stage.read(session, NOW)

    assert {found[code].detail for code in CLOSES} == {
        "Only 10 weekly RS values end on 20 Nov 2026, and a stage needs 30. The Nifty 500 has "
        "no close within 7 days up to 11 Sep 2026."
    }


def test_without_a_list_in_use_no_sector_has_a_stage(session: Session, store: RawStore) -> None:
    seed(session, store, listed=False)

    found = stage.read(session, NOW)

    assert {reading.detail for reading in found.values()} == {
        "No AMFI market-cap list was in use, so no member has a weight."
    }


def test_the_newest_week_is_the_latest_friday_on_or_before_the_run() -> None:
    sunday = datetime(2026, 11, 22, 9, 30, tzinfo=IST)
    thursday = datetime(2026, 11, 19, 23, 59, tzinfo=IST)

    assert stage.fridays(sunday)[:2] == [WEEK, date(2026, 11, 13)]
    assert stage.fridays(NOW)[0] == WEEK
    assert stage.fridays(thursday)[0] == date(2026, 11, 13)
    assert len(stage.fridays(NOW)) == WEEKS


def add_activity(session: Session) -> None:
    """Activity acceleration of 6, 3, 1.5, 0, -1.5 and -3 points: median 0.75, so capital
    goods, autos and FMCG have a Z above 0.
    """
    for code, growth in RECENT_GROWTH.items():
        add_activity_series(session, code, growth)


def test_a_run_stores_each_stage_and_flags_a_turning_sector_that_activity_backs_as_early(
    session: Session, store: RawStore
) -> None:
    seed(session, store)
    add_activity(session)

    view = run_view(session, take_run(session, now=NOW).run_id, against=None)

    by_code = {sector.sector_code: sector for sector in view.sectors}
    for code, expected in EXPECTED.items():
        found = by_code[code].stage
        assert (
            found.value,
            found.week,
            found.rs_trend,
            found.rs_trend_before,
            found.weeks_above,
        ) == (
            expected.stage,
            WEEK,
            Decimal(expected.trend),
            Decimal(expected.trend_before),
            expected.weeks_above,
        )
        assert found.rs_momentum == Decimal(expected.trend) - Decimal(expected.trend_before)
        assert found.detail is None
    assert by_code["textiles"].stage.value is None
    assert by_code["textiles"].stage.detail is not None
    # Turning with a Z above 0: capital goods and autos. FMCG has a Z above 0 but has not
    # started; chemicals is starting with a Z below 0.
    assert {code for code, sector in by_code.items() if sector.early} == {
        "capital_goods",
        "autos",
    }
    assert by_code["chemicals"].stage.value in STARTING_UP


def test_a_turning_sector_is_not_early_without_a_fundamental_z(
    session: Session, store: RawStore
) -> None:
    seed(session, store)

    view = run_view(session, take_run(session, now=NOW).run_id, against=None)

    assert not any(sector.early for sector in view.sectors)


def test_a_changed_stage_alone_is_a_new_run(session: Session, store: RawStore) -> None:
    seed(session, store)
    first = take_run(session, now=NOW)
    assert take_run(session, now=NOW).outcome == TakeOutcome.UNCHANGED
    fmcg = session.scalar(select(Instrument.id).where(Instrument.isin == isin(1)))
    session.execute(
        delete(PriceBar).where(
            PriceBar.instrument_id == fmcg,
            PriceBar.starts_at == datetime(2026, 11, 20, tzinfo=IST),
        )
    )
    session.add(
        PriceBar(
            instrument_id=fmcg,
            timeframe=Timeframe.DAY,
            starts_at=datetime(2026, 11, 20, tzinfo=IST),
            open=Decimal(90),
            high=Decimal(90),
            low=Decimal(90),
            close=Decimal(90),
            volume=1,
        )
    )
    session.flush()

    second = take_run(session, now=NOW)

    assert second.outcome == TakeOutcome.TAKEN
    before = {s.sector_code: s for s in run_view(session, first.run_id, against=None).sectors}
    after = {s.sector_code: s for s in run_view(session, second.run_id, against=None).sectors}
    assert before["fmcg"].stage.rs_trend == Decimal("1.0000")
    assert after["fmcg"].stage.rs_trend == Decimal("0.9035")


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"))
        add_activity(session)
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def test_a_run_sends_each_sectors_stage_and_early_flag(client: TestClient) -> None:
    taken = client.post("/api/sectors/runs")

    assert taken.status_code == 201
    stored = client.get(f"/api/sectors/runs/{taken.json()['result']['run']['id']}").json()
    by_code = {sector["sector_code"]: sector for sector in stored["sectors"]}
    assert by_code["capital_goods"]["stage"] == {
        "value": "just_started",
        "detail": None,
        "week": "2026-11-20",
        "rs_trend": "1.0653",
        "rs_trend_before": "1.0360",
        "rs_momentum": "0.0293",
        "weeks_above": 8,
    }
    assert by_code["capital_goods"]["early"] is True
    assert by_code["textiles"]["stage"] == {
        "value": None,
        "detail": "Only 29 weekly RS values end on 20 Nov 2026, and a stage needs 30. No member "
        "had a weight and a close within 7 days up to both 01 May 2026 and 08 May 2026.",
        "week": "2026-11-20",
        "rs_trend": None,
        "rs_trend_before": None,
        "rs_momentum": None,
        "weeks_above": None,
    }
    assert by_code["textiles"]["early"] is False
    assert taken.json()["result"]["sectors"] == stored["sectors"]
