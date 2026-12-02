"""Historical selections use their own source months and complete, common price windows."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from picks_seed import bar, ingest, instrument, month, row
from scheme_change_seed import change, change_file, ingest_changes, scheme
from sqlalchemy import Engine, delete, event
from sqlalchemy.orm import Session
from test_auth_api import gates
from trendcalm_seed import artifact

from alphapulse.api import create_app
from alphapulse.auth_api import book_visible, require_portfolio_unlock, require_session
from alphapulse.clock import IST
from alphapulse.market_calendar import Holiday
from alphapulse.market_calendar_store import import_holiday_list
from alphapulse.models import IndexBar, ListedActionSnapshot, PriceBar
from alphapulse.models.enums import ListedAction, Source
from alphapulse.settings import Settings

START, END = date(2026, 10, 1), date(2026, 11, 2)
NOW = datetime(2026, 12, 2, 12, tzinfo=IST)
IMPORTED = datetime(2026, 11, 20, 12, tzinfo=IST)


class World:
    def __init__(self, engine: Engine, path: Path) -> None:
        self.engine, self.path = engine, path
        self.ids: dict[int, int] = {}

    def picks(self, *, read: int = 330, label: str = "2026-08", leader: int = 1) -> None:
        rows = [row(leader, "1000")] + [row(i, "10") for i in range(2, 26)]
        ingest(self.engine, self.path, month(label, rows, read=read), IMPORTED)

    def changes(self, label: str = "2026-08", previous: str = "2026-07") -> None:
        source = change_file(
            label,
            [scheme(n, [change(26, "1", "2"), change(27, "2", "3")]) for n in ("A", "B", "C")],
            previous=previous,
        )
        ingest_changes(self.engine, self.path, source, IMPORTED)

    def prices(self) -> None:
        with Session(self.engine) as db:
            for i in [*range(1, 26), 26, 27]:
                self.ids[i] = instrument(db, i).id
                finish = "120" if i == 1 else "130" if i == 26 else "90" if i == 27 else "110"
                for day, price in [(START, "100"), (END, finish)]:
                    bar(db, self.ids[i], day, price, price, price)
            raw = artifact(db)
            for day, price in [(START, "20000"), (END, "21000")]:
                db.add(
                    IndexBar(
                        index_code="NIFTY 50",
                        day=day,
                        open=Decimal(price),
                        high=Decimal(price),
                        low=Decimal(price),
                        close=Decimal(price),
                        volume=0,
                        raw_artifact_id=raw,
                    )
                )
            db.commit()

    def get(self, at: datetime = NOW) -> dict[str, Any]:
        app = create_app(Settings(), clock=FakeClock(at, step=timedelta(0)))
        with api_client(app) as client:
            response = client.get("/api/backtesting/funds")
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result


@pytest.fixture
def world(clean_ops: Engine, tmp_path: Path) -> World:
    return World(clean_ops, tmp_path)


def test_returns_use_canonical_capped_weights_and_equal_weight_conviction(world: World) -> None:
    world.picks()
    world.changes()
    world.prices()
    body = world.get()
    (result,) = body["months"]
    assert (result["month"], result["start"], result["end"], result["nifty_pct"]) == (
        "2026-08",
        "2026-10-01",
        "2026-11-02",
        "5.00",
    )
    assert result["picks"] == {
        "names": 25,
        "priced": 25,
        "return_pct": "11.00",
        "reason": None,
        "imported_at": IMPORTED.isoformat(),
        "schemes_read": 330,
        "schemes_expected": 333,
    }
    assert (result["conviction"]["names"], result["conviction"]["return_pct"]) == (2, "10.00")
    assert any("may be later" in line for line in body["caveats"])


def test_missing_stock_prices_never_drop_a_member_or_block_the_other_cohort(world: World) -> None:
    world.picks()
    world.changes()
    world.prices()
    with Session(world.engine) as db:
        db.execute(delete(PriceBar).where(PriceBar.instrument_id == world.ids[1]))
        bar(db, world.ids[1], date(2026, 10, 2), "100", "100", "100")
        db.commit()
    (result,) = world.get()["months"]
    assert (result["picks"]["names"], result["picks"]["priced"]) == (25, 24)
    assert result["picks"]["return_pct"] is None
    assert "No stocks are dropped" in result["picks"]["reason"]
    assert result["conviction"]["return_pct"] == "10.00"
    assert result["nifty_pct"] == "5.00"


def test_missing_conviction_file_and_below_floor_picks_are_independent(world: World) -> None:
    world.picks(read=200)
    world.changes()
    world.prices()
    (result,) = world.get()["months"]
    assert result["picks"]["return_pct"] is None
    assert "90% floor" in result["picks"]["reason"]
    assert result["conviction"]["return_pct"] == "10.00"


def test_later_source_months_never_change_an_earlier_selection(world: World) -> None:
    world.picks()
    world.prices()
    before = world.get()["months"][0]
    world.picks(label="2026-09", leader=26)
    after = world.get()["months"]
    assert after[0] == before
    assert before["picks"]["return_pct"] == "11.00"
    assert before["conviction"]["return_pct"] is None
    assert after[1]["picks"]["return_pct"] is None
    assert after[1]["window_reason"]


def test_a_change_only_month_is_tested_without_fund_picks(world: World) -> None:
    world.changes()
    world.prices()
    (result,) = world.get()["months"]
    assert result["picks"]["reason"] == "No source file is stored for this month."
    assert result["conviction"]["return_pct"] == "10.00"


def test_missing_bought_more_price_never_blocks_fund_picks(world: World) -> None:
    world.picks()
    world.changes()
    world.prices()
    with Session(world.engine) as db:
        db.execute(delete(PriceBar).where(PriceBar.instrument_id == world.ids[26]))
        db.commit()
    (result,) = world.get()["months"]
    assert result["picks"]["return_pct"] == "11.00"
    assert result["conviction"]["return_pct"] is None
    assert result["conviction"]["names"] == 2
    assert result["conviction"]["priced"] == 1


def test_a_skipped_change_month_cannot_be_called_a_monthly_cohort(world: World) -> None:
    world.changes(previous="2026-06")
    world.prices()
    (result,) = world.get()["months"]
    assert result["conviction"]["return_pct"] is None
    assert result["conviction"]["reason"] == "The change file does not compare consecutive months."


def test_a_window_is_not_extrapolated_before_its_end_session(world: World) -> None:
    world.picks()
    world.prices()
    (result,) = world.get(datetime(2026, 10, 20, 12, tzinfo=IST))["months"]
    assert result["end"] is None
    assert result["picks"]["return_pct"] is None
    assert result["nifty_pct"] is None


def test_sparse_benchmark_cannot_shift_the_window_to_mid_month(world: World) -> None:
    world.picks()
    world.prices()
    with Session(world.engine) as db:
        db.execute(delete(IndexBar).where(IndexBar.day == START))
        price = Decimal(20000)
        db.add(
            IndexBar(
                index_code="NIFTY 50",
                day=date(2026, 10, 15),
                open=price,
                high=price,
                low=price,
                close=price,
                volume=0,
                raw_artifact_id=artifact(db),
            )
        )
        db.commit()
    (result,) = world.get()["months"]
    assert result["start"] is None
    assert result["picks"]["return_pct"] is None


def test_loaded_calendar_refuses_a_missing_first_session(world: World) -> None:
    world.picks()
    world.prices()
    with Session(world.engine) as db:
        import_holiday_list(db, 2026, [], Source.MANUAL, NOW)
        db.execute(delete(IndexBar).where(IndexBar.day == START))
        price = Decimal(20000)
        db.add(
            IndexBar(
                index_code="NIFTY 50",
                day=date(2026, 10, 2),
                open=price,
                high=price,
                low=price,
                close=price,
                volume=0,
                raw_artifact_id=artifact(db),
            )
        )
        db.commit()
    (result,) = world.get()["months"]
    assert result["start"] is None
    assert result["picks"]["return_pct"] is None


def test_another_index_can_prove_the_first_nifty_close_is_missing(world: World) -> None:
    world.picks()
    world.prices()
    with Session(world.engine) as db:
        db.execute(delete(IndexBar).where(IndexBar.day == START))
        price = Decimal(20000)
        raw = artifact(db)
        for code, day in [("NIFTY 500", START), ("NIFTY 50", date(2026, 10, 2))]:
            db.add(
                IndexBar(
                    index_code=code,
                    day=day,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=0,
                    raw_artifact_id=raw,
                )
            )
        db.commit()
    (result,) = world.get()["months"]
    assert result["start"] == START.isoformat()
    assert result["nifty_pct"] is None
    assert result["picks"]["return_pct"] is None


def test_calendar_holiday_can_move_the_first_session(world: World) -> None:
    world.picks()
    world.prices()
    with Session(world.engine) as db:
        import_holiday_list(db, 2026, [Holiday(START, "Synthetic holiday")], Source.MANUAL, NOW)
        price = Decimal(20000)
        db.add(
            IndexBar(
                index_code="NIFTY 50",
                day=date(2026, 10, 2),
                open=price,
                high=price,
                low=price,
                close=price,
                volume=0,
                raw_artifact_id=artifact(db),
            )
        )
        db.commit()
    (result,) = world.get()["months"]
    assert result["start"] == "2026-10-02"
    assert result["nifty_pct"] == "5.00"
    assert result["picks"]["return_pct"] is None


def test_actions_withhold_one_cohort_even_when_both_closes_exist(world: World) -> None:
    world.picks()
    world.changes()
    world.prices()
    with Session(world.engine) as db:
        db.add(
            ListedActionSnapshot(
                instrument_id=world.ids[26],
                kind=ListedAction.SPLIT,
                ex_date=date(2026, 10, 15),
                announced_on=START,
                dividend_type="",
                known_from=IMPORTED,
                record_date=date(2026, 10, 16),
                ratio_from=1,
                ratio_to=2,
                rupees=None,
                details="Synthetic split",
                raw_artifact_id=artifact(db),
            )
        )
        db.commit()
    (result,) = world.get()["months"]
    assert result["conviction"]["return_pct"] is None
    assert result["conviction"]["priced"] == 1
    assert "corporate action" in result["conviction"]["reason"]
    assert result["picks"]["return_pct"] == "11.00"


def test_the_route_needs_login_but_never_reads_the_private_book(world: World) -> None:
    world.picks()
    world.prices()
    lock_portfolio(world.engine)
    statements = []

    def record(connection: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement.lower())

    event.listen(Engine, "before_cursor_execute", record)
    try:
        assert world.get()["months"][0]["picks"]["return_pct"] == "11.00"
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    assert any("fund_stock" in sql for sql in statements)
    assert not any("holding_snapshot" in sql or "transaction" in sql for sql in statements)
    calls = gates(create_app(Settings()))[("GET", "/api/backtesting/funds")]
    assert require_session in calls
    assert require_portfolio_unlock not in calls
    assert book_visible not in calls


def test_no_source_months_is_an_explicit_empty_record(world: World) -> None:
    assert world.get()["months"] == []
