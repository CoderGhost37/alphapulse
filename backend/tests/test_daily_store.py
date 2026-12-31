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
from sqlalchemy import Engine, delete, func, insert, select, update
from sqlalchemy.orm import Session
from trendcalm_seed import SIGNAL, closes, market, sessions, weekdays

from alphapulse.clock import IST
from alphapulse.commands import build_today
from alphapulse.daily import rule, store
from alphapulse.daily.rule import (
    Buy,
    CallState,
    LimitOrder,
    MarketOrder,
    NoCall,
    NoCallWhy,
    Regime,
    Sell,
)
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.models import (
    CorporateAction,
    DailyDay,
    HoldingSnapshot,
    IndexBar,
    IndexMembership,
    Instrument,
    PriceBar,
    ProviderStatus,
)
from alphapulse.models.enums import (
    AssetClass,
    CorporateActionType,
    JobStatus,
    ListedAction,
    Provider,
    Source,
    Timeframe,
)
from alphapulse.picks.charges import Side, charges
from alphapulse.settings import Settings

MONDAY = date(2025, 6, 2)
TUESDAY = date(2025, 6, 3)
WEDNESDAY = date(2025, 6, 4)
SHARES = "10"


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), IST)


def nifty500(session: Session, step: int = 1) -> None:
    """The Nifty 500 on every weekday to the end of June 2025, rising by `step` a session, or
    falling when it is negative.
    """
    days = weekdays(date(2023, 10, 2), date(2025, 6, 30))
    raw = session.scalars(select(IndexBar.raw_artifact_id).limit(1)).one()
    session.execute(
        insert(IndexBar),
        [
            {
                "index_code": store.NIFTY500,
                "day": day,
                "open": Decimal(30_000 + step * n),
                "high": Decimal(30_000 + step * n),
                "low": Decimal(30_000 + step * n),
                "close": Decimal(30_000 + step * n),
                "volume": 0,
                "raw_artifact_id": raw,
            }
            for n, day in enumerate(days)
        ],
    )


@pytest.fixture
def ids(clean_ops: Engine) -> dict[int, int]:
    with Session(clean_ops) as session:
        found = market(session)
        nifty500(session)
        session.commit()
    return found


def sync(engine: Engine, when: datetime, holdings: dict[int, str]) -> None:
    """Groww's sync at `when` lists `holdings`, shares by instrument id. A later sync on the
    same day replaces the earlier one.
    """
    with Session(engine) as session:
        session.execute(delete(HoldingSnapshot).where(HoldingSnapshot.as_of == when.date()))
        groww(session, when.date(), [(i, q, None) for i, q in holdings.items()])
        session.execute(
            update(HoldingSnapshot)
            .where(HoldingSnapshot.as_of == when.date())
            .values(fetched_at=when)
        )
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


def close_of(ids: dict[int, int], instrument_id: int, day: date) -> Decimal:
    k = next(k for k, i in ids.items() if i == instrument_id)
    return closes(k, weekdays(date(2023, 10, 2), day))[-1]


def placed_sales(today: store.Today) -> list[Sell]:
    assert today.stored is not None
    sales = [c for c in today.stored.day.calls if isinstance(c, Sell)]
    return [c for c in sales if isinstance(c.order, MarketOrder)]


def placed_sale(today: store.Today) -> Sell:
    return placed_sales(today)[0]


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
    day = today.stored.day
    calls = day.calls
    assert day.rule_version == rule.RULE_VERSION
    sales = [c for c in calls if isinstance(c, Sell)]
    assert sales and all(isinstance(c.order, MarketOrder) for c in sales)
    # No money is freed on the first day, and buys are placed all the same.
    assert any(isinstance(c, Buy) and isinstance(c.order, LimitOrder) for c in calls)
    # The feed follows these, read straight from the stored body.
    with Session(clean_ops) as session:
        assert store.called_isins(session) == [c.stock.isin for c in calls]
    assert day.kept is not None and day.kept <= rule.SLOTS
    assert day.market is not None and rule.regime(day.market) in {Regime.GREEN, Regime.AMBER}
    assert day.market.breadth is not None
    # Each held stock in the pool has its place by traded value, for the drop-out alert.
    traded = today.stored.body.traded
    pool = today.stored.body.pool
    held = {c.stock.isin for c in calls if isinstance(c, Sell | rule.Hold)}
    assert traded and set(traded) <= held
    assert all(1 <= place <= pool for place in traded.values())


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
    assert read(clean_ops, at(MONDAY, 17)).progress[sale.stock.isin].state is CallState.PARTLY

    next_session(clean_ops, ids, MONDAY)
    sync(clean_ops, at(TUESDAY, 8, 52), left)
    assert run(clean_ops, at(TUESDAY, 9)) == 1
    today = read(clean_ops, at(TUESDAY, 9))
    assert today.stored is not None
    again = next(c for c in today.stored.day.calls if c.stock.isin == sale.stock.isin)
    assert isinstance(again, Sell) and again.held == 4
    assert today.progress[sale.stock.isin].state is CallState.OPEN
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
    assert read(clean_ops, at(MONDAY, 17)).progress[sale.stock.isin].state is CallState.DONE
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
    with Session(clean_ops) as session:
        assert store.called_isins(session)[-1] == "INF204KB17I5"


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


def test_a_held_stock_outside_the_universe_is_outside_only_with_a_full_clean_year(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    # Neither is in the Nifty 500 any more; the second has 230 sessions of bars.
    first = weekdays(date(2023, 10, 2), SIGNAL)[-230]
    with Session(clean_ops) as session:
        session.execute(
            delete(IndexMembership).where(IndexMembership.instrument_id.in_([ids[1], ids[2]]))
        )
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == ids[2], PriceBar.starts_at < at(first, 0)
            )
        )
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))

    today = read(clean_ops, at(MONDAY, 9))
    assert today.stored is not None
    calls = {c.stock.instrument_id: c for c in today.stored.day.calls}
    full = calls[ids[1]]
    assert isinstance(full, Sell)
    assert full.facts.rank is None
    young = calls[ids[2]]
    assert isinstance(young, NoCall) and young.why is NoCallWhy.UNRANKED


def test_a_stock_too_cheap_to_rank_with_a_clean_year_is_outside_the_pool(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    # Under the board's lowest price, with every session of a clean year.
    with Session(clean_ops) as session:
        session.execute(
            update(PriceBar)
            .where(PriceBar.instrument_id == ids[1])
            .values(
                open=func.round(PriceBar.open / 50, 2),
                high=func.round(PriceBar.high / 50, 2),
                low=func.round(PriceBar.low / 50, 2),
                close=func.round(PriceBar.close / 50, 2),
            )
        )
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))

    today = read(clean_ops, at(MONDAY, 9))
    assert today.stored is not None
    call = next(c for c in today.stored.day.calls if c.stock.instrument_id == ids[1])
    assert isinstance(call, Sell)
    assert call.facts.close < 5
    assert call.facts.rank is None


def test_a_sale_and_a_buy_back_with_no_build_between_both_count(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    first, second = [c.stock.instrument_id for c in placed_sales(read(clean_ops, at(MONDAY, 9)))][
        :2
    ]
    sold = {i: q for i, q in everything(ids).items() if i not in (first, second)}

    next_session(clean_ops, ids, MONDAY)
    sync(clean_ops, at(MONDAY, 16, 30), sold)
    # Tuesday: no build, and he buys the first back at Tuesday's close.
    next_session(clean_ops, ids, TUESDAY)
    sync(clean_ops, at(TUESDAY, 16, 30), sold | {first: SHARES})
    sync(clean_ops, at(WEDNESDAY, 8, 52), sold | {first: SHARES})
    assert run(clean_ops, at(WEDNESDAY, 9)) == 1

    balance = Decimal(0)
    for i in (first, second):
        amount = Decimal(SHARES) * close_of(ids, i, MONDAY)
        balance += amount - charges(Side.SELL, amount).total
    bought = Decimal(SHARES) * close_of(ids, first, TUESDAY)
    balance -= bought + charges(Side.BUY, bought).total
    (wednesday,) = (d for d in days(clean_ops) if d.trade_date == WEDNESDAY)
    assert wednesday.freed_cash == balance.quantize(Decimal("0.01"))


def test_a_bonus_leaves_out_only_its_own_step_of_the_replay(
    clean_ops: Engine, ids: dict[int, int], tmp_path: Path
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9))).stock.instrument_id
    bought = next(i for i in everything(ids) if i != sale)
    with Session(clean_ops) as session:
        stock = session.get_one(Instrument, bought)
        listed_action(session, tmp_path, stock, ListedAction.BONUS, WEDNESDAY, (1, 1))
        session.commit()
    # Monday he sells the sale and buys one more share of another stock; Wednesday that
    # stock's bonus doubles its count. No day is built on Tuesday.
    after_monday = {i: q for i, q in everything(ids).items() if i != sale} | {bought: "11"}
    next_session(clean_ops, ids, MONDAY)
    sync(clean_ops, at(MONDAY, 16, 30), after_monday)
    next_session(clean_ops, ids, TUESDAY)
    sync(clean_ops, at(TUESDAY, 8, 52), after_monday)
    sync(clean_ops, at(WEDNESDAY, 8, 52), after_monday | {bought: "22"})
    assert run(clean_ops, at(WEDNESDAY, 9)) == 1

    sold = Decimal(SHARES) * close_of(ids, sale, MONDAY)
    cost = close_of(ids, bought, MONDAY)
    balance = sold - charges(Side.SELL, sold).total - cost - charges(Side.BUY, cost).total
    (wednesday,) = (d for d in days(clean_ops) if d.trade_date == WEDNESDAY)
    assert wednesday.freed_cash == balance.quantize(Decimal("0.01"))


def test_a_purchase_the_day_after_a_split_still_spends(
    clean_ops: Engine, ids: dict[int, int], tmp_path: Path
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9))).stock.instrument_id
    split = next(i for i in everything(ids) if i != sale)
    with Session(clean_ops) as session:
        stock = session.get_one(Instrument, split)
        listed_action(session, tmp_path, stock, ListedAction.SPLIT, MONDAY, (1, 2))
        session.commit()
    # Monday he sells the sale and the split doubles the other's count; Tuesday he buys one
    # more share of it. No day is built on Tuesday.
    after_monday = {i: q for i, q in everything(ids).items() if i != sale} | {split: "20"}
    next_session(clean_ops, ids, MONDAY)
    sync(clean_ops, at(MONDAY, 16, 30), after_monday)
    next_session(clean_ops, ids, TUESDAY)
    sync(clean_ops, at(TUESDAY, 16, 30), after_monday | {split: "21"})
    sync(clean_ops, at(WEDNESDAY, 8, 52), after_monday | {split: "21"})
    assert run(clean_ops, at(WEDNESDAY, 9)) == 1

    sold = Decimal(SHARES) * close_of(ids, sale, MONDAY)
    cost = close_of(ids, split, TUESDAY)
    balance = sold - charges(Side.SELL, sold).total - cost - charges(Side.BUY, cost).total
    (wednesday,) = (d for d in days(clean_ops) if d.trade_date == WEDNESDAY)
    assert wednesday.freed_cash == balance.quantize(Decimal("0.01"))


@pytest.mark.parametrize("filed_under", ["old", "new"])
def test_a_split_that_reissues_the_isin_frees_no_money_and_completes_no_sale(
    clean_ops: Engine, ids: dict[int, int], tmp_path: Path, filed_under: str
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9)))
    old = sale.stock.instrument_id
    with Session(clean_ops) as session:
        before = session.get_one(Instrument, old)
        new = Instrument(
            isin="INE00099B019",
            symbol=before.symbol,
            name=before.name,
            asset_class=AssetClass.EQUITY,
        )
        session.add(new)
        session.flush()
        sessions(session, [MONDAY], {99: new.id}, index=False)
        filed = before if filed_under == "old" else new
        listed_action(session, tmp_path, filed, ListedAction.SPLIT, TUESDAY, (1, 2))
        new_id = new.id
        session.commit()
    # Monday he does not sell. Tuesday Groww shows the split as the stock's old ISIN gone and
    # twice its shares under the new one.
    after = {i: q for i, q in everything(ids).items() if i != old} | {new_id: "20"}
    next_session(clean_ops, ids, MONDAY)
    sync(clean_ops, at(TUESDAY, 8, 52), after)
    assert read(clean_ops, at(TUESDAY, 8, 53)).progress[sale.stock.isin].state is CallState.OPEN
    assert run(clean_ops, at(TUESDAY, 9)) == 1

    (tuesday,) = (d for d in days(clean_ops) if d.trade_date == TUESDAY)
    assert tuesday.freed_cash == 0
    since = read(clean_ops, at(TUESDAY, 9)).since
    assert since is not None
    assert sale.stock not in since.done
    assert sale.stock not in since.partly


def test_shares_of_a_demerged_company_free_no_money_and_get_no_call(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    child = ids[3]
    with Session(clean_ops) as session:
        session.add(
            CorporateAction(
                instrument_id=ids[30],
                type=CorporateActionType.DEMERGER,
                ex_date=date(2025, 5, 12),
                ratio_from=1,
                ratio_to=1,
                source=Source.MANUAL,
                child_instrument_id=child,
                cost_share_percent=Decimal(30),
            )
        )
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9)))
    assert sale.stock.instrument_id != child
    later = {i: q for i, q in everything(ids).items() if i != sale.stock.instrument_id}

    next_session(clean_ops, ids, MONDAY)
    # Groww credits the demerged shares on Monday.
    sync(clean_ops, at(MONDAY, 16, 30), later | {child: "30"})
    sync(clean_ops, at(TUESDAY, 8, 52), later | {child: "30"})
    run(clean_ops, at(TUESDAY, 9))

    amount = Decimal(SHARES) * close_of(ids, sale.stock.instrument_id, MONDAY)
    (tuesday,) = (d for d in days(clean_ops) if d.trade_date == TUESDAY)
    assert tuesday.freed_cash == amount - charges(Side.SELL, amount).total
    today = read(clean_ops, at(TUESDAY, 9))
    assert today.stored is not None
    call = next(c for c in today.stored.day.calls if c.stock.instrument_id == child)
    assert isinstance(call, NoCall) and call.why is NoCallWhy.CORPORATE_ACTION


def test_a_sync_that_left_a_holding_unsaved_marks_nothing_done(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9)))
    sold = {i: q for i, q in everything(ids).items() if i != sale.stock.instrument_id}
    sync(clean_ops, at(MONDAY, 16, 30), sold)
    assert read(clean_ops, at(MONDAY, 17)).progress[sale.stock.isin].state is CallState.DONE

    with Session(clean_ops) as session:
        session.get_one(ProviderStatus, Provider.GROWW).holdings = len(sold) + 5
        session.commit()
    assert read(clean_ops, at(MONDAY, 17)).progress[sale.stock.isin].state is CallState.OPEN


def test_a_sync_older_than_the_days_marks_nothing_done(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    sale = placed_sale(read(clean_ops, at(MONDAY, 9)))
    sold = {i: q for i, q in everything(ids).items() if i != sale.stock.instrument_id}
    sync(clean_ops, at(MONDAY, 8, 0), sold)
    assert read(clean_ops, at(MONDAY, 9)).progress[sale.stock.isin].state is CallState.OPEN


def test_after_the_close_and_its_grace_a_day_not_built_is_missed(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    assert read(clean_ops, at(MONDAY, 15, 35)).waiting is store.DayWaiting.NOT_BUILT
    assert read(clean_ops, at(MONDAY, 15, 36)).waiting is store.DayWaiting.MISSED
    saturday = date(2025, 6, 7)
    assert read(clean_ops, at(saturday, 16)).waiting is store.DayWaiting.NOT_TRADING_DAY


def test_nothing_is_built_once_the_session_has_closed(
    clean_ops: Engine, ids: dict[int, int]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    with Session(clean_ops) as session:
        assert store.build(session, at(MONDAY, 15, 36)) is store.DayWaiting.MISSED
    assert run(clean_ops, at(MONDAY, 15, 36)) == 0
    assert days(clean_ops) == []
    # The 15:30 run starts a little after the close and still builds.
    assert run(clean_ops, at(MONDAY, 15, 34)) == 1


def test_the_cli_builds_today_and_a_rerun_keeps_it(
    clean_ops: Engine, ids: dict[int, int], capsys: pytest.CaptureFixture[str]
) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    assert build_today(Settings(), clock=FakeClock(at(MONDAY, 9))) == 0
    (row,) = days(clean_ops)
    calls = len(row.body["day"]["calls"])
    assert capsys.readouterr().out == (
        f"Built {calls} calls for 02 Jun 2025 from the closes of 30 May 2025.\n"
    )
    assert build_today(Settings(), clock=FakeClock(at(MONDAY, 9, 5))) == 0
    assert "were already stored; they stay" in capsys.readouterr().out


def test_a_falling_nifty_500_stops_every_buy(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        found = market(session)
        nifty500(session, step=-5)
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(found))
    run(clean_ops, at(MONDAY, 9))

    today = read(clean_ops, at(MONDAY, 9))
    assert today.stored is not None
    day = today.stored.day
    assert rule.regime(day.market) is Regime.RED
    buys = [c for c in day.calls if isinstance(c, Buy)]
    assert buys and all(c.order is rule.BuyLater.MARKET_DOWN for c in buys)
    assert any(isinstance(c, Sell) and isinstance(c.order, MarketOrder) for c in day.calls)


def test_without_the_nifty_500_of_the_session_no_buy_is_made(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        found = market(session)
        session.commit()
    sync(clean_ops, at(MONDAY, 8, 52), everything(found))
    run(clean_ops, at(MONDAY, 9))

    today = read(clean_ops, at(MONDAY, 9))
    assert today.stored is not None
    day = today.stored.day
    assert rule.regime(day.market) is Regime.UNKNOWN
    buys = [c for c in day.calls if isinstance(c, Buy)]
    assert buys and all(c.order is rule.BuyLater.NO_MARKET for c in buys)


def test_a_day_stored_before_v2_still_reads(clean_ops: Engine, ids: dict[int, int]) -> None:
    sync(clean_ops, at(MONDAY, 8, 52), everything(ids))
    run(clean_ops, at(MONDAY, 9))
    (row,) = days(clean_ops)
    body = row.body
    day = body["day"]
    for key in ("market", "kept", "rule_version"):
        del day[key]
    for call in day["calls"]:
        if "facts" in call:
            call["facts"] |= {"momentum": 1, "score": "1.0"}
            del call["facts"]["atr"]
        if call["verb"] == "buy":
            del call["target"]
            call["order"] = "no_cash"
        if call["verb"] == "hold":
            del call["short"]
        if call.get("tax"):
            del call["tax"]["short"]
    sale = next(c for c in day["calls"] if c["verb"] == "sell")
    day["calls"].append(sale | {"verb": "trim", "keep": 1, "order": "paced"})
    with Session(clean_ops) as session:
        session.execute(update(DailyDay).values(body=body))
        session.commit()

    today = read(clean_ops, at(MONDAY, 10))
    assert today.stored is not None
    old = today.stored.day
    assert (old.rule_version, old.market, old.kept) == (1, None, None)
    assert any(isinstance(c, Buy) and c.order is rule.BuyLater.NO_CASH for c in old.calls)
    assert any(isinstance(c, rule.Trim) for c in old.calls)
