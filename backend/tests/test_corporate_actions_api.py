from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import NOW, RELIANCE, TCS, close, instrument, listed_action
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.models.enums import ListedAction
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
        "Stored closes are adjusted for it, so until it is confirmed on the Import screen the "
        "quantity and the close are on different bases and the value is wrong."
    ]

    with Session(clean_ops) as session, session.begin():
        assert build(session, NOW, []) == 1
        assert build(session, NOW, []) == 0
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
        "Confirmed on Import.",
    )
