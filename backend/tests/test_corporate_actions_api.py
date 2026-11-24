from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import NOW, RELIANCE, TCS, close, instrument, listed_action
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_suggestions import fail

from alphapulse.api import create_app
from alphapulse.jobs.registry import JOBS
from alphapulse.models import Transaction
from alphapulse.models.enums import ListedAction, Source, TransactionType
from alphapulse.settings import Settings
from alphapulse.suggestions.build import build

HEADER = '"SYMBOL","COMPANY NAME","SERIES","PURPOSE","FACE VALUE","EX-DATE","RECORD DATE"'


def nse_csv(*lines: str) -> bytes:
    return ("﻿" + "\n".join([HEADER, *lines])).encode()


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session, session.begin():
        reliance = instrument(session, RELIANCE, "RELIANCE")
        instrument(session, TCS, "TCS")
        close(session, reliance, date(2026, 11, 19), "1250")
        listed_action(session, tmp_path, reliance, ListedAction.SPLIT, date(2026, 6, 2), (1, 2))
    app = create_app(Settings(raw_data_dir=tmp_path), clock=FakeClock(NOW, step=timedelta(0)))
    with api_client(app) as client:
        yield client


def ok(response: Any, code: int = 200) -> Any:
    assert response.status_code == code, response.text
    return response.json()


def send(client: TestClient, content: bytes, name: str = "CF-CA-equities.csv") -> Any:
    return client.post(
        "/api/corporate-actions/files",
        params={"file_name": name},
        content=content,
        headers={"content-type": "text/csv"},
    )


def test_an_upload_stores_what_it_can_and_says_what_it_could_not(client: TestClient) -> None:
    content = nse_csv(
        '"RELIANCE","Reliance Industries Limited","EQ","Bonus 1:1","10","28-Oct-2024",'
        '"28-Oct-2024"',
        '"RELIANCE","Reliance Industries Limited","EQ","Face Value Split (Sub-Division) - From '
        'Rs 10/- Per Share To Rs 2/- Per Share","10","02-Jun-2026","02-Jun-2026"',
        '"TCS","Tata Consultancy Services Limited","EQ","Final Dividend - Rs 30 Per Share","1",'
        '"30-May-2026","30-May-2026"',
        '"GONE","Gone Limited","EQ","Bonus 1:2","1","01-Jan-2020","01-Jan-2020"',
    )

    found = ok(send(client, content), 201)

    assert {k: found[k] for k in ("lines", "added", "listed_by_upstox", "dividends", "other")} == {
        "lines": 4,
        "added": 2,
        "listed_by_upstox": 0,
        "dividends": 1,
        "other": 0,
    }
    assert [(p["line"], p["symbol"]) for p in found["problems"]] == [(5, "GONE")]
    (dispute,) = found["disputes"]
    assert (dispute["label"], dispute["text"]) == (
        "RELIANCE",
        "Upstox lists a 2-for-1 split, ex-date 2 Jun 2026; an NSE file lists a 5-for-1 split, "
        "ex-date 2 Jun 2026. They disagree, so none is used",
    )
    assert ok(client.get("/api/corporate-actions/disputes")) == found["disputes"]
    (listed_file,) = ok(client.get("/api/corporate-actions/files"))
    assert listed_file == {k: v for k, v in found.items() if k != "disputes"}
    assert found["artifact"]["name"] == "CF-CA-equities.csv"


def test_a_file_that_is_not_nses_is_refused_and_stores_nothing(client: TestClient) -> None:
    response = send(client, b"Symbol,Name\nRELIANCE,Reliance\n")

    assert response.status_code == 422
    assert "SYMBOL, PURPOSE and EX-DATE" in response.json()["detail"]
    assert ok(client.get("/api/corporate-actions/files")) == []


def test_a_bonus_from_a_file_prefills_the_ledger_and_is_flagged_until_confirmed(
    client: TestClient,
    clean_ops: Engine,
) -> None:
    ok(
        send(
            client,
            nse_csv('"TCS","Tata Consultancy","EQ","Bonus 1:1","1","15-Jan-2025","15-Jan-2025"'),
        ),
        201,
    )
    demat = ok(
        client.post("/api/accounts", json={"kind": "demat", "institution": "Groww", "number": "A"})
    )
    bought = {
        "account_id": demat["id"],
        "isin": TCS,
        "type": "buy",
        "trade_date": "2024-06-10",
        "quantity": "10",
        "price": "3800",
        "fees": "0",
        "stt_paid": True,
    }
    ok(client.post("/api/transactions", json=bought))

    (listed,) = ok(client.get("/api/corporate-actions/listed", params={"isin": TCS}))
    holding = ok(client.get("/api/holdings"))["accounts"][0]["holdings"][0]

    assert {k: listed[k] for k in ("type", "ex_date", "ratio_from", "ratio_to", "source")} == {
        "type": "bonus",
        "ex_date": "2025-01-15",
        "ratio_from": 1,
        "ratio_to": 1,
        "source": "nse_file",
    }
    assert (listed["announced_on"], listed["details"], listed["dispute"]) == (
        None,
        "Bonus 1:1",
        None,
    )
    assert holding["pending_actions"] == [
        "An uploaded NSE file states a 1:1 bonus with ex-date 15 Jan 2025 that is not entered. "
        "Stored closes are adjusted for it, so until it is confirmed the quantity and the close "
        "are on different bases and the value is wrong."
    ]

    with Session(clean_ops) as session, session.begin():
        assert build(session, NOW, {}) == 1
        assert build(session, NOW, {}) == 0
    (reminder,) = ok(client.get("/api/suggestions"))["suggestions"]
    assert reminder["state"] == "open"
    assert reminder["health"] == {
        "reason": "action_pending",
        "isin": TCS,
        "type": "bonus",
        "ex_date": "2025-01-15",
        "ratio_from": 1,
        "ratio_to": 1,
        "source": "nse_file",
        "dispute": None,
    }

    entered = ok(
        client.post(
            "/api/corporate-actions",
            json={
                "isin": TCS,
                "type": "bonus",
                "ex_date": "2025-01-15",
                "ratio_from": 1,
                "ratio_to": 1,
            },
        )
    )

    assert (entered["matched_source"], entered["raw_artifact_id"]) == (
        "nse_file",
        listed["raw_artifact_id"],
    )
    holding = ok(client.get("/api/holdings"))["accounts"][0]["holdings"][0]
    assert (holding["pending_actions"], holding["quantity"]) == ([], "20")
    (resolved,) = ok(client.get("/api/suggestions"))["suggestions"]
    assert (resolved["id"], resolved["state"], resolved["note"]) == (
        reminder["id"],
        "acted",
        "The action was confirmed.",
    )


def pending(client: TestClient, clean_ops: Engine, isin: str, line: str, bought_on: str) -> Any:
    """The inbox's suggestion to confirm the action an uploaded NSE file line states, for a
    holding of 10 shares bought on `bought_on`.
    """
    ok(send(client, nse_csv(line)), 201)
    demat = ok(
        client.post("/api/accounts", json={"kind": "demat", "institution": "Groww", "number": "A"})
    )
    bought = {
        "account_id": demat["id"],
        "isin": isin,
        "type": "buy",
        "trade_date": bought_on,
        "quantity": "10",
        "price": "3800",
        "fees": "0",
        "stt_paid": True,
    }
    ok(client.post("/api/transactions", json=bought))
    with Session(clean_ops) as session, session.begin():
        build(session, NOW, {})
    (suggestion,) = [
        s
        for s in ok(client.get("/api/suggestions"))["suggestions"]
        if s["health"]["reason"] == "action_pending"
    ]
    return suggestion


TCS_BONUS = '"TCS","Tata Consultancy","EQ","Bonus 1:1","1","15-Jan-2025","15-Jan-2025"'


def confirm(client: TestClient, suggestion_id: int) -> Any:
    return client.post(f"/api/suggestions/{suggestion_id}/confirm-action")


def test_a_pending_bonus_confirmed_from_the_inbox_is_entered_on_its_stored_terms(
    client: TestClient, clean_ops: Engine
) -> None:
    reminder = pending(client, clean_ops, TCS, TCS_BONUS, "2024-06-10")

    confirmed = ok(confirm(client, reminder["id"]))

    assert (confirmed["id"], confirmed["state"], confirmed["note"]) == (
        reminder["id"],
        "acted",
        "Confirmed the 1:1 bonus.",
    )
    (entered,) = ok(client.get("/api/corporate-actions", params={"isin": TCS}))
    assert {k: entered[k] for k in ("type", "ex_date", "ratio_from", "ratio_to")} == {
        "type": "bonus",
        "ex_date": "2025-01-15",
        "ratio_from": 1,
        "ratio_to": 1,
    }
    (sheet,) = ok(client.get(f"/api/holdings/{TCS}/lots"))["accounts"]
    assert sorted(
        (lot["acquired_on"], lot["remaining_quantity"], lot["unit_cost"])
        for lot in sheet["open_lots"]
    ) == [("2024-06-10", "10", "3800.00000000"), ("2025-01-15", "10", "0.00000000")]
    acts = ok(client.get("/api/audit-log", params={"entity_type": "suggestion"}))["entries"]
    assert [(a["actor"], a["action"]) for a in acts] == [("user", "suggestion_act")]

    assert confirm(client, reminder["id"]).status_code == 409
    with Session(clean_ops) as session, session.begin():
        assert build(session, NOW, {}) == 0
    (after,) = ok(client.get("/api/suggestions"))["suggestions"]
    assert (after["state"], after["note"]) == ("acted", "Confirmed the 1:1 bonus.")
    assert len(ok(client.get("/api/corporate-actions", params={"isin": TCS}))) == 1


def test_a_disputed_pending_action_is_refused_and_left_open(
    client: TestClient, clean_ops: Engine
) -> None:
    reminder = pending(
        client,
        clean_ops,
        RELIANCE,
        '"RELIANCE","Reliance Industries Limited","EQ","Face Value Split (Sub-Division) - From '
        'Rs 10/- Per Share To Rs 2/- Per Share","10","02-Jun-2026","02-Jun-2026"',
        "2025-01-10",
    )
    assert reminder["health"]["dispute"] is not None

    response = confirm(client, reminder["id"])

    assert response.status_code == 409
    assert "disagree" in response.json()["detail"]
    assert ok(client.get("/api/corporate-actions", params={"isin": RELIANCE})) == []
    (left,) = ok(client.get("/api/suggestions"))["suggestions"]
    assert (left["id"], left["state"]) == (reminder["id"], "open")


def test_only_a_live_pending_action_suggestion_can_be_confirmed(
    client: TestClient, clean_ops: Engine
) -> None:
    reminder = pending(client, clean_ops, TCS, TCS_BONUS, "2024-06-10")
    with Session(clean_ops) as session, session.begin():
        fail(session, "daily_bars", NOW)
        build(session, NOW, {"daily_bars": JOBS["daily_bars"]})
    (failed,) = [
        s
        for s in ok(client.get("/api/suggestions"))["suggestions"]
        if s["health"]["reason"] == "job_failed"
    ]

    assert confirm(client, 999_999).status_code == 404
    assert confirm(client, failed["id"]).status_code == 422
    ok(client.post(f"/api/suggestions/{reminder['id']}/dismiss"))
    assert confirm(client, reminder["id"]).status_code == 409
    assert ok(client.get("/api/corporate-actions", params={"isin": TCS})) == []


def trades(client: TestClient, isin: str, *rows: tuple[str, str, str]) -> None:
    """Record each (type, trade date, quantity) in one demat account, opened once."""
    accounts = ok(client.get("/api/accounts"))
    account = (
        accounts[0]
        if accounts
        else ok(
            client.post(
                "/api/accounts", json={"kind": "demat", "institution": "Groww", "number": "A"}
            )
        )
    )
    for type_, on, quantity in rows:
        item = {
            "account_id": account["id"],
            "isin": isin,
            "type": type_,
            "trade_date": on,
            "quantity": quantity,
            "price": "3800",
            "fees": "0",
            "stt_paid": True,
        }
        ok(client.post("/api/transactions", json=item))


def action_reminders(client: TestClient) -> list[Any]:
    return [
        s
        for s in ok(client.get("/api/suggestions"))["suggestions"]
        if s["health"] is not None and s["health"]["reason"] == "action_pending"
    ]


@pytest.mark.xfail(strict=True, reason="a bonus while flat is still listed as pending")
def test_a_bonus_while_the_holding_was_flat_is_not_pending_and_its_reminder_closes(
    client: TestClient, clean_ops: Engine
) -> None:
    reminder = pending(client, clean_ops, TCS, TCS_BONUS, "2024-06-10")

    trades(client, TCS, ("sell", "2024-11-19", "10"), ("buy", "2025-03-01", "5"))
    with Session(clean_ops) as session, session.begin():
        assert build(session, NOW, {}) == 0

    (holding,) = ok(client.get("/api/holdings"))["accounts"][0]["holdings"]
    assert (holding["quantity"], holding["pending_actions"]) == ("5", [])
    (closed,) = action_reminders(client)
    assert (closed["id"], closed["state"], closed["note"]) == (
        reminder["id"],
        "acted",
        "The action is no longer pending.",
    )


@pytest.mark.parametrize(
    ("rows", "is_pending"),
    [
        ([("buy", "2024-06-10", "10"), ("sell", "2025-01-15", "10")], True),
        pytest.param(
            [("buy", "2024-06-10", "10"), ("sell", "2025-01-14", "10")],
            False,
            marks=pytest.mark.xfail(
                strict=True, reason="a bonus while flat is still listed as pending"
            ),
        ),
        pytest.param(
            [("buy", "2024-06-10", "10"), ("sell", "2024-11-19", "10")],
            False,
            marks=pytest.mark.xfail(
                strict=True, reason="a bonus while flat is still listed as pending"
            ),
        ),
        ([("buy", "2025-01-15", "10")], False),
    ],
    ids=["sold-on-the-ex-date", "sold-the-day-before", "sold-months-before", "bought-on-it"],
)
def test_a_bonus_is_pending_only_when_shares_were_held_at_the_start_of_its_ex_date(
    client: TestClient,
    clean_ops: Engine,
    rows: list[tuple[str, str, str]],
    is_pending: bool,
) -> None:
    ok(send(client, nse_csv(TCS_BONUS)), 201)
    trades(client, TCS, *rows)

    with Session(clean_ops) as session, session.begin():
        assert build(session, NOW, {}) == int(is_pending)

    assert [r["health"]["ex_date"] for r in action_reminders(client)] == (
        ["2025-01-15"] if is_pending else []
    )


def test_a_bonus_after_a_sell_the_ledger_cannot_cover_stays_pending(
    client: TestClient, clean_ops: Engine
) -> None:
    ok(send(client, nse_csv(TCS_BONUS)), 201)
    trades(client, TCS, ("buy", "2024-06-10", "10"))
    with Session(clean_ops) as session, session.begin():
        bought = session.scalars(select(Transaction)).one()
        # Past the ledger's own refusal, as a bad import could leave: buys are missing, so
        # what was held after it is unknown.
        session.add(
            Transaction(
                account_id=bought.account_id,
                instrument_id=bought.instrument_id,
                type=TransactionType.SELL,
                trade_date=date(2024, 11, 19),
                quantity=Decimal(15),
                price=Decimal(3800),
                amount=Decimal(57000),
                source=Source.MANUAL,
                source_ref="made-up-oversell",
            )
        )
        session.flush()
        assert build(session, NOW, {}) == 1

    assert [r["health"]["ex_date"] for r in action_reminders(client)] == ["2025-01-15"]


@pytest.mark.xfail(strict=True, reason="a bonus while flat is still listed as pending")
def test_a_bonus_after_a_split_holding_was_sold_in_full_is_not_pending(
    client: TestClient, clean_ops: Engine
) -> None:
    ok(send(client, nse_csv(TCS_BONUS)), 201)
    trades(client, TCS, ("buy", "2024-06-10", "10"))
    split = {"isin": TCS, "type": "split", "ex_date": "2024-09-02", "ratio_from": 1, "ratio_to": 2}
    ok(client.post("/api/corporate-actions", json=split))
    trades(client, TCS, ("sell", "2024-11-19", "20"))

    with Session(clean_ops) as session, session.begin():
        assert build(session, NOW, {}) == 0

    assert action_reminders(client) == []
