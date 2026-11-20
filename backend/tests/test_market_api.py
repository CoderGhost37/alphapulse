"""The Market strip and the flows history over HTTP, on seeded bars and figures."""

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from api_client import api_client
from candle_fakes import weekdays
from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.models import IndexBar, MarketFlow, RawArtifact
from alphapulse.models.enums import FlowParticipant, Source
from alphapulse.settings import Settings
from alphapulse.upstox.market_indices import MARKET_INDICES

FRIDAY = date(2026, 11, 20)
SATURDAY_MORNING = datetime(2026, 11, 21, 9, 0, tzinfo=IST)
CASH = "NSE_EQ|CASH"
NIFTY_50 = {day: Decimal(15000) for day in weekdays(date(2025, 6, 2), FRIDAY)} | {
    date(2025, 11, 20): Decimal(10000),
    date(2026, 10, 20): Decimal(20000),
    date(2026, 11, 19): Decimal(22000),
    FRIDAY: Decimal(24200),
}
# The Sensex has no close on the day a year back, so its 1-year change reads the session
# before: Monday 17 Nov 2025.
SENSEX = {day: Decimal(80000) for day in weekdays(date(2025, 11, 17), FRIDAY)} | {
    date(2025, 11, 17): Decimal(40000),
    FRIDAY: Decimal(84000),
}
del SENSEX[date(2025, 11, 18)], SENSEX[date(2025, 11, 19)], SENSEX[date(2025, 11, 20)]
VIX = {day: Decimal(15) for day in weekdays(date(2025, 6, 2), FRIDAY)} | {
    date(2025, 6, 2): Decimal(79),
    date(2026, 3, 2): Decimal(30),
    date(2026, 6, 1): Decimal(10),
    FRIDAY: Decimal(20),
}
FII_DAYS = weekdays(date(2026, 10, 19), FRIDAY)
EARLY, LATE = datetime(2026, 11, 20, 19, 0, tzinfo=IST), datetime(2026, 11, 21, 8, 0, tzinfo=IST)


def bars(code: str, closes: dict[date, Decimal], artifact_id: int) -> list[dict[str, object]]:
    return [
        {
            "index_code": code,
            "day": day,
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "volume": 0,
            "raw_artifact_id": artifact_id,
        }
        for day, close in closes.items()
    ]


def flow(
    day: date, participant: FlowParticipant, buy: int, sell: int, known_from: datetime, art: int
) -> dict[str, object]:
    return {
        "day": day,
        "participant": participant,
        "segment": CASH,
        "known_from": known_from,
        "buy": Decimal(buy),
        "sell": Decimal(sell),
        "net": Decimal(buy - sell),
        "raw_artifact_id": art,
    }


@pytest.fixture
def seeded(clean_ops: Engine) -> int:
    with Session(clean_ops) as session, session.begin():
        artifact = RawArtifact(
            source=Source.UPSTOX,
            name="GET seeded",
            sha256="a" * 64,
            content_type="application/json",
            size_bytes=0,
        )
        session.add(artifact)
        session.flush()
        art = artifact.id
        session.execute(
            insert(IndexBar),
            bars("NIFTY 50", NIFTY_50, art)
            + bars("SENSEX", SENSEX, art)
            + bars("INDIA VIX", VIX, art),
        )
        rows = [
            flow(day, FlowParticipant.FII, 1000 + n, 1000, EARLY, art)
            for n, day in enumerate(FII_DAYS, start=1)
        ]
        # A revision: Friday's FII figure as first stored, then as revised the next morning.
        rows.append(flow(FRIDAY, FlowParticipant.FII, 5000, 1000, LATE, art))
        rows += [
            flow(day, FlowParticipant.DII, 2000, 2000 + n, EARLY, art)
            for n, day in enumerate(FII_DAYS[-5:], start=1)
        ]
        session.execute(insert(MarketFlow), rows)
    return art


@pytest.fixture
def client(seeded: int, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: SATURDAY_MORNING)
    with api_client(app) as client:
        yield client


def percent(text: str | None) -> Decimal:
    assert text is not None
    return Decimal(text).quantize(Decimal("0.0001"))


def test_each_index_has_its_latest_close_and_changes_over_a_day_a_month_and_a_year(
    client: TestClient, seeded: int
) -> None:
    strip = client.get("/api/market/strip").json()
    indices = {item["code"]: item for item in strip["indices"]}
    assert list(indices) == [index.code for index in MARKET_INDICES if index.code != "INDIA VIX"]
    nifty = indices["NIFTY 50"]
    assert (nifty["source"], nifty["instrument_key"], nifty["day"], nifty["close"]) == (
        "upstox",
        "NSE_INDEX|Nifty 50",
        "2026-11-20",
        "24200.00000000",
    )
    assert nifty["artifact_id"] == seeded
    assert (nifty["change_1d"]["base_day"], percent(nifty["change_1d"]["percent"])) == (
        "2026-11-19",
        Decimal(10),
    )
    assert (nifty["change_1m"]["base_day"], percent(nifty["change_1m"]["percent"])) == (
        "2026-10-20",
        Decimal(21),
    )
    assert (nifty["change_1y"]["base_day"], percent(nifty["change_1y"]["percent"])) == (
        "2025-11-20",
        Decimal(142),
    )
    assert nifty["range_1y"] is None and nifty["stale"] is None and nifty["missing"] is None

    sensex = indices["SENSEX"]
    assert sensex["instrument_key"] == "BSE_INDEX|SENSEX"
    assert (sensex["change_1y"]["base_day"], percent(sensex["change_1y"]["percent"])) == (
        "2025-11-17",
        Decimal(110),
    )


def test_an_index_without_bars_says_so(client: TestClient) -> None:
    bank = next(
        i for i in client.get("/api/market/strip").json()["indices"] if i["code"] == "NIFTY BANK"
    )
    assert (bank["day"], bank["close"], bank["change_1d"], bank["sessions"]) == (
        None,
        None,
        None,
        0,
    )
    assert "daily_bars" in bank["missing"]


def test_vix_sits_in_its_own_one_year_range(client: TestClient) -> None:
    vix = client.get("/api/market/strip").json()["vix"]
    assert (vix["code"], vix["close"], vix["day"]) == ("INDIA VIX", "20.00000000", "2026-11-20")
    found = vix["range_1y"]
    # The 79 of June 2025 is more than a year back, so it is out of the range.
    assert (found["high_day"], Decimal(found["high"])) == ("2026-03-02", Decimal(31))
    assert (found["low_day"], Decimal(found["low"])) == ("2026-06-01", Decimal(9))
    assert found["since"] == "2025-11-20" and not found["partial"]
    assert percent(vix["range_position"]) == Decimal(50)


def test_the_latest_fii_and_dii_nets_come_with_their_day_and_20_session_sums(
    client: TestClient,
) -> None:
    strip = client.get("/api/market/strip").json()
    fii, dii = strip["flows"]
    assert (fii["participant"], fii["segment"], fii["unit"], fii["source"]) == (
        "fii",
        CASH,
        "INR crore",
        "upstox",
    )
    # Friday's revised figure, not the first one.
    assert (fii["day"], fii["latest"]["net"], fii["latest"]["buy"]) == (
        "2026-11-20",
        "4000",
        "5000",
    )
    assert fii["latest"]["known_from"] == "2026-11-21T08:00:00+05:30"
    sessions = len(FII_DAYS)
    nets = {n: n for n in range(1, sessions + 1)} | {sessions: 4000}
    assert Decimal(fii["sum_20"]) == sum(nets[n] for n in range(sessions - 19, sessions + 1))
    assert fii["sum_from"] == FII_DAYS[-20].isoformat()

    assert (dii["day"], dii["latest"]["net"], dii["sum_20"]) == ("2026-11-20", "-5", None)
    assert dii["missing"] == "Only 5 sessions are stored, so no 20-session sum."


def test_the_strip_names_what_is_not_built_and_why(client: TestClient) -> None:
    not_built = {
        item["name"]: item["reason"] for item in client.get("/api/market/strip").json()["not_built"]
    }
    assert set(not_built) == {"Nifty P/E", "Next RBI policy date"}
    assert "niftyindices.com" in not_built["Nifty P/E"]
    assert "RBI decision" in not_built["Next RBI policy date"]


def test_the_flows_history_has_each_day_with_its_rolling_20_session_sums(
    client: TestClient,
) -> None:
    found = client.get("/api/market/flows", params={"days": 3}).json()
    assert (found["segment"], found["unit"], found["sessions"]) == (CASH, "INR crore", 3)
    days = found["days"]
    assert [day["day"] for day in days] == [d.isoformat() for d in FII_DAYS[-3:]]
    sessions = len(FII_DAYS)
    nets = {n: Decimal(n) for n in range(1, sessions)} | {sessions: Decimal(4000)}
    for offset, day in zip((2, 1, 0), days, strict=True):
        last = sessions - offset
        assert Decimal(day["fii_sum_20"]) == sum(nets[n] for n in range(last - 19, last + 1))
        assert day["dii_sum_20"] is None
    assert days[-1]["fii"]["net"] == "4000"
    assert [day["dii"]["net"] for day in days] == ["-3", "-4", "-5"]


def test_an_empty_store_shows_every_item_as_missing(clean_ops: Engine, tmp_path: Path) -> None:
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: SATURDAY_MORNING)
    with api_client(app) as client:
        strip = client.get("/api/market/strip").json()
        flows = client.get("/api/market/flows").json()
    assert all(item["missing"] for item in [*strip["indices"], strip["vix"], *strip["flows"]])
    assert flows["days"] == []


@pytest.mark.parametrize("days", [0, 1001])
def test_the_flows_history_refuses_a_window_out_of_range(client: TestClient, days: int) -> None:
    assert client.get("/api/market/flows", params={"days": days}).status_code == 422


def test_a_close_over_a_week_old_is_marked_stale(seeded: int, tmp_path: Path) -> None:
    later = SATURDAY_MORNING + timedelta(days=9)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: later)
    with api_client(app) as client:
        nifty = client.get("/api/market/strip").json()["indices"][0]
    assert nifty["stale"] == "The latest close is 10 days old."
