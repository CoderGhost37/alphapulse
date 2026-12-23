"""Today's stored calls: the `daily_calls` job that builds a day once, what it waits for, the
money freed by sales carried to the next day, and each call's progress read from Groww.

The market is `trendcalm_seed`'s: 40 stocks with sessions to Friday 30 May 2025. The trade
date is Monday 2 Jun 2025, so the calls use Friday's closes.
"""

from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest
from conftest import FakeClock
from ledger_seed import listed_action
from picks_seed import groww
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session
from trendcalm_seed import SIGNAL, closes, market, sessions, weekdays

from alphapulse.clock import IST
from alphapulse.daily import rule, store
from alphapulse.daily.rule import Buy, CallState, LimitOrder, MarketOrder, NoCall, NoCallWhy, Sell
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.models import DailyDay, HoldingSnapshot, Instrument, PriceBar, ProviderStatus
from alphapulse.models.enums import AssetClass, JobStatus, ListedAction, Provider, Timeframe
from alphapulse.picks.charges import Side, charges

MONDAY = date(2025, 6, 2)
TUESDAY = date(2025, 6, 3)
SHARES = "10"


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), IST)


@pytest.fixture
def ids(clean_ops: Engine) -> dict[int, int]:
    with Session(clean_ops) as session:
        found = market(session)
        session.commit()
    return found


def sync(engine: Engine, when: datetime, holdings: dict[int, str]) -> None:
    """Groww's sync at `when` lists `holdings`, shares by instrument id. A later sync on the
    same day replaces the earlier one.
    """
    with Session(engine) as session:
        session.execute(delete(HoldingSnapshot).where(HoldingSnapshot.as_of == when.date()))
        groww(session, when.date(), [(i, q, None) for i, q in holdings.items()])
        status = session.get_one(ProviderStatus, Provider.GROWW)
        status.synced_at = when
        session.commit()


def run(engine: Engine, when: datetime) -> int:
    result = Runner(engine, clock=FakeClock(when)).run_now(JOBS["daily_calls"])
    assert result.status is JobStatus.SUCCEEDED, result.error
    assert result.rows_changed is not None
    return result.rows_changed


def read(engine: Engine, when: datetime) -> store.Today:
    with Session(engine) as session:
        return store.today(session, when)


def days(engine: Engine) -> list[DailyDay]:
    with Session(engine) as session:
        return list(session.scalars(select(DailyDay).order_by(DailyDay.trade_date)))


def everything(ids: dict[int, int]) -> dict[int, str]:
    """The 20 least traded stocks: most are outside the pool of 24, so some are sold, and the
    others are there to buy.
    """
    return {i: SHARES for k, i in ids.items() if k <= 20}


def placed_sale(today: store.Today) -> Sell:
    assert today.stored is not None
    sales = [c for c in today.stored.day.calls if isinstance(c, Sell)]
    return next(c for c in sales if isinstance(c.order, MarketOrder))


def next_session(engine: Engine, ids: dict[int, int], day: date) -> None:
    with Session(engine) as session:
        sessions(session, [day], ids)
        session.commit()


def test_the_job_builds_the_day_once_and_never_again(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))

    assert run(clean_ops, at(MONDAY, 9)) == 1
    first = days(clean_ops)
    sync(clean_ops, at(MONDAY, 12), {})
    assert run(clean_ops, at(MONDAY, 12, 10)) == 0

    (row,) = days(clean_ops)
    assert row.body == first[0].body
    assert (row.trade_date, row.prices_session) == (MONDAY, SIGNAL)
    assert row.freed_cash == 0
    today = read(clean_ops, at(MONDAY, 12, 30))
    assert today.waiting is None
    assert today.stored is not None
    calls = today.stored.day.calls
    assert any(isinstance(c, Sell) for c in calls)
    assert any(isinstance(c, Buy) for c in calls)
    # The first day has no money freed, so no buy is placed.
    assert not any(isinstance(c, Buy) and isinstance(c.order, LimitOrder) for c in calls)
    placed = [c for c in calls if isinstance(c, Sell) and isinstance(c.order, MarketOrder)]
    assert len(placed) == rule.MOST_SALES


def test_it_waits_for_groww_to_sync_today(clean_ops: Engine, ids: dict[int, int]) -> None:
    assert run(clean_ops, at(MONDAY, 9)) == 0
    assert read(clean_ops, at(MONDAY, 9)).waiting is store.DayWaiting.NO_GROWW_SYNC

    sync(clean_ops, at(SIGNAL, 16, 30), everything(ids))
    assert run(clean_ops, at(MONDAY, 9)) == 0
    today = read(clean_ops, at(MONDAY, 9))
    assert (today.stored, today.waiting) == (None, store.DayWaiting.GROWW_NOT_TODAY)

    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    assert read(clean_ops, at(MONDAY, 8, 55)).waiting is store.DayWaiting.NOT_BUILT
    assert run(clean_ops, at(MONDAY, 9)) == 1


def test_it_waits_for_the_previous_sessions_closes(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        found = market(session, last=date(2025, 5, 29))
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(found))

    assert run(clean_ops, at(MONDAY, 9)) == 0
    assert read(clean_ops, at(MONDAY, 9)).waiting is store.DayWaiting.NO_PRICES


def test_no_day_is_built_on_a_holiday_and_the_last_day_shows(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    saturday = date(2025, 6, 7)

    with Session(clean_ops) as session:
        assert store.build(session, at(saturday, 9)) is store.DayWaiting.NOT_TRADING_DAY
    today = read(clean_ops, at(saturday, 9))
    assert today.waiting is store.DayWaiting.NOT_TRADING_DAY
    assert today.stored is not None and today.stored.day.trade_date == MONDAY


def test_a_partial_fill_is_partly_done_and_the_rest_stays_a_sale(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9)))
    assert isinstance(sale.order, MarketOrder)
    left = everything(ids) | {sale.stock.instrument_id: "4"}

    sync(clean_ops, at(MONDAY, 16, 30), left)
    assert read(clean_ops, at(MONDAY, 17)).states[sale.stock.isin] is CallState.PARTLY

    next_session(clean_ops, ids, MONDAY)
    sync(clean_ops, at(TUESDAY, 8, 52), left)
    assert run(clean_ops, at(TUESDAY, 9)) == 1
    today = read(clean_ops, at(TUESDAY, 9))
    assert today.stored is not None
    again = next(c for c in today.stored.day.calls if c.stock.isin == sale.stock.isin)
    assert isinstance(again, Sell) and again.held == 4
    assert today.states[sale.stock.isin] is CallState.OPEN
    assert today.since is not None
    assert today.since.partly == (sale.stock,)
    assert today.since.done == ()


def test_day_two_carries_the_money_a_sale_freed(clean_ops: Engine, ids: dict[int, int]) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9)))
    assert isinstance(sale.order, MarketOrder)
    sold = everything(ids)
    del sold[sale.stock.instrument_id]

    sync(clean_ops, at(MONDAY, 16, 30), sold)
    assert read(clean_ops, at(MONDAY, 17)).states[sale.stock.isin] is CallState.DONE
    next_session(clean_ops, ids, MONDAY)
    sync(clean_ops, at(TUESDAY, 8, 52), sold)
    run(clean_ops, at(TUESDAY, 9))

    k = next(k for k, i in ids.items() if i == sale.stock.instrument_id)
    price = closes(k, weekdays(date(2023, 10, 2), MONDAY))[-1]
    amount = Decimal(SHARES) * price
    expected = amount - charges(Side.SELL, amount).total
    tuesday = days(clean_ops)[-1]
    assert tuesday.freed_cash == expected
    today = read(clean_ops, at(TUESDAY, 9))
    assert today.since is not None
    assert sale.stock in today.since.done
    assert today.stored is not None and today.stored.day.freed_cash == expected


def test_a_bonus_between_syncs_frees_no_money_and_marks_nothing_done(
    clean_ops: Engine, ids: dict[int, int], tmp_path: Path
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9)))
    with Session(clean_ops) as session:
        stock = session.get_one(Instrument, sale.stock.instrument_id)
        listed_action(session, tmp_path, stock, ListedAction.BONUS, TUESDAY, (1, 1))
        session.commit()
    doubled = everything(ids) | {sale.stock.instrument_id: "20"}

    next_session(clean_ops, ids, MONDAY)
    sync(clean_ops, at(TUESDAY, 8, 52), doubled)
    run(clean_ops, at(TUESDAY, 9))

    assert days(clean_ops)[-1].freed_cash == 0
    today = read(clean_ops, at(TUESDAY, 9))
    assert today.since is not None and sale.stock not in today.since.done
    assert today.stored is not None
    call = next(c for c in today.stored.day.calls if c.stock.isin == sale.stock.isin)
    assert isinstance(call, NoCall) and call.why is NoCallWhy.CORPORATE_ACTION


def test_gold_and_silver_are_a_hedge_with_no_call(clean_ops: Engine, ids: dict[int, int]) -> None:
    with Session(clean_ops) as session:
        gold = Instrument(
            isin="INF204KB17I5", symbol="GOLDBEES", name="Gold BeES", asset_class=AssetClass.GOLD
        )
        session.add(gold)
        session.flush()
        session.add(
            PriceBar(
                instrument_id=gold.id,
                timeframe=Timeframe.DAY,
                starts_at=at(SIGNAL, 0),
                open=Decimal("60.5"),
                high=Decimal("60.5"),
                low=Decimal("60.5"),
                close=Decimal("60.5"),
                volume=1,
            )
        )
        session.commit()
        gold_id = gold.id
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids) | {gold_id: "100"})
    run(clean_ops, at(MONDAY, 9))

    today = read(clean_ops, at(MONDAY, 9))
    assert today.stored is not None
    (hedge,) = today.stored.body.hedge
    assert (hedge.symbol, hedge.quantity) == ("GOLDBEES", Decimal(100))
    assert hedge.close is not None and hedge.close.price == Decimal("60.5")
    assert all(c.stock.symbol != "GOLDBEES" for c in today.stored.day.calls)


def test_a_held_stock_with_under_a_year_of_closes_is_unranked_not_sold(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    # 230 sessions: enough for a 200-day average, too few for the board to rank it.
    first = weekdays(date(2023, 10, 2), SIGNAL)[-230]
    with Session(clean_ops) as session:
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == ids[1], PriceBar.starts_at < at(first, 0)
            )
        )
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))

    today = read(clean_ops, at(MONDAY, 9))
    assert today.stored is not None
    call = next(c for c in today.stored.day.calls if c.stock.instrument_id == ids[1])
    assert isinstance(call, NoCall) and call.why is NoCallWhy.UNRANKED
