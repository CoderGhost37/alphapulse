from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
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
from alphapulse.models.enums import (
    CapCategory,
    Factor,
    FactorRunStatus,
    Source,
    Timeframe,
    ValueStatus,
)
from alphapulse.raw_store import RawStore
from alphapulse.scoring.factors import (
    BY_FACTOR,
    Reading,
    RelativeStrengthInputs,
    RelativeWindow,
)
from alphapulse.scoring.runs import TakeOutcome, run_view, take_run
from alphapulse.scoring.sector_index import Moment, months_before
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents

RS = Factor.RELATIVE_STRENGTH
# 10:00 IST on 19 Nov 2026, so the windows end on 19 Oct 2026, a month back, and start on
# 19 May 2026 and 19 Nov 2025.
NOW = datetime(2026, 11, 19, 4, 30, tzinfo=UTC)
END = date(2026, 10, 19)
START_6 = date(2026, 5, 19)
START_12 = date(2025, 11, 19)
# The list's averages cover 1 Jan to 30 Jun 2026.
PERIOD_END = date(2026, 6, 30)
IN_PERIOD = date(2026, 3, 2)

INDUSTRIES = {
    "capital_goods": "Capital Goods",
    "power": "Power",
    "autos": "Automobile and Auto Components",
    "fmcg": "Fast Moving Consumer Goods",
    "it": "Information Technology",
}


@dataclass(frozen=True)
class Stock:
    isin: str
    sector: str
    # Column J of the list in use, in crore. None: not on the list.
    average_crore: int | None
    closes: Mapping[date, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Market:
    stocks: tuple[Stock, ...]
    benchmark: Mapping[date, str]
    listed: bool = True


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def flat(price: str, *days: date) -> dict[date, str]:
    return dict.fromkeys(days, price)


# Capital goods. A's units are 100 / 10 = 10 and B's are 100 / 50 = 2. C's close for 19 Oct is
# from 11 Oct, 8 days back, so C counts in neither window; B's from 12 Oct, 7 days back,
# counts. D is not on the list and E has no bar in the list's six months, so neither has
# units. A's closes of 31 Dec and 1 Jul are outside the list's six months, and its close of
# 18 Nov is inside the skipped month.
#   6 months: (10 x 20 + 2 x 50) / (10 x 10 + 2 x 50) - 1 = 300 / 200 - 1 = 50%
#   12 months: 300 / (10 x 8 + 2 x 50) - 1 = 300 / 180 - 1 = 66.6667%
# Power. P's units are 50 / 25 = 2: 6 months 0%, 12 months 25%.
# The Nifty 500 closes at 1000, 1100 and, on Friday 16 Oct, 1210: 6 months 10%, 12 months 21%.
#   Capital goods: (50 - 10 + 66.6667 - 21) / 2 = 42.8333 percentage points
#   Power: (0 - 10 + 25 - 21) / 2 = -3 percentage points
BASE = Market(
    stocks=(
        Stock(
            isin(1),
            "capital_goods",
            100,
            flat("10", IN_PERIOD, START_6)
            | flat("1000", date(2025, 12, 31), date(2026, 7, 1), date(2026, 11, 18))
            | {START_12: "8", END: "20"},
        ),
        Stock(
            isin(2),
            "capital_goods",
            100,
            flat("50", IN_PERIOD, START_6, START_12, date(2026, 10, 12)),
        ),
        Stock(
            isin(3),
            "capital_goods",
            100,
            flat("100", IN_PERIOD, START_6, START_12) | {date(2026, 10, 11): "500"},
        ),
        Stock(isin(4), "capital_goods", None, flat("70", IN_PERIOD, START_6, START_12, END)),
        Stock(isin(5), "capital_goods", 100, flat("70", date(2026, 8, 3), END)),
        Stock(isin(6), "power", 50, flat("25", IN_PERIOD, START_6, END) | {START_12: "20"}),
    ),
    benchmark={START_12: "1000", START_6: "1100", date(2026, 10, 16): "1210"},
)


def seed(session: Session, store: RawStore, market: Market) -> None:
    rows = "".join(
        f"Company {stock.isin},{INDUSTRIES[stock.sector]},S{stock.isin[-5:]},EQ,{stock.isin}\n"
        for stock in market.stocks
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
    if market.listed:
        listed = [stock for stock in market.stocks if stock.average_crore is not None]
        cap_list = CapList(sha256="1" * 64, period_end=PERIOD_END, entries=len(listed))
        session.add(cap_list)
        session.flush()
        session.add_all(
            CapListEntry(
                list_id=cap_list.id,
                isin=stock.isin,
                rank=rank,
                company_name=f"Company {stock.isin}",
                category=CapCategory.LARGE,
                average_crore=Decimal(stock.average_crore or 0),
            )
            for rank, stock in enumerate(listed, start=1)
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
            instrument_id=ids[stock.isin],
            timeframe=Timeframe.DAY,
            starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
            open=Decimal(close),
            high=Decimal(close),
            low=Decimal(close),
            close=Decimal(close),
            volume=1,
        )
        for stock in market.stocks
        for day, close in stock.closes.items()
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
        for day, close in market.benchmark.items()
    )
    session.flush()


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def read(session: Session, at: datetime = NOW) -> Mapping[str, Reading]:
    reader = BY_FACTOR[RS].read
    assert reader is not None
    return reader(session, Moment.at(at))


def windows(reading: Reading) -> tuple[RelativeWindow, ...]:
    assert isinstance(reading.inputs, RelativeStrengthInputs)
    return reading.inputs.windows


def test_a_sector_is_weighted_by_implied_units_and_skips_the_latest_month(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)

    capital_goods = found["capital_goods"]
    assert (capital_goods.raw, capital_goods.scorable, capital_goods.detail) == (
        Decimal("42.8333"),
        True,
        None,
    )
    assert capital_goods.inputs == RelativeStrengthInputs(
        cap_list_period_end=PERIOD_END,
        windows=(
            RelativeWindow(
                months=6,
                start=START_6,
                end=END,
                benchmark_start=START_6,
                benchmark_end=date(2026, 10, 16),
                sector_return=Decimal("50.0000"),
                benchmark_return=Decimal("10.0000"),
                excess=Decimal("40.0000"),
                members_used=2,
            ),
            RelativeWindow(
                months=12,
                start=START_12,
                end=END,
                benchmark_start=START_12,
                benchmark_end=date(2026, 10, 16),
                sector_return=Decimal("66.6667"),
                benchmark_return=Decimal("21.0000"),
                excess=Decimal("45.6667"),
                members_used=2,
            ),
        ),
        members=5,
        members_without_units=2,
        members_without_closes=1,
    )
    assert found["power"].raw == Decimal("-3.0000")
    assert [window.excess for window in windows(found["power"])] == [
        Decimal("-10.0000"),
        Decimal("4.0000"),
    ]


def test_a_stock_that_doubled_after_the_list_period_weighs_twice_its_share_of_the_caps(
    session: Session, store: RawStore
) -> None:
    # In July 2027 the windows start on 19 Jul 2026 and 19 Jan 2027, both after the list's six
    # months, and end on 19 Jun 2027. A and B had the same average cap, but A has doubled since,
    # so A is two thirds of the sector at both starts. A then gains 50% and B nothing:
    # (10 x 30 + 2 x 50) / (10 x 20 + 2 x 50) - 1 = 33.3333%, where equal weights give 25%.
    later = datetime(2027, 7, 19, 4, 30, tzinfo=UTC)
    starts = (date(2026, 7, 19), date(2027, 1, 19))
    end = date(2027, 6, 19)
    seed(
        session,
        store,
        Market(
            stocks=(
                Stock(
                    isin(1),
                    "capital_goods",
                    100,
                    {IN_PERIOD: "10", end: "30"} | flat("20", *starts),
                ),
                Stock(isin(2), "capital_goods", 100, flat("50", IN_PERIOD, end, *starts)),
            ),
            benchmark=flat("1000", end, *starts),
        ),
    )

    found = read(session, later)["capital_goods"]

    assert found.raw == Decimal("33.3333")
    assert [window.sector_return for window in windows(found)] == [Decimal("33.3333")] * 2


def test_without_a_list_in_use_every_sector_is_missing(session: Session, store: RawStore) -> None:
    seed(session, store, Market(BASE.stocks, BASE.benchmark, listed=False))

    found = read(session)

    for reading in found.values():
        assert (reading.raw, reading.scorable) == (None, False)
        assert reading.detail == "No AMFI market-cap list was in use, so no member has a weight."
    capital_goods = found["capital_goods"].inputs
    assert isinstance(capital_goods, RelativeStrengthInputs)
    assert capital_goods.cap_list_period_end is None
    assert (capital_goods.members, capital_goods.members_without_units) == (5, 5)


def test_without_a_benchmark_close_within_7_days_every_sector_is_missing(
    session: Session, store: RawStore
) -> None:
    benchmark = {date(2025, 11, 11): "1000"} | {
        day: close for day, close in BASE.benchmark.items() if day != START_12
    }
    seed(session, store, Market(BASE.stocks, benchmark))

    found = read(session)

    assert {reading.raw for reading in found.values()} == {None}
    assert found["power"].detail == "The Nifty 500 has no close in the 7 days up to 19 Nov 2025."
    six, twelve = windows(found["power"])
    assert (six.excess, six.members_used) == (Decimal("-10.0000"), 1)
    assert (twelve.benchmark_start, twelve.benchmark_return, twelve.excess) == (None, None, None)


def test_a_sector_with_no_usable_member_in_a_window_is_missing(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)

    assert found["it"].raw is None
    assert found["it"].detail == "No Nifty 500 member is in this sector."
    # Shift power's only close for 19 Nov 2025 out of reach: the 12-month window has no member.
    session.execute(
        update(PriceBar)
        .where(PriceBar.starts_at == datetime(2025, 11, 19, tzinfo=IST))
        .values(starts_at=datetime(2025, 11, 1, tzinfo=IST))
    )
    power = read(session)["power"]
    assert power.raw is None
    assert power.detail == (
        "No member had a weight and a close at both ends of the 12-month window."
    )
    assert [window.members_used for window in windows(power)] == [1, 0]


def five_sectors() -> Market:
    """One stock a sector, each with units 1 (J 100, closes 100 in the list's six months), at
    100 at both starts and these closes at the end, against a flat Nifty 500.
    """
    ends = {"capital_goods": "130", "power": "120", "autos": "110", "fmcg": "100", "it": "90"}
    return Market(
        stocks=tuple(
            Stock(isin(n), code, 100, flat("100", IN_PERIOD, START_6, START_12) | {END: close})
            for n, (code, close) in enumerate(ends.items(), start=1)
        ),
        benchmark=flat("1000", START_6, START_12, END),
    )


def test_a_run_scores_relative_strength_across_five_sectors_and_keeps_its_inputs(
    session: Session, store: RawStore
) -> None:
    seed(session, store, five_sectors())
    readings = read(session)

    taken = take_run(session, now=NOW)

    assert taken.outcome == TakeOutcome.TAKEN
    view = run_view(session, taken.run_id, against=None)
    factor = next(item for item in view.factors if item.factor == RS)
    assert (factor.status, factor.values_count) == (FactorRunStatus.SCORED, 5)
    by_sector = {
        item.sector_code: next(value for value in item.values if value.factor == RS)
        for item in view.sectors
    }
    # Raw values 30, 20, 10, 0 and -10: median 10, MAD 10, scale 14.826.
    capital_goods = by_sector["capital_goods"]
    assert (capital_goods.status, capital_goods.raw, capital_goods.center) == (
        ValueStatus.SCORED,
        Decimal(30),
        Decimal(10),
    )
    assert (capital_goods.scale, capital_goods.z) == (Decimal("14.826"), Decimal("1.3490"))
    assert by_sector["banks"].status == ValueStatus.MISSING
    for code, value in by_sector.items():
        assert value.inputs == readings[code].inputs


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"), BASE)
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def test_a_run_sends_each_window_of_relative_strength(client: TestClient) -> None:
    taken = client.post("/api/sectors/runs")

    assert taken.status_code == 201
    stored = client.get(f"/api/sectors/runs/{taken.json()['result']['run']['id']}").json()
    (capital_goods,) = [s for s in stored["sectors"] if s["sector_code"] == "capital_goods"]
    (value,) = [v for v in capital_goods["values"] if v["factor"] == "relative_strength"]
    # Two sectors have a value, too few for a Z.
    assert (value["status"], value["raw"]) == ("unscored", "42.833300000000")
    inputs = value["inputs"]
    assert inputs["kind"] == "relative_strength"
    assert inputs["cap_list_period_end"] == "2026-06-30"
    assert inputs["windows"][1] == {
        "months": 12,
        "start": "2025-11-19",
        "end": "2026-10-19",
        "benchmark_start": "2025-11-19",
        "benchmark_end": "2026-10-16",
        "sector_return": "66.6667",
        "benchmark_return": "21.0000",
        "excess": "45.6667",
        "members_used": 2,
    }
    assert (
        inputs["members"],
        inputs["members_without_units"],
        inputs["members_without_closes"],
    ) == (5, 2, 1)


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        (date(2026, 11, 19), 12, date(2025, 11, 19)),
        (date(2026, 1, 15), 1, date(2025, 12, 15)),
        (date(2026, 3, 31), 1, date(2026, 2, 28)),
        (date(2024, 8, 31), 6, date(2024, 2, 29)),
    ],
)
def test_a_window_day_is_clamped_to_the_end_of_a_shorter_month(
    day: date, months: int, expected: date
) -> None:
    assert months_before(day, months) == expected
