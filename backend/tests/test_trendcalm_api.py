"""The Trend 20 routes: 404 before a run, the open page that names no holding, and the
advice behind the portfolio lock with its budget checks. Each answers for the rule it is
asked for."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import listed_action
from picks_seed import groww
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session
from trendcalm_seed import fred, isin, market

from alphapulse import trendcalm_api
from alphapulse.api import create_app
from alphapulse.models import (
    Account,
    CorporateAction,
    HoldingSnapshot,
    Instrument,
    PriceBar,
    ProviderStatus,
    Transaction,
)
from alphapulse.models.enums import (
    CorporateActionType,
    ListedAction,
    Provider,
    Source,
    TransactionType,
)
from alphapulse.settings import Settings
from alphapulse.trendcalm import oil, rule, store
from alphapulse.trendcalm.research import FINDINGS

# The trade session of the review the seed makes due.
TRADE = datetime(2025, 6, 2, 9, 0, tzinfo=UTC)


def client_at(engine: Engine, at: datetime) -> TestClient:
    return api_client(create_app(Settings(), clock=FakeClock(at, step=timedelta(0))))


@pytest.fixture
def seeded(clean_ops: Engine) -> Iterator[dict[int, int]]:
    with Session(clean_ops) as session:
        ids = market(session)
        session.commit()
    store.take(clean_ops, TRADE, [rule.TREND20])
    yield ids


def advice(client: TestClient, budget: Any = "150000") -> Any:
    return client.post("/api/trendcalm/advice", json={"budget": budget})


def test_before_a_run_the_page_is_404(clean_ops: Engine) -> None:
    with client_at(clean_ops, TRADE) as client:
        response = client.get("/api/trendcalm")

    assert response.status_code == 404
    assert response.json() == {"detail": "The Trend 20 job has not stored a run yet."}


def test_the_page_shows_the_rule_the_latest_review_its_members_and_the_record(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE) as client:
        body = client.get("/api/trendcalm").json()

    assert body["review"]["trade_date"] == "2025-06-02"
    assert body["review"]["open"] is True
    assert body["next_review"] == {"signal_date": "2025-11-28", "trade_date": "2025-12-01"}
    assert len(body["members"]) == rule.SLOTS
    first = body["members"][0]
    assert first["name"].startswith("Stock ")
    assert first["price"]["close_date"] == "2025-05-30"
    assert sorted(m["rank"] for m in body["members"])[0] == 1
    assert not any(m["kept_young"] for m in body["members"])
    assert body["record"]["label"] == "recomputed history"
    assert body["record"]["chart"][0]["nifty"] == body["record"]["start_amount"]
    assert any("Nifty 500 today" in line for line in body["caveats"])
    assert len(body["rule_text"]) == 3
    assert body["restated"] is False


def test_the_page_does_not_change_with_his_holdings(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE) as client:
        before = client.get("/api/trendcalm").json()
        with Session(clean_ops) as session:
            groww(session, date(2025, 5, 30), [(seeded[1], "7", "100")])
            session.commit()
        after = client.get("/api/trendcalm").json()

    assert after == before


def test_in_the_thirty_days_a_member_he_lacks_is_sized_and_one_he_holds_is_a_fact(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE) as client:
        page = client.get("/api/trendcalm").json()
        held = page["members"][0]["isin"]
        number = int(held[3:8])
        with Session(clean_ops) as session:
            groww(session, date(2025, 5, 30), [(seeded[number], "7", "100")])
            session.commit()
        response = advice(client)

    assert response.status_code == 200
    body = response.json()
    assert (body["budget"], body["slot"], body["sizing"]) == ("150000.00", "7500.00", True)
    assert body["review_date"] == "2025-06-02"
    assert body["buys"][0]["reason"]["signal_date"] == "2025-05-30"
    assert body["window_ends"] == "2025-07-01"
    assert [(h["isin"], h["quantity"]) for h in body["held"]] == [(held, "7")]
    assert held not in {b["isin"] for b in body["buys"]}
    assert len(body["buys"]) == rule.SLOTS - 1
    sized = [b for b in body["buys"] if b["sizing"] == "shares"]
    assert sized
    for buy in sized:
        assert float(buy["amount"]) <= 7500
        assert float(buy["charges"]) > 0
    assert body["groww_synced_at"] is not None


def test_outside_the_thirty_days_nothing_is_sized(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE + timedelta(days=30)) as client:
        body = advice(client).json()

    assert body["sizing"] is False
    assert {b["sizing"] for b in body["buys"]} == {"not_sized"}
    assert body["next_review"] == "2025-12-01"


@pytest.mark.parametrize("budget", ["0", "0.00", "-5", "abc", "1234567890123", "1.234", 150000])
def test_the_budget_is_above_zero_with_at_most_twelve_whole_digits(
    clean_ops: Engine, seeded: dict[int, int], budget: Any
) -> None:
    with client_at(clean_ops, TRADE) as client:
        assert advice(client, budget).status_code == 422


def test_the_advice_needs_the_portfolio_unlock(clean_ops: Engine, seeded: dict[int, int]) -> None:
    lock_portfolio(clean_ops)
    with client_at(clean_ops, TRADE) as client:
        assert advice(client).status_code == 423
        assert client.get("/api/trendcalm").status_code == 200


def test_with_no_groww_sync_nothing_is_sized_and_it_says_why(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE) as client:
        body = advice(client).json()

    assert (body["sizing"], body["groww_waiting"], body["sizes_until"]) == (
        False,
        "no_groww_sync",
        None,
    )
    assert {b["sizing"] for b in body["buys"]} == {"not_sized"}


def test_a_stale_groww_sync_sizes_nothing_and_a_synced_empty_account_sizes_all(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        groww(session, date(2025, 5, 28), [])
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        stale = advice(client).json()
        with Session(clean_ops) as session:
            groww(session, date(2025, 5, 30), [])
            session.commit()
        synced = advice(client).json()

    assert (stale["sizing"], stale["groww_waiting"]) == (False, "stale_groww_sync")
    assert (synced["sizing"], synced["groww_waiting"]) == (True, None)
    # Groww's sync of Friday 30 May counts as fresh only to the next session, Monday 2 Jun.
    assert synced["sizes_until"] == "2025-06-02"
    assert synced["in_window"] is True
    assert len(synced["buys"]) == rule.SLOTS


def test_after_the_signal_the_advice_names_the_open_review_that_trades_next(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with client_at(clean_ops, datetime(2025, 5, 31, 6, 0, tzinfo=UTC)) as client:
        body = advice(client).json()

    assert body["upcoming_trade"] == "2025-06-02"
    assert body["sizing"] is False


def test_the_starting_points_leavers_are_never_listed(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        start = store.starting_point(session, rule.TREND20)
        latest = store.latest_review(session, rule.TREND20)
        assert start is not None and latest is not None
        named = {m["isin"] for m in latest.members["rows"]} | {
            x["isin"] for x in latest.leavers["rows"]
        }
        number = next(k for k in seeded if isin(k) not in named)
        start.leavers = {
            "rows": [
                {
                    "isin": isin(number),
                    "entered": "2024-06-03",
                    "entry_price": "100",
                    "why": "rank",
                    "rank": 60,
                    "keep_rank": 50,
                }
            ]
        }
        groww(session, date(2025, 5, 30), [(seeded[number], "2", "100")])
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        body = advice(client).json()
        page = client.get("/api/trendcalm").json()

    assert isin(number) not in {x["isin"] for x in body["left"]}
    assert page["first_published"] == {"published_on": "2025-06-02", "review_date": "2024-12-02"}
    assert page["waiting"] is None
    assert page["rule_version"] == page["review"]["rule_version"] == rule.RULE_VERSION


def test_with_no_review_the_advice_is_404(clean_ops: Engine) -> None:
    with client_at(clean_ops, TRADE) as client:
        response = advice(client)

    assert response.status_code == 404


def test_a_held_leaver_says_when_fund_picks_lists_it(
    clean_ops: Engine, seeded: dict[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    with Session(clean_ops) as session:
        gone = leave(session, seeded)
        start = store.starting_point(session, rule.TREND20)
        assert start is not None
        start.published_at = datetime(2024, 12, 2, 10, 0, tzinfo=UTC)
        session.commit()
    monkeypatch.setattr(trendcalm_api, "_fund_ranks", lambda _db: {gone: 12})
    with client_at(clean_ops, TRADE) as client:
        body = advice(client).json()

    assert [(x["isin"], x["quantity"], x["fund_rank"]) for x in body["left"]] == [(gone, "3", 12)]


def leave(session: Session, ids: dict[int, int]) -> str:
    """Make the first stock of the starting review a leaver of the latest one, and hold it."""
    start = store.starting_point(session, rule.TREND20)
    latest = store.latest_review(session, rule.TREND20)
    assert start is not None and latest is not None
    gone = start.members["rows"][0]
    latest.members = {
        **latest.members,
        "rows": [m for m in latest.members["rows"] if m["isin"] != gone["isin"]],
    }
    latest.leavers = {
        "rows": [
            {
                "isin": gone["isin"],
                "entered": gone["entered"],
                "entry_price": gone["entry_price"],
                "why": "rank",
                "rank": 63,
                "keep_rank": 50,
            }
        ]
    }
    groww(session, date(2025, 5, 30), [(ids[int(gone["isin"][3:8])], "3", "100")])
    return str(gone["isin"])


def test_a_leaver_is_his_to_sell_only_if_he_could_have_bought_it(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        gone = leave(session, seeded)
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        late = advice(client).json()
        with Session(clean_ops) as session:
            start = store.starting_point(session, rule.TREND20)
            assert start is not None
            start.published_at = datetime(2024, 12, 2, 10, 0, tzinfo=UTC)
            session.commit()
        on_time = advice(client).json()
        page = client.get("/api/trendcalm").json()

    assert gone not in {x["isin"] for x in late["left"]}
    assert [(x["isin"], x["pending"]) for x in on_time["left"]] == [(gone, False)]
    assert gone in {x["isin"] for x in page["leavers"]}


def test_a_leaver_of_a_review_still_to_trade_has_not_left_yet(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        gone = leave(session, seeded)
        start = store.starting_point(session, rule.TREND20)
        assert start is not None
        start.published_at = datetime(2024, 12, 2, 10, 0, tzinfo=UTC)
        session.commit()
    with client_at(clean_ops, datetime(2025, 5, 31, 6, 0, tzinfo=UTC)) as client:
        body = advice(client).json()

    assert [(x["isin"], x["left_on"], x["pending"]) for x in body["left"]] == [
        (gone, "2025-06-02", True)
    ]


def test_outside_the_window_the_advice_says_so_whatever_groww_says(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE + timedelta(days=45)) as client:
        body = advice(client).json()

    assert (body["in_window"], body["groww_waiting"]) == (False, "no_groww_sync")


def test_an_incomplete_groww_sync_sizes_nothing(clean_ops: Engine, seeded: dict[int, int]) -> None:
    with Session(clean_ops) as session:
        groww(session, date(2025, 5, 30), [(seeded[1], "2", "100")])
        status = session.get(ProviderStatus, Provider.GROWW)
        assert status is not None
        status.holdings = 2
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        body = advice(client).json()

    assert (body["sizing"], body["groww_waiting"]) == (False, "incomplete_groww_sync")


def test_a_member_with_no_recent_close_waits_for_its_price(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        latest = store.latest_review(session, rule.TREND20)
        assert latest is not None
        quiet = latest.members["rows"][0]["isin"]
        session.execute(
            delete(PriceBar).where(
                PriceBar.instrument_id == seeded[int(quiet[3:8])],
                PriceBar.starts_at >= datetime(2025, 5, 29, tzinfo=UTC) - timedelta(hours=6),
            )
        )
        groww(session, date(2025, 5, 30), [])
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        body = advice(client).json()

    rows = {b["isin"]: b for b in body["buys"]}
    assert (rows[quiet]["sizing"], rows[quiet]["shares"]) == ("stale_price", None)
    assert rows[quiet]["price"]["close_date"] == "2025-05-28"


def test_the_advice_names_a_review_waiting_for_prices(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        run = store.latest_run(session, rule.TREND20)
        assert run is not None
        run.record = {
            **run.record,
            "waiting": {
                "signal_date": "2025-11-28",
                "trade_date": "2025-12-01",
                "prices_of": "2025-11-28",
            },
        }
        session.commit()
    with client_at(clean_ops, datetime(2025, 12, 3, 6, 0, tzinfo=UTC)) as client:
        body = advice(client).json()

    assert body["waiting"] == {
        "signal_date": "2025-11-28",
        "trade_date": "2025-12-01",
        "prices_of": "2025-11-28",
    }


def test_a_fresh_groww_sync_sizes_nothing_from_closes_stalled_by_a_price_outage(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        groww(session, date(2025, 6, 5), [])
        session.commit()
    # Friday 6 Jun 2025, 10:00 IST: the bars stopped after 30 May, Groww synced on the 5th.
    with client_at(clean_ops, datetime(2025, 6, 6, 4, 30, tzinfo=UTC)) as client:
        body = advice(client).json()

    assert body["groww_waiting"] is None
    assert {b["sizing"] for b in body["buys"]} == {"stale_price"}


def test_on_a_trade_days_morning_the_previous_close_still_sizes(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        groww(session, date(2025, 5, 30), [])
        session.commit()
    # Monday 2 Jun 2025, 09:00 IST: Friday's closes are the latest there can be.
    with client_at(clean_ops, datetime(2025, 6, 2, 3, 30, tzinfo=UTC)) as client:
        body = advice(client).json()

    assert "shares" in {b["sizing"] for b in body["buys"]}


def bought(session: Session, stock: str, on: date, quantity: str, price: str) -> None:
    """A buy of `stock` in the Groww account, as an imported trade."""
    account = session.scalars(select(Account).where(Account.institution == "Groww")).one()
    instrument = session.scalars(select(Instrument).where(Instrument.isin == stock)).one()
    session.add(
        Transaction(
            account_id=account.id,
            instrument_id=instrument.id,
            type=TransactionType.BUY,
            trade_date=on,
            quantity=Decimal(quantity),
            price=Decimal(price),
            amount=Decimal(quantity) * Decimal(price),
            source=Source.MANUAL,
            source_ref=f"made-up-{stock}-{on.isoformat()}",
        )
    )
    session.flush()


def his_to_sell(session: Session, ids: dict[int, int]) -> str:
    gone = leave(session, ids)
    start = store.starting_point(session, rule.TREND20)
    assert start is not None
    start.published_at = datetime(2024, 12, 2, 10, 0, tzinfo=UTC)
    return gone


def test_a_held_leaver_is_read_from_his_own_buy_dates(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        gone = his_to_sell(session, seeded)
        # One share long-term already, two bought this year far below today's close.
        bought(session, gone, date(2024, 5, 2), "1", "1")
        bought(session, gone, date(2025, 2, 3), "2", "1")
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        body = advice(client).json()

    (line,) = body["left"]
    assert line["own"] == {
        "sell_now": "1",
        "waits": [{"quantity": "2", "bought": "2025-02-03", "long_term_from": "2026-02-04"}],
        "behind": "0",
    }


def test_a_held_leaver_whose_trades_do_not_match_groww_has_no_dates(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        gone = his_to_sell(session, seeded)
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        none = advice(client).json()
        with Session(clean_ops) as session:
            # Groww shows 3 shares and the imported trades hold 2.
            bought(session, gone, date(2025, 2, 3), "2", "1")
            session.commit()
        short = advice(client).json()

    assert [x["own"] for x in none["left"]] == [None]
    assert [x["own"] for x in short["left"]] == [None]


def test_a_held_leaver_with_a_split_waiting_has_no_dates(
    clean_ops: Engine, seeded: dict[int, int], tmp_path: Path
) -> None:
    with Session(clean_ops) as session:
        gone = his_to_sell(session, seeded)
        bought(session, gone, date(2025, 2, 3), "3", "1")
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        known = advice(client).json()
        with Session(clean_ops) as session:
            # A split listed and not yet confirmed: the closes after it and his lots before it
            # are on different bases.
            row = session.scalars(select(Instrument).where(Instrument.isin == gone)).one()
            listed_action(session, tmp_path, row, ListedAction.SPLIT, date(2025, 5, 20), (1, 2))
            session.commit()
        waiting = advice(client).json()

    assert [x["own"] is not None for x in known["left"]] == [True]
    assert [x["own"] for x in waiting["left"]] == [None]


def test_a_held_leaver_with_bonus_shares_has_no_dates(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        gone = his_to_sell(session, seeded)
        bought(session, gone, date(2025, 2, 3), "3", "1")
        row = session.scalars(select(Instrument).where(Instrument.isin == gone)).one()
        # A confirmed 1:1 bonus: 6 shares, which Groww shows too.
        session.add(
            CorporateAction(
                instrument_id=row.id,
                type=CorporateActionType.BONUS,
                ex_date=date(2025, 3, 3),
                ratio_from=1,
                ratio_to=1,
                confirmed_at=datetime(2025, 3, 4, tzinfo=UTC),
                source=Source.MANUAL,
            )
        )
        snapshot = session.scalars(
            select(HoldingSnapshot).where(HoldingSnapshot.instrument_id == row.id)
        ).one()
        snapshot.quantity = Decimal(6)
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        body = advice(client).json()

    assert [(x["quantity"], x["own"]) for x in body["left"]] == [("6", None)]


def test_a_held_leaver_is_not_read_from_his_lots_while_groww_is_stale(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        gone = his_to_sell(session, seeded)
        bought(session, gone, date(2025, 2, 3), "3", "1")
        session.commit()
    with client_at(clean_ops, TRADE + timedelta(days=3)) as client:
        body = advice(client).json()

    assert body["groww_waiting"] == "stale_groww_sync"
    assert [(x["isin"], x["own"]) for x in body["left"]] == [(gone, None)]


def test_a_held_leaver_bought_after_groww_synced_has_no_dates(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        gone = his_to_sell(session, seeded)
        bought(session, gone, date(2025, 2, 3), "3", "1")
        # Imported, but bought after the sync of 30 May that shows 3 shares.
        bought(session, gone, date(2025, 6, 2), "2", "1")
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        body = advice(client).json()

    assert [x["own"] for x in body["left"]] == [None]


@pytest.fixture
def both(clean_ops: Engine) -> Iterator[dict[int, int]]:
    """A market wide enough for the midcap rule's pool, with a run of each rule."""
    with Session(clean_ops) as session:
        ids = market(session, stocks=130)
        session.commit()
    store.take(clean_ops, TRADE, rule.RULES.values())
    yield ids


def members(engine: Engine, spec: rule.RuleSpec) -> list[str]:
    with Session(engine) as session:
        latest = store.latest_review(session, spec)
        assert latest is not None
        return [m["isin"] for m in latest.members["rows"]]


def test_the_page_answers_for_the_rule_it_is_asked_for(
    clean_ops: Engine, both: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE) as client:
        plain = client.get("/api/trendcalm").json()
        trend = client.get("/api/trendcalm", params={"rule": "trend20"}).json()
        midcap = client.get("/api/trendcalm", params={"rule": "midcap20"}).json()

    assert plain == trend
    assert (trend["rule"], trend["name"], trend["shared_with"]) == (
        "trend20",
        "Trend 20",
        "Midcap Trend 20",
    )
    # The seed has 130 eligible stocks: Trend 20 picks from 60% of them, the midcap rule
    # from those below the hundred most traded.
    assert trend["pool"] == {"words": "78 most traded", "above": None}
    assert trend["notes"] == {"pool": None, "members": None, "record": None, "fall": None}
    assert sorted(m["isin"] for m in trend["members"]) == sorted(members(clean_ops, rule.TREND20))

    assert (midcap["rule"], midcap["name"], midcap["shared_with"]) == (
        "midcap20",
        "Midcap Trend 20",
        "Trend 20",
    )
    assert midcap["pool"] == {"words": "101st to 130th most traded", "above": "100 most traded"}
    notes = FINDINGS["midcap20"].notes
    assert midcap["notes"] == {
        "pool": notes.pool,
        "members": notes.members,
        "record": notes.record,
        "fall": notes.fall,
    }
    assert None not in midcap["notes"].values()
    assert sorted(m["isin"] for m in midcap["members"]) == sorted(members(clean_ops, rule.MIDCAP20))
    assert midcap["rule_text"] == rule.rule_text(rule.MIDCAP20)
    assert any("since 2012" in line for line in midcap["caveats"])
    assert not any("since 2012" in line for line in trend["caveats"])
    assert midcap["record"] != trend["record"]


def test_a_key_that_names_no_rule_is_404(clean_ops: Engine, seeded: dict[int, int]) -> None:
    with client_at(clean_ops, TRADE) as client:
        page = client.get("/api/trendcalm", params={"rule": "smallcap"})
        sized = client.post("/api/trendcalm/advice", json={"budget": "150000", "rule": "smallcap"})

    assert (page.status_code, sized.status_code) == (404, 404)
    assert page.json() == sized.json() == {"detail": "No rule is named smallcap."}


def test_a_rule_with_no_run_is_404_while_the_other_answers(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE) as client:
        page = client.get("/api/trendcalm", params={"rule": "midcap20"})
        sized = client.post("/api/trendcalm/advice", json={"budget": "150000", "rule": "midcap20"})
        trend = client.get("/api/trendcalm")

    assert (page.status_code, sized.status_code, trend.status_code) == (404, 404, 200)
    assert page.json() == sized.json()
    assert page.json() == {"detail": "The Midcap Trend 20 job has not stored a run yet."}


def test_the_advice_is_for_the_rule_named_in_its_body(
    clean_ops: Engine, both: dict[int, int]
) -> None:
    with client_at(clean_ops, TRADE) as client:
        plain = advice(client).json()
        midcap = client.post(
            "/api/trendcalm/advice", json={"budget": "150000", "rule": "midcap20"}
        ).json()

    assert sorted(b["isin"] for b in plain["buys"]) == sorted(members(clean_ops, rule.TREND20))
    assert plain["pool"] == {"words": "78 most traded", "above": None}
    assert sorted(b["isin"] for b in midcap["buys"]) == sorted(members(clean_ops, rule.MIDCAP20))
    assert midcap["pool"] == {"words": "101st to 130th most traded", "above": "100 most traded"}
    assert (plain["shared"], midcap["shared"]) == ([], [])


def test_a_stock_both_rules_hold_is_named_on_each_page_and_in_each_advice(
    clean_ops: Engine, both: dict[int, int]
) -> None:
    held = members(clean_ops, rule.TREND20)[0]
    with Session(clean_ops) as session:
        latest = store.latest_review(session, rule.MIDCAP20)
        assert latest is not None
        first, *rest = latest.members["rows"]
        latest.members = {**latest.members, "rows": [{**first, "isin": held}, *rest]}
        session.commit()
    with client_at(clean_ops, TRADE) as client:
        pages = [client.get("/api/trendcalm", params={"rule": key}).json() for key in rule.RULES]
        sized = [
            client.post("/api/trendcalm/advice", json={"budget": "150000", "rule": key}).json()
            for key in rule.RULES
        ]

    assert [page["shared"] for page in pages] == [[held], [held]]
    assert [found["shared"] for found in sized] == [[held], [held]]


def test_the_page_carries_the_oil_reading_once_fred_has_both_months(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    known = datetime(2026, 11, 20, tzinfo=UTC)
    months = (date(2025, 10, 1), date(2026, 10, 1))
    with client_at(clean_ops, TRADE) as client:
        before = client.get("/api/trendcalm").json()
        with Session(clean_ops) as session:
            fred(session, oil.BRENT, list(zip(months, ("64", "120"), (known, known), strict=True)))
            fred(
                session,
                oil.RUPEES_PER_DOLLAR,
                list(zip(months, ("88", "97.6"), (known, known), strict=True)),
            )
            session.commit()
        after = client.get("/api/trendcalm").json()

    assert before["oil"] is None
    assert after["oil"] == {
        "month": "2026-10",
        "year_before": "2025-10",
        "ratio": (120 * 97.6) / (64 * 88),
    }
