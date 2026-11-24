from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session
from upstox_listing import GOLDBEES, NIFTYBEES, SILVERBEES, list_on_upstox

from alphapulse import commands
from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.models import AuditLog, Instrument, PriceBar, UpstoxInstrument
from alphapulse.models.enums import AssetClass, Timeframe
from alphapulse.processes import main
from alphapulse.settings import Settings

NOW = datetime(2026, 11, 21, 9, 0, tzinfo=UTC)
RELIANCE = ("INE002A01018", "RELIANCE", "RELIANCE INDUSTRIES LTD")
DELISTED = ("INF000000017", "OLDGOLD", "OLD GOLD ETF")


@pytest.fixture
def listed(clean_ops: Engine) -> Engine:
    with Session(clean_ops) as session:
        for isin, symbol, name in (GOLDBEES, SILVERBEES, NIFTYBEES, RELIANCE):
            list_on_upstox(session, isin, symbol, name)
        list_on_upstox(session, *DELISTED, removed_on=date(2026, 11, 20))
        session.commit()
    return clean_ops


@pytest.fixture
def client(listed: Engine, tmp_path: Path) -> Iterator[TestClient]:
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def trail(engine: Engine) -> list[tuple[str, str | None, Any, Any]]:
    with Session(engine) as session:
        return [
            (row.action, row.entity_id, row.before, row.after)
            for row in session.scalars(
                select(AuditLog).where(AuditLog.entity_type == "instrument").order_by(AuditLog.id)
            )
        ]


def etfs(client: TestClient) -> dict[str, dict[str, Any]]:
    return {row["symbol"]: row for row in client.get("/api/instruments/etfs").json()}


def test_every_listed_fund_unit_is_offered_and_none_has_a_class_until_tracked(
    client: TestClient,
) -> None:
    found = etfs(client)

    assert list(found) == ["GOLDBEES", "NIFTYBEES", "SILVERBEES"]
    assert found["GOLDBEES"] == {
        "isin": GOLDBEES[0],
        "symbol": "GOLDBEES",
        "name": "NIP IND ETF GOLD BEES",
        "listed": True,
        "asset_class": None,
        "tracked_at": None,
        "bars": None,
    }


def test_tracking_and_untracking_an_etf_are_audited_and_untracking_keeps_its_bars(
    client: TestClient, listed: Engine
) -> None:
    isin = GOLDBEES[0]
    tracked = client.put(f"/api/instruments/{isin}/tracking", json={"asset_class": "gold"})
    again = client.put(f"/api/instruments/{isin}/tracking", json={"asset_class": "gold"})
    assert tracked.status_code == again.status_code == 200
    assert tracked.json()["asset_class"] == "gold"
    assert tracked.json()["tracked_at"] == "2026-11-21T14:30:00+05:30"
    with Session(listed) as session:
        made = session.scalars(select(Instrument).where(Instrument.isin == isin)).one()
        assert (made.symbol, made.name, made.asset_class) == (
            "GOLDBEES",
            "NIP IND ETF GOLD BEES",
            AssetClass.GOLD,
        )
        session.add(
            PriceBar(
                instrument_id=made.id,
                timeframe=Timeframe.DAY,
                starts_at=datetime(2026, 11, 20, tzinfo=IST),
                open=100,
                high=101,
                low=99,
                close=100,
                volume=5,
            )
        )
        session.commit()

    untracked = client.delete(f"/api/instruments/{isin}/tracking")
    not_tracked = client.delete(f"/api/instruments/{isin}/tracking")

    assert untracked.status_code == 200
    assert (untracked.json()["tracked_at"], untracked.json()["asset_class"]) == (None, "gold")
    assert untracked.json()["bars"] == {
        "sessions": 1,
        "first_day": "2026-11-20",
        "last_day": "2026-11-20",
    }
    assert (not_tracked.status_code, not_tracked.json()["detail"]) == (
        404,
        f"{isin} is not a tracked ETF.",
    )
    assert trail(listed) == [
        ("instrument_track", isin, None, {"tracked": True, "asset_class": "gold"}),
        (
            "instrument_untrack",
            isin,
            {"tracked": True, "asset_class": "gold"},
            {"tracked": False, "asset_class": "gold"},
        ),
    ]


def test_a_changed_class_is_audited_and_keeps_when_tracking_began(
    client: TestClient, listed: Engine
) -> None:
    isin = SILVERBEES[0]
    client.put(f"/api/instruments/{isin}/tracking", json={"asset_class": "gold"})
    changed = client.put(f"/api/instruments/{isin}/tracking", json={"asset_class": "silver"})

    assert (changed.json()["asset_class"], changed.json()["tracked_at"]) == (
        "silver",
        "2026-11-21T14:30:00+05:30",
    )
    assert trail(listed)[-1] == (
        "instrument_track",
        isin,
        {"tracked": True, "asset_class": "gold"},
        {"tracked": True, "asset_class": "silver"},
    )


def test_the_asset_class_is_required_and_only_gold_or_silver(
    client: TestClient, listed: Engine
) -> None:
    isin = GOLDBEES[0]
    missing = client.put(f"/api/instruments/{isin}/tracking", json={})
    equity = client.put(f"/api/instruments/{isin}/tracking", json={"asset_class": "equity"})

    assert missing.status_code == equity.status_code == 422
    assert trail(listed) == []
    assert etfs(client)["GOLDBEES"]["asset_class"] is None


def test_only_a_fund_unit_upstox_lists_now_can_be_tracked(
    client: TestClient, listed: Engine
) -> None:
    share = client.put(f"/api/instruments/{RELIANCE[0]}/tracking", json={"asset_class": "gold"})
    gone = client.put(f"/api/instruments/{DELISTED[0]}/tracking", json={"asset_class": "gold"})
    unknown = client.put("/api/instruments/INF999999999/tracking", json={"asset_class": "gold"})

    assert (share.status_code, share.json()["detail"]) == (
        422,
        "RELIANCE is not a fund unit: its ISIN does not start with INF, so it is not an ETF.",
    )
    assert (gone.status_code, gone.json()["detail"]) == (
        404,
        f"{DELISTED[0]} is not in Upstox's latest instruments file, so its bars cannot be fetched.",
    )
    assert unknown.status_code == 404
    assert trail(listed) == []


def test_a_tracked_etf_upstox_stops_listing_is_still_shown(
    client: TestClient, listed: Engine
) -> None:
    client.put(f"/api/instruments/{GOLDBEES[0]}/tracking", json={"asset_class": "gold"})
    with Session(listed) as session:
        session.execute(
            update(UpstoxInstrument)
            .where(UpstoxInstrument.isin == GOLDBEES[0])
            .values(removed_on=date(2026, 11, 21))
        )
        session.commit()

    found = etfs(client)

    assert (found["GOLDBEES"]["listed"], found["GOLDBEES"]["asset_class"]) == (False, "gold")
    assert "OLDGOLD" not in found


def test_the_cli_tracks_and_untracks_with_the_same_audit(
    listed: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings()
    clock = FakeClock(NOW, step=timedelta(0))
    isin = SILVERBEES[0]

    assert commands.track_etf(settings, isin, AssetClass.SILVER, clock) == 0
    assert commands.track_etf(settings, isin, AssetClass.SILVER, clock) == 0
    assert commands.track_etf(settings, RELIANCE[0], AssetClass.GOLD, clock) == 1
    assert commands.untrack_etf(settings, isin, clock) == 0
    assert commands.untrack_etf(settings, isin, clock) == 1

    out, err = capsys.readouterr()
    assert out.splitlines() == [
        f"{isin} tracked as a silver ETF; the next daily bars run fetches it.",
        f"{isin} was already tracked as a silver ETF; nothing changed.",
        f"{isin} untracked; its stored bars stay.",
    ]
    assert err.splitlines() == [
        "Not tracked. RELIANCE is not a fund unit: its ISIN does not start with INF, so it is "
        "not an ETF.",
        f"Nothing changed. {isin} is not a tracked ETF.",
    ]
    assert [action for action, *_ in trail(listed)] == ["instrument_track", "instrument_untrack"]


def test_the_cli_needs_gold_or_silver(listed: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    for argv in (
        ["instruments", "track", GOLDBEES[0]],
        ["instruments", "track", GOLDBEES[0], "--asset-class", "equity"],
    ):
        with pytest.raises(SystemExit) as stopped:
            main(argv)
        assert stopped.value.code == 2
    assert "--asset-class" in capsys.readouterr().err
    assert trail(listed) == []


def test_a_locked_portfolio_shows_stored_bars_only_for_a_tracked_etf(
    client: TestClient, listed: Engine
) -> None:
    client.put(f"/api/instruments/{GOLDBEES[0]}/tracking", json={"asset_class": "gold"})
    with Session(listed) as session:
        tracked = session.scalars(select(Instrument).where(Instrument.isin == GOLDBEES[0])).one()
        # Bars are stored for an ETF he holds whether or not he tracks it.
        held = Instrument(
            isin=NIFTYBEES[0], symbol="NIFTYBEES", name="Nifty BeES", asset_class=AssetClass.EQUITY
        )
        session.add(held)
        session.flush()
        for instrument_id in (tracked.id, held.id):
            session.add(
                PriceBar(
                    instrument_id=instrument_id,
                    timeframe=Timeframe.DAY,
                    starts_at=datetime(2026, 11, 20, tzinfo=IST),
                    open=100,
                    high=101,
                    low=99,
                    close=100,
                    volume=5,
                )
            )
        session.commit()
    stored = {"sessions": 1, "first_day": "2026-11-20", "last_day": "2026-11-20"}
    assert {symbol: row["bars"] for symbol, row in etfs(client).items()} == {
        "GOLDBEES": stored,
        "NIFTYBEES": stored,
        "SILVERBEES": None,
    }

    lock_portfolio(listed)

    assert {symbol: row["bars"] for symbol, row in etfs(client).items()} == {
        "GOLDBEES": stored,
        "NIFTYBEES": None,
        "SILVERBEES": None,
    }
    untracked = client.delete(f"/api/instruments/{GOLDBEES[0]}/tracking")
    assert untracked.json()["bars"] is None
