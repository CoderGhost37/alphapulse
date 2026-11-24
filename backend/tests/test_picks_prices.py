"""Telling him at once when a fund pick trades at a good price: which alerts are due, from
literals, then the alerts the `picks_prices` job stores from Redis and sends to Telegram.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
from picks_seed import bar, isin, month, row, standard_rows
from redis import Redis
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_picks_api import NOW, World, october
from test_picks_method import MONTH, closes, held, universe
from test_suggestions import CHAT_ID, TELEGRAM_TOKEN, FakeTelegram

from alphapulse.clock import IST
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.live import (
    Connecting,
    FeedStatus,
    Live,
    LiveReader,
    LiveWriter,
    Phase,
    Quote,
    Symbol,
)
from alphapulse.market_calendar import Calendar
from alphapulse.models import Suggestion
from alphapulse.models.enums import JobStatus, SuggestionKind, SuggestionState
from alphapulse.picks.message import PicksGoodPrice, price_key
from alphapulse.picks.method import Advice, Held, advise, consensus
from alphapulse.picks.prices import due
from alphapulse.picks.read import MonthRange
from alphapulse.settings import Settings
from alphapulse.suggestions.build import build, price_alerts
from alphapulse.suggestions.channels import deliver, telegram_text

D = Decimal
OCTOBER = date(2026, 10, 1)
RANGES = {i: MonthRange(D(80), D(120)) for i in range(1, 41)}


def advice(holdings: list[Held] | None = None) -> Advice:
    """Every pick a buy of 4 shares at 100, paid for by selling 100 shares of stock 90."""
    return advise(consensus(MONTH, universe()), holdings or [held(90, 100, "100")], closes("100"))


def quote(price: str, at: datetime) -> Quote:
    return Quote(price=D(price), previous_close=None, traded_at=at, quantity=1)


def alerts(
    quotes: dict[int, Quote],
    *,
    now: datetime = NOW,
    sent: frozenset[str] = frozenset(),
    holdings: list[Held] | None = None,
) -> list[PicksGoodPrice]:
    return due(
        OCTOBER,
        advice(holdings),
        RANGES,
        {Symbol("isin", isin(i)): q for i, q in quotes.items()},
        Calendar.of(),
        now,
        sent,
    )


def test_a_fresh_trade_at_the_month_low_is_a_good_price_sized_by_todays_advice() -> None:
    (found,) = alerts({1: quote("80", NOW - timedelta(seconds=5)), 2: quote("80.05", NOW)})

    assert isinstance(found, PicksGoodPrice)
    assert (found.isin, found.action, found.shares, found.amount) == (isin(1), "buy", 4, D(320))
    assert (found.price, found.month_low, found.traded_at) == (
        D(80),
        D(80),
        NOW - timedelta(seconds=5),
    )


@pytest.mark.parametrize(
    ("now", "traded_at"),
    [
        (NOW, NOW - timedelta(seconds=91)),
        (datetime(2026, 11, 23, 9, 10, tzinfo=IST), datetime(2026, 11, 23, 9, 9, 58, tzinfo=IST)),
        (datetime(2026, 11, 24, 9, 0, tzinfo=IST), datetime(2026, 11, 23, 15, 29, tzinfo=IST)),
        (datetime(2026, 11, 21, 10, 0, tzinfo=IST), datetime(2026, 11, 21, 9, 59, tzinfo=IST)),
    ],
    ids=["stale", "before_the_open", "yesterdays_close", "saturday"],
)
def test_only_a_fresh_trade_in_todays_session_counts(now: datetime, traded_at: datetime) -> None:
    assert alerts({1: quote("70", traded_at)}, now=now) == []


def test_a_pick_he_now_holds_within_its_band_alerts_nothing() -> None:
    holdings = [held(90, 100, "100"), held(1, 4, "100")]

    assert alerts({1: quote("70", NOW)}, holdings=holdings) == []


def test_a_trade_above_the_month_low_alerts_nothing_however_high_it_is() -> None:
    found = alerts({2: quote("119.50", NOW), 3: quote("80.01", NOW), 4: quote("150", NOW)})

    assert found == []


def test_a_good_price_fires_once_per_stock_and_fund_month() -> None:
    sent = frozenset({price_key(OCTOBER, isin(2))})

    assert alerts({2: quote("79", NOW)}, sent=sent) == []
    assert [a.isin for a in alerts({2: quote("79", NOW), 3: quote("79", NOW)}, sent=sent)] == [
        isin(3)
    ]


@pytest.fixture
def world(clean_ops: Engine, tmp_path: Path) -> World:
    return World(clean_ops, tmp_path)


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def telegram_on(tmp_path: Path) -> Settings:
    path = tmp_path / "telegram_bot_token"
    path.write_text(f"{TELEGRAM_TOKEN}\n")
    return Settings(telegram_bot_token_file=path, telegram_chat_id=str(CHAT_ID))


def ready(world: World) -> None:
    """October's 40 stocks, each traded between 80 and 120 in October and last closed at 100,
    and Groww holding 100 shares of stock 40, so each of the 25 picks is a buy of 4 shares.
    """
    world.stocks(40)
    october(world)
    world.holds([(40, "100")], on=NOW.date())


def feed(redis: Redis, quotes: dict[int, tuple[str, datetime]], phase: Phase | None) -> None:
    writer = LiveWriter(redis)
    if phase is not None:
        writer.write_status(
            FeedStatus(
                phase=phase,
                since=NOW,
                written_at=NOW,
                indices=1,
                held=1,
                watched=0,
                left_out=0,
                nse=None,
                last_frame_at=NOW,
                quotes_last_minute=10,
                reconnects=0,
            )
        )
    writer.write_quotes(
        {Symbol("isin", isin(i)): quote(price, at) for i, (price, at) in quotes.items()},
        snapshot=False,
    )


def check(world: World, redis: Redis, at: datetime = NOW) -> int:
    with Session(world.engine) as session:
        added = price_alerts(session, LiveReader(redis), at)
        session.commit()
        return added


def sent_texts(world: World, settings: Settings, telegram: FakeTelegram) -> list[str]:
    with Session(world.engine) as session:
        deliver(session, settings, NOW, transport=httpx2.MockTransport(telegram))
    return telegram.texts


def price_suggestions(world: World) -> list[Suggestion]:
    with Session(world.engine) as session:
        return list(
            session.scalars(
                select(Suggestion)
                .where(
                    Suggestion.kind == SuggestionKind.FUND_PICKS,
                    Suggestion.key.startswith("picks_price:"),
                )
                .order_by(Suggestion.id)
            )
        )


GOOD_PRICE = (
    "Good price: Stock 1 Limited\n"
    "Now ₹80.00, at or below ₹80.00, the lowest price it traded at in October, the month funds "
    "disclosed.\n"
    "If you have not bought it yet, it is on your buy list: about ₹320 (4 shares).\n"
    "Buys on the list are at the market, so this is a reminder, not a price to wait for.\n"
    "You place the order yourself. Open Today in AlphaPulse for why."
)


def test_a_fresh_trade_at_the_month_low_sends_one_good_price_message_once(
    world: World, redis: Redis, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    ready(world)
    feed(redis, {1: ("80", NOW - timedelta(seconds=3)), 2: ("81", NOW)}, Live())

    assert check(world, redis) == 1
    assert sent_texts(world, telegram_on, telegram) == [GOOD_PRICE]

    assert check(world, redis, NOW + timedelta(minutes=1)) == 0
    feed(redis, {1: ("79", NOW + timedelta(minutes=3))}, Live())
    assert check(world, redis, NOW + timedelta(minutes=3)) == 0
    assert sent_texts(world, telegram_on, telegram) == [GOOD_PRICE]
    (found,) = price_suggestions(world)
    assert found.key == f"picks_price:2026-10:good_price:{isin(1)}"
    with world.client() as client:
        inbox = client.get("/api/suggestions").json()["suggestions"]
    (shown,) = [s for s in inbox if s["picks"] and s["picks"]["message"] == "good_price"]
    assert (shown["headline"], shown["picks"]["month_low"], shown["picks"]["shares"]) == (
        "Good price: Stock 1 Limited",
        "80.00000000",
        4,
    )


def test_a_trade_from_the_minute_before_still_counts() -> None:
    assert len(alerts({1: quote("80", NOW - timedelta(seconds=75))})) == 1


def test_nothing_is_said_on_holdings_groww_has_not_confirmed_today(
    world: World, redis: Redis
) -> None:
    world.stocks(40)
    october(world)
    world.holds([(40, "100")], on=NOW.date() - timedelta(days=1))
    feed(redis, {1: ("80", NOW - timedelta(seconds=3))}, Live())

    assert check(world, redis) == 0


def test_a_price_alert_telegram_did_not_take_in_time_is_not_sent_late(
    world: World, redis: Redis, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    ready(world)
    feed(redis, {1: ("80", NOW - timedelta(seconds=3))}, Live())
    assert check(world, redis) == 1

    with Session(world.engine) as session:
        deliver(
            session,
            telegram_on,
            NOW + timedelta(minutes=11),
            transport=httpx2.MockTransport(telegram),
        )

    assert telegram.texts == []
    assert [s.state for s in price_suggestions(world)] == [SuggestionState.OPEN]


@pytest.mark.parametrize("phase", [None, Connecting()], ids=["no_feed", "connecting"])
def test_nothing_is_said_while_the_feed_is_not_live(
    world: World, redis: Redis, phase: Phase | None
) -> None:
    ready(world)
    feed(redis, {1: ("70", NOW)}, phase)

    assert check(world, redis) == 0
    assert price_suggestions(world) == []


def test_a_pick_far_above_the_month_high_brings_no_price_alert_after_the_digest(
    world: World, redis: Redis
) -> None:
    ready(world)
    with Session(world.engine) as session:
        bar(session, world.ids[2], date(2026, 11, 21), "130", "125", "131")
        build(session, NOW, JOBS)
        session.commit()
    feed(redis, {2: ("119.50", NOW), 3: ("119.50", NOW)}, Live())

    assert check(world, redis) == 0
    assert price_suggestions(world) == []


def test_a_back_in_range_alert_stored_before_the_buy_limit_went_still_shows_in_the_inbox(
    world: World, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    with Session(world.engine) as session:
        session.add(
            Suggestion(
                kind=SuggestionKind.FUND_PICKS,
                key=f"picks_price:2026-10:back_in_range:{isin(2)}",
                headline="Back in range: Stock 2 Limited",
                action="You place the order yourself.",
                created_at=NOW - timedelta(minutes=11),
                state=SuggestionState.OPEN,
                state_changed_at=NOW - timedelta(minutes=11),
                detail={
                    "message": "back_in_range",
                    "month": "2026-10-01",
                    "isin": isin(2),
                    "name": "Stock 2 Limited",
                    "action": "buy",
                    "price": "119.50",
                    "traded_at": (NOW - timedelta(minutes=11)).isoformat(),
                    "shares": 3,
                    "amount": "358.50",
                    "month_high": "120.00",
                },
            )
        )
        session.commit()

    with world.client() as client:
        inbox = client.get("/api/suggestions").json()["suggestions"]

    (shown,) = [s for s in inbox if s["kind"] == "fund_picks"]
    assert (shown["headline"], shown["picks"]["message"], shown["picks"]["month_high"]) == (
        "Back in range: Stock 2 Limited",
        "back_in_range",
        "120.00",
    )
    assert sent_texts(world, telegram_on, telegram) == []


def test_a_new_digest_leaves_a_price_alert_open(world: World, redis: Redis) -> None:
    ready(world)
    with Session(world.engine) as session:
        build(session, NOW, JOBS)
        session.commit()
    feed(redis, {1: ("80", NOW)}, Live())
    check(world, redis)
    world.month(month("2026-10", standard_rows(40), previous="2026-09", read=331))

    with Session(world.engine) as session:
        build(session, NOW + timedelta(minutes=5), JOBS)
        session.commit()
        digests = session.scalars(
            select(Suggestion.state)
            .where(Suggestion.key.startswith("fund_picks:"))
            .order_by(Suggestion.id)
        ).all()

    assert digests == [SuggestionState.ACTED, SuggestionState.OPEN]
    (alert,) = price_suggestions(world)
    assert alert.state is SuggestionState.OPEN


def test_a_newer_month_stops_the_older_months_alerts(world: World, redis: Redis) -> None:
    ready(world)
    feed(redis, {1: ("80", NOW)}, Live())
    check(world, redis)
    rows = standard_rows(40)
    rows[0] = row(1, "1.0000")
    world.month(month("2026-11", rows, previous="2026-10"))
    later = NOW + timedelta(minutes=10)

    feed(redis, {1: ("70", later), 3: ("98", later)}, Live())
    assert check(world, redis, later) == 1

    assert [s.key for s in price_suggestions(world)] == [
        f"picks_price:2026-10:good_price:{isin(1)}",
        f"picks_price:2026-11:good_price:{isin(3)}",
    ]
    assert "in November, the month funds disclosed" in telegram_text(price_suggestions(world)[1])


def test_the_job_reads_the_live_feed_and_stores_the_alert(world: World, redis: Redis) -> None:
    ready(world)
    feed(redis, {1: ("80", NOW)}, Live())

    result = Runner(world.engine, clock=FakeClock(NOW, step=timedelta(0))).run_now(
        JOBS["picks_prices"]
    )

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1)
    assert [s.headline for s in price_suggestions(world)] == ["Good price: Stock 1 Limited"]
