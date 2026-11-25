"""The stored monthly plan: the `picks_plan` job that builds it, `GET /api/picks/today` reading
it, and the tick that marks a step placed.

The world is `test_picks_api`'s: 40 stocks closing at 100 on 20 Nov 2026, October's list, and
the clock at 10:00 IST on Monday 23 Nov 2026, so the previous trading session is Friday 20 Nov.
Holding 50 of stock 1, 10 of stock 30 and 10 of stock 40 gives a trim of 47 of stock 1, a keep of
stock 30 (rank 30), a sale of stock 40 (rank 40) and a buy of each other pick.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from picks_seed import ingest, isin, month, row, standard_rows
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_picks_api import NOW, World, by_isin, october, today

from alphapulse.api import create_app
from alphapulse.commands import rebuild_plan
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.market_calendar import Holiday
from alphapulse.market_calendar_store import import_holiday_list
from alphapulse.models import PicksPlan
from alphapulse.models.enums import JobStatus, Source
from alphapulse.picks.charges import Side, charges
from alphapulse.settings import Settings

D = Decimal
HOLDINGS = [(1, "50"), (30, "10"), (40, "10")]


@pytest.fixture
def world(clean_ops: Engine, tmp_path: Any) -> World:
    return World(clean_ops, tmp_path)


def run(world: World, at: datetime = NOW) -> int:
    result = Runner(world.engine, clock=FakeClock(at)).run_now(JOBS["picks_plan"])
    assert result.status is JobStatus.SUCCEEDED, result.error
    assert result.rows_changed is not None
    return result.rows_changed


def plans(world: World) -> list[PicksPlan]:
    with Session(world.engine) as session:
        return list(session.scalars(select(PicksPlan).order_by(PicksPlan.id)))


def ready(world: World) -> None:
    world.stocks(40)
    october(world)
    world.holds(HOLDINGS)


def tick(world: World, plan_id: int, i: int, placed: bool = True, at: datetime = NOW) -> Any:
    clock = FakeClock(at, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=world.store), clock=clock)) as client:
        return client.put(
            f"/api/picks/plan/{plan_id}/lines/{isin(i)}/placed", json={"placed": placed}
        )


def corrected(world: World, at: datetime) -> None:
    rows = standard_rows(40)
    rows[35] = row(36, "640.5000")
    ingest(world.engine, world.store, month("2026-10", rows, previous="2026-09"), at)


# The job


def test_the_job_builds_one_plan_and_writes_nothing_more_while_it_stands(world: World) -> None:
    ready(world)

    assert today(world)["plan_waiting"] == "not_built"
    written = run(world)

    body = today(world)
    # The plan and one line for each of the 25 picks, the keep and the sale.
    assert written == 1 + 27
    assert body["plan_waiting"] is None
    assert body["plan"]["id"] == plans(world)[0].id
    assert run(world, NOW + timedelta(minutes=10)) == 0
    assert len(plans(world)) == 1


def test_no_plan_is_built_without_a_groww_sync(world: World) -> None:
    world.stocks(40)
    october(world)

    assert run(world) == 0
    body = today(world)
    assert (body["plan"], body["plan_waiting"]) == (None, "no_groww_sync")
    assert {a["step"] for a in body["actions"]} == {None}


def test_no_plan_is_built_from_a_sync_older_than_the_previous_session(world: World) -> None:
    world.stocks(40)
    october(world)
    # Wednesday 18 Nov, before Friday 20 Nov's session.
    world.holds(HOLDINGS, on=date(2026, 11, 18))

    assert run(world) == 0
    assert today(world)["plan_waiting"] == "stale_groww_sync"


def test_no_plan_is_built_while_a_pick_has_no_close(world: World) -> None:
    world.stocks(40, unpriced=(5,))
    october(world)
    world.holds(HOLDINGS)

    assert run(world) == 0
    assert today(world)["plan_waiting"] == "missing_close"


def test_a_corrected_file_replaces_an_untouched_plan(world: World) -> None:
    ready(world)
    run(world)

    corrected(world, NOW + timedelta(minutes=5))
    assert run(world, NOW + timedelta(minutes=10)) > 0

    first, second = plans(world)
    assert first.file_sha256 != second.file_sha256
    body = today(world)
    assert (body["plan"]["id"], body["plan"]["list_changed_on"]) == (second.id, None)


def test_a_ticked_plan_stays_through_a_corrected_file_and_says_the_list_changed(
    world: World,
) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)
    assert tick(world, built.id, 40).status_code == 200

    corrected(world, NOW + timedelta(minutes=5))
    assert run(world, NOW + timedelta(minutes=10)) == 0

    body = today(world)
    assert (body["plan"]["id"], body["plan"]["list_changed_on"]) == (built.id, "2026-11-23")
    assert by_isin(body)[isin(40)]["step"]["placed_at"] is not None


def test_a_new_month_replaces_a_ticked_plan_and_carries_no_tick(world: World) -> None:
    ready(world)
    run(world)
    (old,) = plans(world)
    tick(world, old.id, 40)

    world.month(month("2026-11", standard_rows(40), previous="2026-10"))
    run(world, NOW + timedelta(minutes=10))

    body = today(world)
    assert body["plan"]["month"] == "2026-11"
    assert body["plan"]["id"] != old.id
    assert {a["step"]["placed_at"] for a in body["actions"]} == {None}
    assert tick(world, old.id, 40).status_code == 409


def test_the_rebuild_command_replaces_a_ticked_plan(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    ready(world)
    run(world)
    (old,) = plans(world)
    tick(world, old.id, 40)

    assert rebuild_plan(Settings(), clock=FakeClock(NOW + timedelta(minutes=1))) == 0

    (_, new) = plans(world)
    assert f"Built plan {new.id} with 27 steps" in capsys.readouterr().out
    assert today(world)["plan"]["steps_done"] == 0


def test_the_rebuild_command_builds_nothing_without_a_groww_sync(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.stocks(40)
    october(world)

    assert rebuild_plan(Settings(), clock=FakeClock(NOW)) == 1
    assert "Groww's holdings have never synced" in capsys.readouterr().out
    assert plans(world) == []


# The read


def test_a_plans_actions_do_not_change_when_the_holdings_do(world: World) -> None:
    ready(world)
    run(world)
    before = today(world)

    world.holds([(2, "30"), (3, "30")], on=date(2026, 11, 24))

    after = today(world)
    shape = [(a["isin"], a["action"]) for a in before["actions"]]
    assert [(a["isin"], a["action"]) for a in after["actions"]] == shape
    assert after["portfolio"]["stock_value"] == before["portfolio"]["stock_value"] == "7000.0000"
    trim = by_isin(after)[isin(1)]
    assert (trim["action"], trim["shares"], trim["held"]["quantity"]) == ("trim", 47, "50.000000")


def test_the_plan_states_its_money_and_each_step_its_figures(world: World) -> None:
    ready(world)
    run(world)

    body = today(world)

    plan = body["plan"]
    sell, trim, buy = (by_isin(body)[isin(i)] for i in (40, 1, 2))
    sale_charges = charges(Side.SELL, D(1000)).total + charges(Side.SELL, D(4700)).total
    assert (plan["sales"], plan["sale_charges"]) == ("5700.0000", f"{sale_charges:.4f}")
    cash = D(plan["buys"]) + D(plan["buy_charges"]) - (D(plan["sales"]) - D(plan["sale_charges"]))
    assert D(plan["cash_needed"]) == cash
    assert (plan["month"], plan["holdings_as_of"], plan["next_list_due"]) == (
        "2026-10",
        "2026-11-21",
        "2026-12-10",
    )
    # Neither sold stock has a trade on file, so neither sale's tax is estimated.
    assert (plan["tax"], plan["tax_unestimated"]) == ("0.0000", 2)
    assert sell["step"]["tax_refused"].startswith("No trades in S40 are on file")
    assert (plan["steps_done"], plan["steps_total"]) == (0, 26)
    assert sell["step"]["expected_quantity"] == "0.000000"
    assert trim["step"]["expected_quantity"] == "3.000000"
    assert (buy["step"]["plan_price"], buy["step"]["plan_price_day"]) == (
        "100.00000000",
        "2026-11-20",
    )
    assert buy["step"]["can_tick"] and not by_isin(body)[isin(30)]["step"]["can_tick"]
    assert buy["industry"] == "Banks"
    # Stock 1 is the only pick held, above its target, so the match is its target share.
    assert body["match"]["pct"] == trim["target_weight_pct"]
    assert body["tracking"]["started_on"] == "2026-11-23"


def test_groww_shows_a_step_done_or_moved_short_of_done(world: World) -> None:
    ready(world)
    run(world)
    # Groww's 16:30 sync after the plan: stock 40 sold, 10 of stock 1's 47 sold, 3 shares of
    # stock 2 bought where the plan said 2, and none of stock 4 yet.
    world.holds([(1, "40"), (30, "10"), (2, "3")], on=date(2026, 11, 23))

    body = today(world)

    steps = {i: by_isin(body)[isin(i)]["step"] for i in (40, 1, 2, 30, 4)}
    assert (steps[40]["groww_quantity"], steps[40]["groww_done"]) == ("0", True)
    assert (steps[1]["groww_done"], steps[1]["groww_differs"]) == (False, True)
    assert (steps[2]["groww_done"], steps[2]["groww_differs"]) == (True, False)
    assert (steps[30]["groww_done"], steps[30]["groww_differs"]) == (False, False)
    assert (steps[4]["groww_quantity"], steps[4]["groww_done"]) == ("0", False)
    assert body["plan"]["steps_done"] == 2


def test_groww_shows_nothing_before_a_sync_after_the_plan(world: World) -> None:
    ready(world)
    run(world)

    step = by_isin(today(world))[isin(40)]["step"]

    assert (step["groww_quantity"], step["groww_done"], step["groww_differs"]) == (
        None,
        False,
        False,
    )


# The tick


def test_a_tick_marks_a_step_placed_and_clearing_it_undoes_that(world: World) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)

    ticked = tick(world, built.id, 40, at=NOW + timedelta(hours=1))
    assert ticked.status_code == 200
    body = ticked.json()
    assert by_isin(body)[isin(40)]["step"]["placed_at"] == "2026-11-23T11:00:00+05:30"
    assert body["plan"]["steps_done"] == 1

    cleared = tick(world, built.id, 40, placed=False).json()
    assert by_isin(cleared)[isin(40)]["step"]["placed_at"] is None
    assert cleared["plan"]["steps_done"] == 0


def test_a_tick_refuses_a_stale_plan_an_unknown_line_and_a_step_with_nothing_to_place(
    world: World,
) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)

    assert tick(world, built.id + 1, 40).status_code == 409
    assert tick(world, built.id, 39).status_code == 404
    # Stock 30 is kept.
    assert tick(world, built.id, 30).status_code == 422


def test_a_buy_below_one_share_cannot_be_ticked(world: World) -> None:
    world.stocks(40)
    october(world)
    # 10 shares of stock 40 at 100 are the whole budget: no pick's share reaches one share.
    world.holds([(40, "10")])
    run(world)
    (built,) = plans(world)

    buy = by_isin(today(world))[isin(2)]
    assert (buy["sizing"]["kind"], buy["step"]["can_tick"]) == ("below_one_share", False)
    assert buy["step"]["cash_after"] is None
    assert tick(world, built.id, 2).status_code == 422


def test_a_locked_portfolio_hides_the_plan_and_refuses_the_tick(world: World) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)

    lock_portfolio(world.engine)

    with world.client() as client:
        assert client.get("/api/picks/today").status_code == 423
    assert tick(world, built.id, 40).status_code == 423


def test_a_market_holiday_moves_the_previous_session_back(world: World) -> None:
    world.stocks(40)
    october(world)
    # Thursday 19 Nov's sync, with Friday 20 Nov a holiday: Monday's previous session is the
    # Thursday, so the sync is fresh.
    world.holds(HOLDINGS, on=date(2026, 11, 19))
    with Session(world.engine) as session:
        holiday = Holiday(date(2026, 11, 20), "A test holiday")
        import_holiday_list(session, 2026, [holiday], Source.MANUAL, NOW)
        session.commit()

    assert run(world) > 0
    assert today(world)["plan"]["holdings_as_of"] == "2026-11-19"
