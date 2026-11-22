"""Uploading Groww's stocks trade export through the API, and what Holdings and the sell
preview show afterwards. Every trade here is made up.
"""

from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import close, instrument
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from trade_workbook import Line, line, workbook

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.groww.sync import LoginResult, record
from alphapulse.ledger import accounts
from alphapulse.models import HoldingSnapshot, RawArtifact, Transaction
from alphapulse.models.enums import AccountKind, LoginStatus, Source
from alphapulse.raw_store import XLSX_MEDIA_TYPE
from alphapulse.settings import Settings

SYNCED = datetime(2026, 11, 23, 8, 50, tzinfo=IST)
NOW = SYNCED + timedelta(hours=2)
ALPHA = ("INE000A01011", "ALPHA")
BETA = ("INE000B01012", "BETA")
BOUGHT = line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001")
PARTIAL = line(BETA, "SELL", "2.0", "260.0", "15-04-2026 10:40 AM", "2001")


def seed(engine: Engine, holdings: dict[tuple[str, str], str]) -> None:
    with Session(engine) as session, session.begin():
        account = accounts.create_account(session, AccountKind.DEMAT, "Groww", "Main", now=SYNCED)
        for (isin, symbol), quantity in holdings.items():
            row = instrument(session, isin, symbol)
            close(session, row, SYNCED.date() - timedelta(days=3), "120")
            session.add(
                HoldingSnapshot(
                    source=Source.GROWW,
                    account_id=account.id,
                    instrument_id=row.id,
                    as_of=SYNCED.date(),
                    quantity=Decimal(quantity),
                    average_price=Decimal(100),
                    fetched_at=SYNCED,
                )
            )
        result = LoginResult(LoginStatus.OK, SYNCED, None, SYNCED + timedelta(hours=20), 200)
        record(session, result, synced=len(holdings))


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(raw_data_dir=tmp_path), clock=FakeClock(NOW, step=timedelta(0)))
    with api_client(app) as client:
        yield client


def send(
    client: TestClient, *lines: Line, check: bool = False, content: bytes | None = None
) -> Any:
    return client.post(
        "/api/ledger/trade-files",
        params={"check": check},
        content=workbook(lines) if content is None else content,
        headers={"content-type": XLSX_MEDIA_TYPE},
    )


def count(engine: Engine, model: type) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


def test_an_upload_imports_what_adds_up_and_names_what_does_not(
    clean_ops: Engine, client: TestClient
) -> None:
    seed(clean_ops, {ALPHA: "5", BETA: "8"})

    response = send(client, BOUGHT, PARTIAL)

    assert response.status_code == 201, response.text
    found = response.json()
    assert {
        key: found[key]
        for key in (
            "checked_only",
            "period_start",
            "period_end",
            "rows",
            "executed",
            "holdings_as_of",
            "imported",
            "already_imported",
            "skipped",
            "transactions_added",
        )
    } == {
        "checked_only": False,
        "period_start": "2026-04-01",
        "period_end": "2026-11-22",
        "rows": 2,
        "executed": 2,
        "holdings_as_of": "2026-11-23",
        "imported": 1,
        "already_imported": 0,
        "skipped": 1,
        "transactions_added": 1,
    }
    alpha, beta = found["instruments"]
    assert alpha == {
        "isin": ALPHA[0],
        "symbol": "ALPHA",
        "name": "ALPHA TEST LIMITED",
        "verdict": "imported",
        "trades": 1,
        "added": 1,
        "quantity": "5",
        "reason": None,
    }
    assert (beta["verdict"], beta["quantity"]) == ("skipped", None)
    assert beta["reason"].startswith("The sell of 2 on 15 Apr 2026 is 2 more than")
    assert found["raw_artifact_id"] is not None


def test_holdings_and_the_sell_preview_follow_an_import(
    clean_ops: Engine, client: TestClient
) -> None:
    seed(clean_ops, {ALPHA: "5", BETA: "8"})
    send(client, BOUGHT, PARTIAL)

    (group,) = client.get("/api/holdings").json()["accounts"]

    (alpha,) = group["holdings"]
    assert (alpha["isin"], alpha["reconciliation"]) == (
        ALPHA[0],
        {
            "status": "reconciled",
            "broker_quantity": "5",
            "lots_quantity": "5",
            "as_of": "2026-11-23",
        },
    )
    (beta,) = group["without_lots"]
    assert (beta["isin"], beta["reconciliation"]["status"]) == (BETA[0], "no_lots")
    preview = client.post(
        "/api/tax/preview",
        json={"account_id": group["account"]["id"], "target": ALPHA[0], "quantity": "2"},
    )
    assert preview.status_code == 200, preview.text


def test_a_check_answers_the_same_and_writes_nothing(
    clean_ops: Engine, client: TestClient, tmp_path: Path
) -> None:
    seed(clean_ops, {ALPHA: "5", BETA: "8"})

    response = send(client, BOUGHT, PARTIAL, check=True)

    assert response.status_code == 200, response.text
    found = response.json()
    assert (found["checked_only"], found["raw_artifact_id"]) == (True, None)
    assert (found["imported"], found["skipped"], found["transactions_added"]) == (1, 1, 1)
    assert (count(clean_ops, Transaction), count(clean_ops, RawArtifact)) == (0, 0)
    assert list(tmp_path.iterdir()) == []


def test_the_same_upload_again_adds_nothing(clean_ops: Engine, client: TestClient) -> None:
    seed(clean_ops, {ALPHA: "5"})
    send(client, BOUGHT)

    found = send(client, BOUGHT).json()

    assert (found["imported"], found["already_imported"], found["transactions_added"]) == (0, 1, 0)
    assert (count(clean_ops, Transaction), count(clean_ops, RawArtifact)) == (1, 1)


def test_an_upload_before_any_groww_sync_is_refused(clean_ops: Engine, client: TestClient) -> None:
    response = send(client, BOUGHT)

    assert response.status_code == 409
    assert response.json()["detail"].startswith("Groww's holdings have not been read yet")
    assert count(clean_ops, RawArtifact) == 0


def test_a_file_that_is_not_the_export_is_refused(clean_ops: Engine, client: TestClient) -> None:
    seed(clean_ops, {ALPHA: "5"})

    not_xlsx = send(client, content=b"Stock name,Symbol\n")
    other = send(client, content=workbook([], period="Holdings statement"))
    as_csv = client.post(
        "/api/ledger/trade-files", content=workbook([BOUGHT]), headers={"content-type": "text/csv"}
    )

    assert (not_xlsx.status_code, not_xlsx.json()["detail"]) == (
        422,
        "the file is not an XLSX workbook",
    )
    assert other.status_code == 422
    assert "states the period" in other.json()["detail"]
    assert as_csv.status_code == 415
    assert count(clean_ops, Transaction) == 0
