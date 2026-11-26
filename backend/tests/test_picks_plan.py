"""The stored monthly plan: the `picks_plan` job that builds it, `GET /api/picks/today` reading
it, and the tick that marks a step placed.

The world is `test_picks_api`'s: 40 stocks closing at 100 on 20 Nov 2026, October's list, and
the clock at 10:00 IST on Monday 23 Nov 2026, so the previous trading session is Friday 20 Nov.
Holding 50 of stock 1, 10 of stock 30 and 10 of stock 40 gives a trim of 47 of stock 1, a keep of
stock 30 (rank 30), a sale of stock 40 (rank 40) and a buy of each other pick.
"""

import threading
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock, host_limit
from ledger_seed import listed_action
from picks_seed import bar, ingest, isin, month, row, standard_rows
from sqlalchemy import Engine, event, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_picks_api import NOW, World, by_isin, october, today

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.commands import rebuild_plan
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.market_calendar import Holiday
from alphapulse.market_calendar_store import import_holiday_list
from alphapulse.models import Instrument, PicksPlan, ProviderStatus
from alphapulse.models.enums import JobStatus, ListedAction, Source
from alphapulse.picks import plan_store
from alphapulse.picks.charges import Side, charges
from alphapulse.picks.plan import PlanWaiting
from alphapulse.processes import main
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


def corrected(world: World, at: datetime, drop: int | None = None) -> None:
    """A corrected October file. `drop` leaves that stock out of it."""
    rows = standard_rows(40)
    rows[35] = row(36, "640.5000")
    rows = [r for r in rows if r["isin"] != (None if drop is None else isin(drop))]
    document = month("2026-10", rows, previous="2026-09", read=331)
    ingest(world.engine, world.store, document, at)


def split(world: World, i: int, ex_date: date) -> None:
    """A 2-for-1 split of stock `i`, ex on `ex_date`."""
    with Session(world.engine) as session:
        stock = session.get_one(Instrument, world.ids[i])
        listed_action(session, world.store, stock, ListedAction.SPLIT, ex_date, (1, 2))
        session.commit()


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
    assert body["match"]["pct"] is None


def test_no_plan_is_built_while_the_groww_sync_left_a_holding_unsaved(world: World) -> None:
    ready(world)
    # Groww listed a fourth holding, one the sync could not save.
    with Session(world.engine) as session:
        session.execute(update(ProviderStatus).values(holdings=4))
        session.commit()

    assert run(world) == 0
    body = today(world)
    assert (body["plan"], body["plan_waiting"]) == (None, "incomplete_groww_sync")


def test_no_plan_is_built_while_a_split_falls_between_a_close_and_the_sync(world: World) -> None:
    ready(world)
    # Stock 2's close is Friday 20 Nov's, and its split went ex on Saturday 21 Nov, the day of
    # Groww's holdings: the close is from before the split and the count from after it.
    split(world, 2, date(2026, 11, 21))

    assert run(world) == 0
    body = today(world)
    assert (body["plan_waiting"], body["waiting_for"]) == ("split_pending", ["Stock 2 Limited"])


def test_a_split_being_applied_is_the_reason_given_before_a_missing_close(world: World) -> None:
    world.stocks(40, unpriced=(5,))
    october(world)
    world.holds(HOLDINGS)
    split(world, 2, date(2026, 11, 21))

    assert run(world) == 0
    body = today(world)
    assert (body["plan_waiting"], body["waiting_for"]) == ("split_pending", ["Stock 2 Limited"])


def test_no_plan_is_written_when_a_newer_month_becomes_current_under_the_build(
    world: World,
) -> None:
    ready(world)
    stored: list[bool] = []

    def store_november(*args: Any) -> None:
        if not stored and "FROM fund_stock" in args[2]:
            stored.append(True)
            world.month(month("2026-11", standard_rows(40), previous="2026-10"))

    event.listen(world.engine, "after_cursor_execute", store_november)
    try:
        assert run(world) == 0
    finally:
        event.remove(world.engine, "after_cursor_execute", store_november)

    assert (stored, plans(world)) == ([True], [])
    assert run(world, NOW + timedelta(minutes=10)) > 0
    (built,) = plans(world)
    assert built.month == date(2026, 11, 1)


def test_no_plan_is_built_from_a_friday_sync_and_a_post_split_monday_close(
    world: World,
) -> None:
    world.stocks(40)
    october(world)
    # Friday's sync has the old count. Monday 23 Nov is the ex-date, and Monday's close of 50 is
    # after it, so 50 would price shares counted before the split.
    world.holds(HOLDINGS, on=date(2026, 11, 20))
    with Session(world.engine) as session:
        bar(session, world.ids[2], date(2026, 11, 23), "50", "49", "51")
        session.commit()
    split(world, 2, date(2026, 11, 23))

    assert run(world) == 0
    body = today(world)
    assert (body["plan_waiting"], body["waiting_for"]) == ("split_pending", ["Stock 2 Limited"])


def test_a_split_credited_late_holds_the_build_and_flags_a_stored_plan(world: World) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)
    # Ex on Friday 20 Nov, the day of the close the plan was priced on, so the close is after
    # it. Saturday's sync is one session later and may not show the new shares yet.
    split(world, 2, date(2026, 11, 20))

    assert by_isin(today(world))[isin(2)]["step"]["split_since"] == "2026-11-20"
    corrected(world, NOW + timedelta(minutes=5))
    with Session(world.engine) as session:
        assert plan_store.build(session, NOW + timedelta(minutes=10)).waiting is (
            PlanWaiting.SPLIT_PENDING
        )
    assert [p.id for p in plans(world)] == [built.id]


def test_a_split_three_sessions_before_the_sync_does_not_hold_the_build(world: World) -> None:
    ready(world)
    # Ex on Monday 16 Nov. Friday 20 Nov's close and Saturday's sync both come after it.
    split(world, 2, date(2026, 11, 16))

    assert run(world) > 0
    assert by_isin(today(world))[isin(2)]["step"]["split_since"] is None


def test_no_plan_is_built_when_groww_status_and_holdings_are_from_different_syncs(
    world: World,
) -> None:
    ready(world)
    synced: list[bool] = []

    def sync_again(*args: Any) -> None:
        if not synced and "FROM holding_snapshot" in args[2]:
            synced.append(True)
            with Session(world.engine) as session:
                session.execute(
                    update(ProviderStatus).values(
                        synced_at=datetime(2026, 11, 23, 9, 30, tzinfo=IST)
                    )
                )
                session.commit()

    event.listen(world.engine, "after_cursor_execute", sync_again)
    try:
        with Session(world.engine) as session:
            built = plan_store.build(session, NOW)
    finally:
        event.remove(world.engine, "after_cursor_execute", sync_again)

    assert (synced, built.plan_id, built.waiting) == (
        [True],
        None,
        PlanWaiting.INCOMPLETE_GROWW_SYNC,
    )


def test_no_plan_is_written_when_the_month_file_changes_under_the_build(world: World) -> None:
    ready(world)
    stored: list[bool] = []

    def store_a_corrected_file(*args: Any) -> None:
        if not stored and "FROM fund_stock" in args[2]:
            stored.append(True)
            corrected(world, NOW + timedelta(minutes=1))

    event.listen(world.engine, "after_cursor_execute", store_a_corrected_file)
    try:
        assert run(world) == 0
    finally:
        event.remove(world.engine, "after_cursor_execute", store_a_corrected_file)

    assert (stored, plans(world)) == ([True], [])
    assert run(world, NOW + timedelta(minutes=10)) > 0
    (built,) = plans(world)
    assert built.schemes_read == 331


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


def test_a_ticked_plan_stays_after_a_rule_change_and_says_so(world: World) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)
    tick(world, built.id, 40)
    with Session(world.engine) as session:
        session.execute(update(PicksPlan).values(rule="20/30/10/1"))
        session.commit()

    assert run(world, NOW + timedelta(minutes=10)) == 0

    plan = today(world)["plan"]
    assert (plan["id"], plan["rule_changed"], plan["steps_done"]) == (built.id, True, 1)


def test_the_stored_budget_is_the_stored_stock_value_less_the_kept_value(world: World) -> None:
    world.stocks(40)
    october(world)
    # Closes of 20.00006 and 10.00006 give 30.00012 of stock money, 10.00006 of it kept. Rounded
    # to four places each, 30.0001 less 10.0001 is 20.0000, where the budget rounds to 20.0001.
    with Session(world.engine) as session:
        bar(session, world.ids[1], date(2026, 11, 21), "20.00006", "20", "21")
        bar(session, world.ids[30], date(2026, 11, 21), "10.00006", "10", "11")
        session.commit()
    world.holds([(1, "1"), (30, "1")])

    assert run(world) > 0

    (built,) = plans(world)
    assert (built.stock_value, built.kept_value, built.budget) == (
        D("30.0001"),
        D("10.0001"),
        D("20.0000"),
    )


def test_a_tick_that_lands_after_a_replacement_is_refused(world: World) -> None:
    ready(world)
    run(world)
    (old,) = plans(world)
    corrected(world, NOW + timedelta(minutes=5))
    answers: list[int] = []

    with Session(world.engine) as building:
        built = plan_store.build(building, NOW + timedelta(minutes=10))
        assert built.plan_id is not None
        # The tick comes while the new plan is written and not yet committed.
        ticking = threading.Thread(
            target=lambda: answers.append(tick(world, old.id, 40).status_code)
        )
        ticking.start()
        until_a_lock_is_awaited(world.engine)
        building.commit()
    ticking.join(timeout=host_limit(30))

    assert answers == [409]
    body = today(world)
    assert body["plan"]["id"] == built.plan_id
    assert by_isin(body)[isin(40)]["step"]["placed_at"] is None
    with Session(world.engine) as session:
        assert (
            session.scalar(text("SELECT count(*) FROM picks_plan_line WHERE placed_at IS NOT NULL"))
            == 0
        )


def until_a_lock_is_awaited(engine: Engine) -> None:
    deadline = time.monotonic() + host_limit(10)
    while time.monotonic() < deadline:
        with engine.connect() as connection:
            waiting = connection.scalar(
                text(
                    "SELECT count(*) FROM pg_locks JOIN pg_database ON pg_database.oid = database "
                    "WHERE datname = current_database() AND locktype = 'advisory' AND NOT granted"
                )
            )
        if waiting:
            return
        time.sleep(0.01)
    raise AssertionError("the tick never waited for the plan's lock")


def test_a_stock_dropped_by_a_corrected_file_still_shows_in_a_ticked_plan(world: World) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)
    tick(world, built.id, 40)
    before = by_isin(today(world))[isin(5)]

    corrected(world, NOW + timedelta(minutes=5), drop=5)
    assert run(world, NOW + timedelta(minutes=10)) == 0

    body = today(world)
    assert (body["plan"]["id"], body["plan"]["list_changed_on"], body["plan_waiting"]) == (
        built.id,
        "2026-11-23",
        None,
    )
    dropped = by_isin(body)[isin(5)]
    assert (dropped["action"], dropped["standing"], dropped["industry"]) == (
        "buy",
        before["standing"],
        "Banks",
    )
    assert dropped["standing"]["rank"] == 5
    assert by_isin(body)[isin(40)]["step"]["placed_at"] is not None
    # The month as the plan was built from it, not as corrected.
    assert body["month"]["schemes_read"] == 330


# Splits and bonuses

SPLIT_HOLDINGS = [(1, "50"), (2, "1"), (30, "10"), (40, "10")]


def test_an_add_doubled_by_a_split_is_not_done_and_leaves_the_plan_untouched(
    world: World,
) -> None:
    world.stocks(40)
    october(world)
    world.holds(SPLIT_HOLDINGS)
    run(world)
    add = by_isin(today(world))[isin(2)]
    assert (add["action"], add["step"]["expected_quantity"]) == ("add", "2.000000")
    # Ex on the build day, after the Groww holdings the plan was built from: 1 share becomes 2
    # with no purchase.
    split(world, 2, date(2026, 11, 23))
    world.holds([(1, "50"), (2, "2"), (30, "10"), (40, "10")], on=date(2026, 11, 23))

    body = today(world)

    step = by_isin(body)[isin(2)]["step"]
    assert (step["split_since"], step["groww_done"], step["groww_differs"]) == (
        "2026-11-23",
        False,
        True,
    )
    assert (step["groww_quantity"], step["shares_left"]) == ("2.000000", None)
    assert body["plan"]["steps_done"] == 0
    # Three days on, with the post-split close on file and Groww synced again, a corrected file
    # replaces the plan, which the split left untouched.
    later = datetime(2026, 11, 26, 10, 0, tzinfo=IST)
    with Session(world.engine) as session:
        bar(session, world.ids[2], date(2026, 11, 23), "50", "49", "51")
        session.commit()
    world.holds([(1, "50"), (2, "2"), (30, "10"), (40, "10")], on=date(2026, 11, 25))
    corrected(world, later - timedelta(minutes=5))
    assert run(world, later) > 0
    assert len(plans(world)) == 2


def test_a_split_on_the_holdings_day_is_flagged_once_on_file(world: World) -> None:
    world.stocks(40)
    october(world)
    world.holds(SPLIT_HOLDINGS)
    run(world)
    # Ex on Saturday 21 Nov, the day of the holdings the plan was built from, and after Friday's
    # close it was priced on. Groww credits the new share days later.
    split(world, 2, date(2026, 11, 21))
    world.holds([(1, "50"), (2, "2"), (30, "10"), (40, "10")], on=date(2026, 11, 23))

    step = by_isin(today(world))[isin(2)]["step"]

    assert (step["split_since"], step["groww_done"], step["groww_differs"]) == (
        "2026-11-21",
        False,
        True,
    )


def test_a_full_sale_groww_shows_at_none_is_done_through_a_split(world: World) -> None:
    ready(world)
    run(world)
    split(world, 40, date(2026, 11, 23))
    world.holds([(1, "50"), (30, "10")], on=date(2026, 11, 23))

    body = today(world)

    step = by_isin(body)[isin(40)]["step"]
    assert (step["split_since"], step["groww_done"], step["groww_differs"]) == (
        "2026-11-23",
        True,
        False,
    )
    assert body["plan"]["steps_done"] == 1


def test_a_split_announced_for_a_later_day_is_not_flagged(world: World) -> None:
    world.stocks(40)
    october(world)
    world.holds(SPLIT_HOLDINGS)
    run(world)
    split(world, 2, date(2026, 11, 24))
    world.holds([(1, "50"), (2, "2"), (30, "10"), (40, "10")], on=date(2026, 11, 23))

    step = by_isin(today(world))[isin(2)]["step"]

    assert (step["split_since"], step["groww_done"]) == (None, True)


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
    # Neither sold stock has a trade on file, so no sale's tax is estimated and there is no total.
    assert (plan["tax"], plan["tax_unestimated"], plan["tax_refused"]) == (
        None,
        2,
        "The plan's 2 sales have no tax estimate, so there is no total.",
    )
    assert sell["step"]["tax_refused"].startswith("No trades in S40 are on file")
    assert sell["step"]["tax_refused_kind"] == "trades"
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
    # 37 more of the trim's 47 to sell, down from 40 to the 3 the plan aims for.
    assert steps[1]["shares_left"] == "37.000000"
    assert (steps[40]["shares_left"], steps[2]["shares_left"]) == (None, None)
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


# Rebuilding with the cash he states

CASH = "6000"


def rebuild(world: World, cash: Any, plan_id: int | None, at: datetime = NOW) -> Any:
    clock = FakeClock(at, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=world.store), clock=clock)) as client:
        return client.post("/api/picks/plan/rebuild", json={"cash": cash, "plan_id": plan_id})


def today_at(world: World, at: datetime) -> dict[str, Any]:
    clock = FakeClock(at, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=world.store), clock=clock)) as client:
        response = client.get("/api/picks/today")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def buys(body: dict[str, Any]) -> dict[str, int]:
    return {
        a["isin"]: a["sizing"]["shares"]
        for a in body["actions"]
        if a["action"] == "buy" and a["sizing"]["kind"] == "shares"
    }


def test_a_rebuild_with_cash_sizes_larger_buys_than_the_jobs_plan(world: World) -> None:
    ready(world)
    run(world)
    (job_plan,) = plans(world)
    before = today(world)
    assert (before["plan"]["cash"], before["plan"]["cash_stated"]) == ("0.0000", False)

    answer = rebuild(world, CASH, job_plan.id, at=NOW + timedelta(minutes=5))

    assert answer.status_code == 200, answer.text
    after = answer.json()
    assert after["plan"]["id"] != job_plan.id
    assert (after["plan"]["cash"], after["plan"]["cash_stated"]) == ("6000.0000", True)
    # The budget doubles from 6,000 to 12,000, so every buy at least doubles, give or take a
    # rounded-down share.
    assert buys(after).keys() == buys(before).keys()
    assert all(buys(after)[i] >= 2 * buys(before)[i] for i in buys(before))
    assert D(after["plan"]["buys"]) > D(before["plan"]["buys"])
    assert after["portfolio"]["budget"] == "12000.0000"
    assert after["plan"]["earlier_sales_done"] is False
    # The old plan stays stored.
    assert [p.id for p in plans(world)] == [job_plan.id, after["plan"]["id"]]


def test_the_plan_stores_its_cash_and_the_budget_check_holds(world: World) -> None:
    ready(world)
    assert rebuild(world, "6000.5", None).status_code == 200

    (built,) = plans(world)
    assert (built.cash, built.cash_stated) == (D("6000.5000"), True)
    assert built.budget == built.stock_value - built.kept_value + built.cash == D("12000.5000")
    broken = (
        update(PicksPlan).values(budget=PicksPlan.budget + 1),
        update(PicksPlan).values(cash=-1, budget=PicksPlan.budget - PicksPlan.cash - 1),
    )
    for statement in broken:
        with Session(world.engine) as session, pytest.raises(IntegrityError):
            session.execute(statement)


def test_a_book_with_cash_and_no_stocks_gets_a_plan_through_a_rebuild(world: World) -> None:
    world.stocks(40)
    october(world)
    world.holds([])
    assert run(world) == 0
    assert today(world)["plan_waiting"] == "no_stock_money"

    answer = rebuild(world, "100000", None)

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["plan"]["cash"] == "100000.0000"
    assert body["counts"]["buy"] == 25
    assert all(a["sizing"]["kind"] == "shares" for a in body["actions"])


def test_cash_needed_and_the_cash_after_each_buy_count_the_cash(world: World) -> None:
    ready(world)

    body = rebuild(world, CASH, None).json()

    plan = body["plan"]
    sales = D(plan["sales"]) - D(plan["sale_charges"])
    assert D(plan["cash_needed"]) == D(plan["buys"]) + D(plan["buy_charges"]) - sales - D(CASH)
    first = next(a for a in body["actions"] if a["action"] == "buy")
    spent = D(first["sizing"]["amount"]) + D(first["step"]["charges"])
    assert D(first["step"]["cash_after"]) == D(CASH) + sales - spent


def test_the_job_keeps_a_stated_plan_through_a_corrected_file_and_replaces_it_next_month(
    world: World,
) -> None:
    ready(world)
    stated = rebuild(world, "0", None).json()["plan"]
    assert (stated["cash"], stated["cash_stated"]) == ("0.0000", True)

    corrected(world, NOW + timedelta(minutes=5))
    assert run(world, NOW + timedelta(minutes=10)) == 0

    plan = today(world)["plan"]
    assert (plan["id"], plan["list_changed_on"]) == (stated["id"], "2026-11-23")
    world.month(month("2026-11", standard_rows(40), previous="2026-10"))
    assert run(world, NOW + timedelta(minutes=20)) > 0
    plan = today(world)["plan"]
    assert (plan["month"], plan["cash"], plan["cash_stated"]) == ("2026-11", "0.0000", False)


def test_a_rebuild_waits_on_the_jobs_data_conditions_and_names_the_split(world: World) -> None:
    ready(world)
    split(world, 2, date(2026, 11, 21))

    answer = rebuild(world, CASH, None)

    assert answer.status_code == 409
    body = answer.json()
    assert (body["reason"], body["waiting_for"]) == ("split_pending", ["Stock 2 Limited"])
    assert (body["name"], body["placed_at"], body["synced_at"]) == (None, None, None)
    assert plans(world) == []


def test_a_rebuild_is_refused_after_a_tick_newer_than_groww_s_sync(world: World) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)
    tick(world, built.id, 40, at=NOW + timedelta(hours=1))

    answer = rebuild(world, CASH, built.id, at=NOW + timedelta(hours=2))

    assert answer.status_code == 409
    body = answer.json()
    assert body["reason"] == "tick_after_sync"
    assert (body["name"], body["placed_at"], body["synced_at"]) == (
        "Stock 40 Limited",
        "2026-11-23T11:00:00+05:30",
        "2026-11-21T16:30:00+05:30",
    )
    assert [p.id for p in plans(world)] == [built.id]


@pytest.mark.parametrize("shown", ["another plan", "no plan"])
def test_a_rebuild_is_refused_when_the_plan_he_confirmed_is_not_current(
    world: World, shown: str
) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)

    answer = rebuild(world, CASH, built.id + 1 if shown == "another plan" else None)

    assert (answer.status_code, answer.json()["reason"]) == (409, "plan_changed")
    assert [p.id for p in plans(world)] == [built.id]


def test_a_rebuild_is_refused_with_no_fund_list(world: World) -> None:
    world.stocks(40)
    world.holds(HOLDINGS)

    answer = rebuild(world, CASH, None)

    assert (answer.status_code, answer.json()["reason"]) == (409, "no_fund_list")


@pytest.mark.parametrize(
    "cash",
    ["-5", "54,000", "1.234", "1e3", "abc", "", " 5", "NaN", "1000000000000", "1" * 15, 54000],
)
def test_a_rebuild_refuses_cash_that_is_not_rupees_to_two_places(world: World, cash: Any) -> None:
    ready(world)

    assert rebuild(world, cash, None).status_code == 422
    assert plans(world) == []


def test_a_locked_portfolio_refuses_the_rebuild(world: World) -> None:
    ready(world)
    lock_portfolio(world.engine)

    assert rebuild(world, CASH, None).status_code == 423
    assert plans(world) == []


def test_a_split_recorded_late_on_or_before_the_build_day_is_named_for_the_plan(
    world: World,
) -> None:
    ready(world)
    run(world)
    # Recorded after the build, ex on Friday 20 Nov, after stock 2's basis day and before the
    # plan was built on Monday 23 Nov. Stock 3's is ex on Tuesday 24 Nov, after the build day.
    split(world, 2, date(2026, 11, 20))
    split(world, 3, date(2026, 11, 24))

    body = today_at(world, datetime(2026, 11, 25, 10, 0, tzinfo=IST))

    assert body["plan"]["late_split"] == ["Stock 2 Limited"]
    assert by_isin(body)[isin(3)]["step"]["split_since"] == "2026-11-24"


def test_a_rebuild_after_a_sale_says_its_tax_leaves_the_earlier_sales_out(world: World) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)
    tick(world, built.id, 40)
    # Groww's 16:30 sync shows stock 40 sold.
    world.holds([(1, "50"), (30, "10")], on=date(2026, 11, 23))

    answer = rebuild(world, "1000", built.id, at=datetime(2026, 11, 23, 17, 0, tzinfo=IST))

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["plan"]["earlier_sales_done"] is True
    assert isin(40) not in by_isin(body)
    assert body["plan"]["steps_done"] == 0


def test_the_rebuild_command_counts_the_cash_it_is_given(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    ready(world)

    assert rebuild_plan(Settings(), clock=FakeClock(NOW), cash=D(CASH)) == 0

    (built,) = plans(world)
    assert (built.cash, built.cash_stated) == (D("6000.0000"), True)
    assert "counting 6000 rupees of money in Groww" in capsys.readouterr().out


def test_the_rebuild_command_without_cash_counts_the_stocks_only(world: World) -> None:
    ready(world)

    assert rebuild_plan(Settings(), clock=FakeClock(NOW)) == 0

    (built,) = plans(world)
    assert (built.cash, built.cash_stated) == (D(0), False)


def test_the_rebuild_command_refuses_cash_with_commas(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        main(["picks", "rebuild-plan", "--cash", "54,000"])

    assert exited.value.code == 2
    assert "such as 54000" in capsys.readouterr().err


def test_a_rebuild_takes_twelve_whole_digits_of_cash(world: World) -> None:
    ready(world)

    answer = rebuild(world, "999999999999.99", None)

    assert answer.status_code == 200, answer.text
    assert answer.json()["plan"]["cash"] == "999999999999.9900"


def tick_then_new_month(world: World) -> int:
    """The October plan with stock 40's sale ticked at 11:00, after Groww's Saturday sync, then
    November's list before Groww syncs again.
    """
    ready(world)
    run(world)
    (october_plan,) = plans(world)
    tick(world, october_plan.id, 40, at=NOW + timedelta(hours=1))
    world.month(month("2026-11", standard_rows(40), previous="2026-10"))
    return october_plan.id


def assert_refused_for_the_tick(answer: Any) -> None:
    assert answer.status_code == 409, answer.text
    body = answer.json()
    assert (body["reason"], body["name"], body["placed_at"]) == (
        "tick_after_sync",
        "Stock 40 Limited",
        "2026-11-23T11:00:00+05:30",
    )


def test_a_tick_on_last_month_s_plan_refuses_a_rebuild_from_the_new_month_s_preview(
    world: World,
) -> None:
    tick_then_new_month(world)
    assert today(world)["plan"] is None

    assert_refused_for_the_tick(rebuild(world, CASH, None, at=NOW + timedelta(hours=2)))
    assert len(plans(world)) == 1


def test_a_tick_on_last_month_s_plan_refuses_a_rebuild_of_the_new_month_s_plan(
    world: World,
) -> None:
    tick_then_new_month(world)
    assert run(world, NOW + timedelta(hours=2)) > 0
    november = today(world)["plan"]
    assert (november["month"], november["steps_done"]) == ("2026-11", 0)

    assert_refused_for_the_tick(rebuild(world, CASH, november["id"], at=NOW + timedelta(hours=3)))
    assert len(plans(world)) == 2


def test_the_rebuild_command_with_cash_obeys_a_tick_after_the_sync(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    ready(world)
    run(world)
    (built,) = plans(world)
    tick(world, built.id, 40, at=NOW + timedelta(hours=1))

    at = FakeClock(NOW + timedelta(hours=2))
    assert rebuild_plan(Settings(), clock=at, cash=D(CASH)) == 1

    assert "Stock 40 Limited was ticked at 23 Nov 2026 11:00 IST" in capsys.readouterr().out
    assert len(plans(world)) == 1
    assert rebuild_plan(Settings(), clock=FakeClock(NOW + timedelta(hours=3))) == 0
    assert len(plans(world)) == 2


def test_a_second_rebuild_still_says_the_earlier_sales_are_left_out(world: World) -> None:
    ready(world)
    run(world)
    (first,) = plans(world)
    tick(world, first.id, 40)
    world.holds([(1, "50"), (30, "10")], on=date(2026, 11, 23))
    evening = datetime(2026, 11, 23, 17, 0, tzinfo=IST)
    second = rebuild(world, "1000", first.id, at=evening).json()["plan"]
    assert second["earlier_sales_done"] is True

    answer = rebuild(world, "2000", second["id"], at=evening + timedelta(minutes=5))

    assert answer.status_code == 200, answer.text
    assert answer.json()["plan"]["earlier_sales_done"] is True


def test_the_portfolio_says_when_groww_last_synced(world: World) -> None:
    world.stocks(40)
    october(world)
    assert today(world)["portfolio"]["groww_synced_at"] is None

    world.holds(HOLDINGS)

    assert today(world)["portfolio"]["groww_synced_at"] == "2026-11-21T16:30:00+05:30"
    run(world)
    assert today(world)["portfolio"]["groww_synced_at"] == "2026-11-21T16:30:00+05:30"
