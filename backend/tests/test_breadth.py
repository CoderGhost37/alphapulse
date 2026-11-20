from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.models import Instrument, PriceBar
from alphapulse.models.enums import Factor, FactorRunStatus, Timeframe, ValueStatus
from alphapulse.raw_store import RawStore
from alphapulse.scoring.factors import BY_FACTOR, BreadthInputs, Reading
from alphapulse.scoring.runs import TakeOutcome, run_view, take_run
from alphapulse.scoring.sector_index import Moment
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents

BREADTH = Factor.BREADTH
# 10:00 IST on Friday 20 Nov 2026, so the days asked are 20 Nov and 20 Oct 2026.
NOW = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)
DAY = date(2026, 11, 20)
PRIOR = date(2026, 10, 20)
LONG = DAY - timedelta(days=299)

INDUSTRIES = {
    "capital_goods": "Capital Goods",
    "power": "Power",
    "autos": "Automobile and Auto Components",
    "fmcg": "Fast Moving Consumer Goods",
    "it": "Information Technology",
}

# One sector and its daily closes per stock.
Stock = tuple[str, Mapping[date, str]]


def history(first: date, last: date, price: str = "100") -> dict[date, str]:
    """A close on every calendar day from `first` to `last`."""
    return {first + timedelta(days=n): price for n in range((last - first).days + 1)}


# Capital goods, every window of 200 closes otherwise at 100.
#   A: 110 on 20 Nov is above; 100 on 20 Oct is exactly its mean, so not above.
#   B: last close 13 Nov, 7 days back, still counts: 90 is below; 100 on 20 Oct is at its mean.
#   J: 105 on 20 Nov is above; 99 on 20 Oct is below.
#   K: 101 on both days is above on both.
#   C: 120 on 20 Nov is above, but only 180 closes up to 20 Oct, so not counted.
#   E: last close 12 Nov, 8 days back, so no close for 20 Nov and not counted.
#   Counted A, B, J and K: above now A, J and K, 75%; above then K, 25%; change 50 pp;
#   raw (75 + 50) / 2 = 62.5 pp.
# Autos: H has exactly 200 closes up to 20 Oct and counts; G has 199 and does not.
# Power: D has 199 closes up to 20 Nov, so no member counts.
BASE: tuple[Stock, ...] = (
    ("capital_goods", history(LONG, DAY) | {DAY: "110"}),
    ("capital_goods", history(LONG, date(2026, 11, 13)) | {date(2026, 11, 13): "90"}),
    ("capital_goods", history(LONG, DAY) | {PRIOR: "99", DAY: "105"}),
    ("capital_goods", history(LONG, DAY) | {PRIOR: "101", DAY: "101"}),
    ("capital_goods", history(PRIOR - timedelta(days=179), DAY) | {DAY: "120"}),
    ("capital_goods", history(LONG, date(2026, 11, 12))),
    ("autos", history(PRIOR - timedelta(days=199), DAY) | {PRIOR: "101", DAY: "101"}),
    ("autos", history(PRIOR - timedelta(days=198), DAY) | {DAY: "120"}),
    ("power", history(DAY - timedelta(days=198), DAY) | {DAY: "120"}),
)


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def seed(session: Session, store: RawStore, stocks: tuple[Stock, ...]) -> None:
    rows = "".join(
        f"Company {n},{INDUSTRIES[sector]},S{n},EQ,{isin(n)}\n"
        for n, (sector, _) in enumerate(stocks, start=1)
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
        for n, (_, closes) in enumerate(stocks, start=1)
        for day, close in closes.items()
    )
    session.flush()


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def read(session: Session) -> Mapping[str, Reading]:
    reader = BY_FACTOR[BREADTH].read
    assert reader is not None
    return reader(session, Moment.at(NOW))


def breadth(
    members: int, counted: int, above_now: int, above_then: int, *percents: str
) -> BreadthInputs:
    level, prior, change = (Decimal(text) for text in percents) if percents else (None,) * 3
    return BreadthInputs(
        day=DAY,
        prior_day=PRIOR,
        members=members,
        members_counted=counted,
        members_without_history=members - counted,
        above_now=above_now,
        above_then=above_then,
        level=level,
        prior=prior,
        change=change,
    )


def test_breadth_counts_the_same_members_above_their_200_day_average_on_both_days(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)

    capital_goods = found["capital_goods"]
    assert (capital_goods.raw, capital_goods.scorable, capital_goods.detail) == (
        Decimal("62.5000"),
        True,
        None,
    )
    assert capital_goods.inputs == breadth(6, 4, 3, 1, "75.0000", "25.0000", "50.0000")
    autos = found["autos"]
    assert autos.raw == Decimal("50.0000")
    assert autos.inputs == breadth(2, 1, 1, 1, "100.0000", "100.0000", "0.0000")


def test_a_sector_without_a_counted_member_is_missing(session: Session, store: RawStore) -> None:
    seed(session, store, BASE)

    found = read(session)

    power = found["power"]
    assert (power.raw, power.scorable) == (None, False)
    assert power.detail == (
        "No member had a close within 7 days up to both 20 Nov 2026 and 20 Oct 2026 with 200 "
        "daily closes up to it."
    )
    assert power.inputs == breadth(1, 0, 0, 0)
    assert found["it"].raw is None
    assert found["it"].detail == "No Nifty 500 member is in this sector."


def five_sectors() -> tuple[Stock, ...]:
    """Raw values 100 (above now only), 50 (above on both days), 25 (one of two above on both
    days), 0 (at its mean on both days) and -50 (above a month ago only).
    """
    return (
        ("capital_goods", history(LONG, DAY) | {DAY: "110"}),
        ("power", history(LONG, DAY) | {PRIOR: "101", DAY: "101"}),
        ("autos", history(LONG, DAY) | {PRIOR: "101", DAY: "101"}),
        ("autos", history(LONG, DAY)),
        ("fmcg", history(LONG, DAY)),
        ("it", history(LONG, DAY) | {PRIOR: "110", DAY: "90"}),
    )


def test_a_run_scores_breadth_across_five_sectors_and_keeps_its_inputs(
    session: Session, store: RawStore
) -> None:
    seed(session, store, five_sectors())
    readings = read(session)

    taken = take_run(session, now=NOW)

    assert taken.outcome == TakeOutcome.TAKEN
    view = run_view(session, taken.run_id, against=None)
    factor = next(item for item in view.factors if item.factor == BREADTH)
    assert (factor.status, factor.values_count) == (FactorRunStatus.SCORED, 5)
    by_sector = {
        item.sector_code: next(value for value in item.values if value.factor == BREADTH)
        for item in view.sectors
    }
    assert [by_sector[code].raw for code in INDUSTRIES] == [
        Decimal(100),
        Decimal(50),
        Decimal(25),
        Decimal(0),
        Decimal(-50),
    ]
    # Median 25, MAD 25, scale 37.065: (100 - 25) / 37.065 = 2.0235.
    capital_goods = by_sector["capital_goods"]
    assert (capital_goods.status, capital_goods.center, capital_goods.scale) == (
        ValueStatus.SCORED,
        Decimal(25),
        Decimal("37.065"),
    )
    assert capital_goods.z == Decimal("2.0235")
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


def test_a_run_sends_the_breadth_behind_each_value(client: TestClient) -> None:
    taken = client.post("/api/sectors/runs")

    assert taken.status_code == 201
    stored = client.get(f"/api/sectors/runs/{taken.json()['result']['run']['id']}").json()
    breadth_factor = next(f for f in stored["factors"] if f["factor"] == "breadth")
    assert (breadth_factor["built"], breadth_factor["raw_unit"]) == (True, "percentage_points")
    (capital_goods,) = [s for s in stored["sectors"] if s["sector_code"] == "capital_goods"]
    (value,) = [v for v in capital_goods["values"] if v["factor"] == "breadth"]
    # Two sectors have a value, too few for a Z.
    assert (value["status"], value["raw"]) == ("unscored", "62.500000000000")
    assert value["inputs"] == {
        "kind": "breadth",
        "day": "2026-11-20",
        "prior_day": "2026-10-20",
        "members": 6,
        "members_counted": 4,
        "members_without_history": 2,
        "above_now": 3,
        "above_then": 1,
        "level": "75.0000",
        "prior": "25.0000",
        "change": "50.0000",
    }
