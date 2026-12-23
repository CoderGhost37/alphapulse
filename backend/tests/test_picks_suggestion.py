"""The monthly fund picks suggestion, its Telegram message, and what else reaches Telegram."""

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from api_client import api_client
from conftest import FakeClock
from picks_seed import isin, month, row, standard_rows
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_picks_api import NOW, SYNC_DAY, World, october
from test_picks_message import STORED_BACK_IN_RANGE, STORED_GOOD_PRICE
from test_suggestions import CHAT_ID, TELEGRAM_TOKEN, FakeTelegram, fail, login, sent

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.jobs.registry import JOBS
from alphapulse.models import FundMonth, Notification, Suggestion
from alphapulse.models.enums import (
    LoginStatus,
    NotificationChannel,
    NotificationStatus,
    SuggestionKind,
    SuggestionState,
)
from alphapulse.picks.message import PICKS_ACTION
from alphapulse.settings import Settings
from alphapulse.suggestions.build import build
from alphapulse.suggestions.channels import WHERE, deliver


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def telegram_on(tmp_path: Path) -> Settings:
    path = tmp_path / "telegram_bot_token"
    path.write_text(f"{TELEGRAM_TOKEN}\n")
    return Settings(telegram_bot_token_file=path, telegram_chat_id=str(CHAT_ID))


@pytest.fixture
def world(clean_ops: Engine, tmp_path: Path) -> World:
    return World(clean_ops, tmp_path)


def built(world: World, at: datetime = NOW) -> int:
    with Session(world.engine) as session:
        added = build(session, at, JOBS)
        session.commit()
        return added


def picks(world: World) -> list[Suggestion]:
    with Session(world.engine) as session:
        return list(
            session.scalars(
                select(Suggestion)
                .where(Suggestion.kind == SuggestionKind.FUND_PICKS)
                .order_by(Suggestion.id)
            )
        )


def sha(world: World, of: date) -> str:
    with Session(world.engine) as session:
        found = session.get(FundMonth, of)
        assert found is not None
        return found.file_sha256


def messages(world: World, settings: Settings, telegram: FakeTelegram, at: datetime = NOW) -> int:
    with Session(world.engine) as session:
        return deliver(session, settings, at, transport=httpx2.MockTransport(telegram))


# A buy line as the digest stored it before 24 Nov 2026, while the month's high was a limit.
WAITED = {
    "action": "buy",
    "isin": isin(3),
    "name": "S3",
    "shares": "4.000000",
    "amount": "520.0000",
    "close": "130.00000000",
    "up_to": "120.00000000",
    "within": False,
}
STORED_DIGEST = {
    "message": "digest",
    "month": "2026-10-01",
    "file_sha256": "0123456789abcdef" * 4,
    "previous_month": "2026-09-01",
    "schemes_read": 330,
    "schemes_expected": 333,
    "entered": [],
    "left": [],
    "holdings_as_of": SYNC_DAY.isoformat(),
    "counts": {"sell": 0, "trim": 0, "buy": 1, "add": 0, "hold": 0, "keep": 0},
    "lines": [WAITED],
}


def stored(session: Session, key: str, detail: dict[str, object], at: datetime) -> Suggestion:
    """A fund picks suggestion as an earlier build stored it."""
    headline = {
        "digest": "October 2026 fund picks are ready",
        "good_price": f"Good price: {detail.get('name')}",
        "back_in_range": f"Back in range: {detail.get('name')}",
    }[str(detail["message"])]
    suggestion = Suggestion(
        kind=SuggestionKind.FUND_PICKS,
        key=key,
        headline=headline,
        action=PICKS_ACTION,
        created_at=at,
        state=SuggestionState.OPEN,
        state_changed_at=at,
        detail=detail,
    )
    session.add(suggestion)
    session.flush()
    return suggestion


def inbox_picks(world: World) -> list[dict[str, Any]]:
    app = create_app(Settings(raw_data_dir=world.store), clock=FakeClock(NOW, timedelta(0)))
    with api_client(app) as client:
        body = client.get("/api/suggestions").json()
    return [s for s in body["suggestions"] if s["kind"] == "fund_picks"]


def ready(world: World) -> None:
    """October's 40 stocks, with stock 30 new at the top and 25 pushed off, and Groww holding
    stock 25 (now kept) and 100 shares of stock 40 (now sold).
    """
    world.stocks(40)
    rows = standard_rows(40)
    rows[29] = row(30, "995.0000", schemes=20, changes=(10, 5, 0, 0))
    world.month(month("2026-10", rows, previous="2026-09"))
    world.holds([(25, "10"), (40, "100")])


def test_an_ingested_month_brings_one_fund_picks_suggestion(world: World) -> None:
    ready(world)

    built(world)

    (found,) = picks(world)
    assert found.key == f"fund_picks:2026-10:{sha(world, date(2026, 10, 1))[:12]}:v3"
    assert (found.headline, found.action, found.state) == (
        "October 2026 fund picks are ready",
        PICKS_ACTION,
        SuggestionState.OPEN,
    )


def test_building_again_adds_nothing(world: World) -> None:
    ready(world)
    built(world)

    assert built(world, NOW + timedelta(minutes=5)) == 0
    assert len(picks(world)) == 1


def test_a_corrected_file_closes_the_old_suggestion_and_brings_one_new_one(world: World) -> None:
    ready(world)
    built(world)
    world.month(month("2026-10", standard_rows(40), previous="2026-09", read=331))

    assert built(world, NOW + timedelta(minutes=5)) == 1

    old, new = picks(world)
    assert (old.state, old.note) == (SuggestionState.ACTED, "A newer digest replaced this one.")
    assert new.state is SuggestionState.OPEN
    assert new.key == f"fund_picks:2026-10:{sha(world, date(2026, 10, 1))[:12]}:v3"


def test_a_digest_sent_in_the_old_words_is_sent_once_more_in_the_new_ones(
    world: World, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    ready(world)
    old_key = f"fund_picks:2026-10:{sha(world, date(2026, 10, 1))[:12]}"
    sent_at = NOW - timedelta(hours=20)
    with Session(world.engine) as session:
        old = stored(session, old_key, STORED_DIGEST, sent_at)
        session.add(
            Notification(
                suggestion_id=old.id,
                channel=NotificationChannel.TELEGRAM,
                status=NotificationStatus.DELIVERED,
                attempted_at=sent_at,
                delivered_at=sent_at,
            )
        )
        session.commit()

    built(world)
    built(world, NOW + timedelta(minutes=5))
    assert messages(world, telegram_on, telegram) == 1

    old, new = picks(world)
    assert (old.key, old.state, old.note) == (
        old_key,
        SuggestionState.ACTED,
        "A newer digest replaced this one.",
    )
    assert (new.key, new.state) == (f"{old_key}:v3", SuggestionState.OPEN)
    (text,) = telegram.texts
    assert text.startswith("October 2026 fund picks are ready")
    assert "- S30 at the market, about ₹400 (4 shares)." in text.split("\n")


def test_a_new_month_closes_last_months_suggestion(world: World) -> None:
    ready(world)
    built(world)
    world.month(month("2026-11", standard_rows(40), previous="2026-10"))

    assert built(world, NOW + timedelta(minutes=5)) == 1

    old, new = picks(world)
    assert old.state is SuggestionState.ACTED
    assert (new.headline, new.state) == ("November 2026 fund picks are ready", SuggestionState.OPEN)


def test_the_digest_waits_for_a_groww_sync_of_the_last_three_days(world: World) -> None:
    world.stocks(40)
    october(world)
    stale = NOW.astimezone(IST).date() - timedelta(days=4)
    world.holds([(40, "100")], on=stale)

    built(world)
    assert picks(world) == []
    world.holds([(40, "100")], on=stale + timedelta(days=1))
    built(world)
    assert len(picks(world)) == 1


def test_the_telegram_message_names_coverage_changes_and_at_most_5_orders_of_each_kind(
    world: World, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    ready(world)
    built(world)

    assert messages(world, telegram_on, telegram) == 1

    (text,) = telegram.texts
    paragraphs = text.split("\n\n")
    assert paragraphs[:5] == [
        "October 2026 fund picks are ready",
        "330 of 333 fund schemes read, compared with September 2026.",
        "New on the list: S30\nOff the list: S25",
        f"For your stocks as Groww had them on {SYNC_DAY.day} Nov 2026:",
        "Sell\n- S40 at the market, about ₹10,000 (100 shares).",
    ]
    buys = paragraphs[5].split("\n")
    assert buys[:2] == ["Buy", "- S30 at the market, about ₹400 (4 shares)."]
    assert buys[1 + 5 :] == ["- and 20 more"]
    assert paragraphs[6:] == [
        "1 holding needs no change.",
        PICKS_ACTION,
        "Open Fund picks in AlphaPulse for why.",
    ]


def test_the_message_without_a_groww_snapshot_says_holdings_are_not_synced(
    world: World, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    world.stocks(40)
    october(world)
    built(world)

    messages(world, telegram_on, telegram)

    (text,) = telegram.texts
    assert "Groww holdings are not synced yet, so there are no share counts." in text.split("\n\n")
    assert "- " not in text


def test_the_inbox_shows_the_digest_as_it_was_built(world: World) -> None:
    ready(world)
    built(world)
    (found,) = inbox_picks(world)
    assert found["health"] is None
    digest = found["picks"]
    assert (digest["message"], digest["file_sha256"]) == ("digest", sha(world, date(2026, 10, 1)))
    assert (digest["month"], digest["previous_month"], digest["holdings_as_of"]) == (
        "2026-10-01",
        "2026-09-01",
        SYNC_DAY.isoformat(),
    )
    assert (digest["entered"], digest["left"]) == (["S30"], ["S25"])
    assert digest["counts"] == {"sell": 1, "trim": 0, "buy": 25, "add": 0, "hold": 0, "keep": 1}
    assert digest["lines"][0] == {
        "action": "sell",
        "isin": isin(40),
        "name": "S40",
        "shares": "100.000000",
        "amount": "10000.0000",
        "close": "100.00000000",
    }
    assert len(digest["lines"]) == 26


def test_a_digest_stored_while_the_month_high_was_a_limit_still_shows_in_the_inbox(
    world: World,
) -> None:
    with Session(world.engine) as session:
        stored(session, "fund_picks:2026-10:0123456789ab", STORED_DIGEST, NOW)
        session.commit()

    (found,) = inbox_picks(world)
    assert found["headline"] == "October 2026 fund picks are ready"
    assert found["picks"]["lines"] == [
        {k: v for k, v in WAITED.items() if k not in ("up_to", "within")}
    ]


@pytest.mark.parametrize(
    ("detail", "headline"),
    [
        (STORED_GOOD_PRICE, "Good price: State Bank of India"),
        (STORED_BACK_IN_RANGE, "Back in range: Eternal"),
    ],
)
def test_a_price_alert_stored_before_they_were_dropped_shows_in_the_inbox_and_is_never_sent(
    world: World,
    telegram: FakeTelegram,
    telegram_on: Settings,
    detail: dict[str, object],
    headline: str,
) -> None:
    with Session(world.engine) as session:
        stored(session, f"picks_price:2026-10:{detail['message']}:{detail['isin']}", detail, NOW)
        session.commit()

    assert messages(world, telegram_on, telegram) == 0

    (found,) = inbox_picks(world)
    assert (found["headline"], found["picks"]["message"]) == (headline, detail["message"])


def test_telegram_gets_fund_picks_login_expiry_amc_files_and_failures_of_jobs_that_block_picks(
    world: World, telegram: FakeTelegram, telegram_on: Settings, tmp_path: Path
) -> None:
    ready(world)
    amcs = tmp_path / "amcs"
    (amcs / "raw" / "alpha" / "2026-09").mkdir(parents=True)
    (amcs / "raw" / "alpha" / "2026-09" / "portfolio.xlsx").write_bytes(b"x")
    (amcs / "raw" / "beta" / "2026-10").mkdir(parents=True)
    (amcs / "raw" / "beta" / "2026-10" / "portfolio.xlsx").write_bytes(b"x")
    with Session(world.engine) as session:
        for job in ("groww_holdings", "daily_bars", "upstox_token_check", "fund_holdings"):
            fail(session, job, NOW)
        login(session, LoginStatus.EXPIRING, NOW + timedelta(days=3, hours=1))
        build(session, NOW, JOBS, amc_store=amcs)
        session.commit()

    assert messages(world, telegram_on, telegram) == 7

    headlines = [text.split("\n\n")[0] for text in telegram.texts]
    assert set(headlines) == {
        "The groww_holdings job failed",
        "The daily_bars job failed",
        "The upstox_token_check job failed",
        "The fund_holdings job failed",
        "The Upstox token expires within 3 days",
        "October 2026 portfolio files are missing for 1 AMC",
        "October 2026 fund picks are ready",
    }
    assert all(text.endswith(WHERE) for text in telegram.texts if "fund picks" not in text)


def test_other_reminders_stay_in_the_inbox_and_are_never_sent(
    world: World, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    with Session(world.engine) as session:
        fail(session, "macro_fred", NOW)
        fail(session, "rules", NOW)
        build(session, NOW, JOBS)
        session.commit()

    assert messages(world, telegram_on, telegram) == 0
    with Session(world.engine) as session:
        assert len(session.scalars(select(Suggestion)).all()) == 2
        assert sent(session, NotificationChannel.TELEGRAM) == []
        assert len(session.scalars(select(Notification)).all()) == 2


def test_an_unsent_reminder_does_not_use_up_the_telegram_batch(
    world: World, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    quiet = [name for name, job in sorted(JOBS.items()) if not job.blocks_picks][:15]
    with Session(world.engine) as session:
        for job in quiet:
            fail(session, job, NOW)
        session.commit()
    ready(world)
    built(world)

    assert messages(world, telegram_on, telegram) == 1
    assert telegram.texts[0].startswith("October 2026 fund picks are ready")


def test_a_suggestion_another_process_is_sending_is_not_sent_again(
    world: World, telegram: FakeTelegram, telegram_on: Settings
) -> None:
    ready(world)
    built(world)

    with Session(world.engine) as sending:
        (found,) = sending.scalars(
            select(Suggestion).where(Suggestion.kind == SuggestionKind.FUND_PICKS).with_for_update()
        ).all()
        assert messages(world, telegram_on, telegram) == 0
        sending.add(
            Notification(
                suggestion_id=found.id,
                channel=NotificationChannel.TELEGRAM,
                status=NotificationStatus.DELIVERED,
                attempted_at=NOW,
                delivered_at=NOW,
            )
        )
        sending.commit()

    assert messages(world, telegram_on, telegram) == 0
    assert telegram.texts == []
