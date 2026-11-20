"""Extraction over HTTP: marking a document, queueing it, its runs, spend and the cap, and the
review of proposed themes into themes.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from extraction_fakes import NOW, OIL, FakeOpenAI, add_document, response, theme
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.extraction import runs
from alphapulse.models import AuditLog, JobRun, SourceDocument
from alphapulse.settings import Settings


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(raw_data_dir=tmp_path / "raw"), clock=FakeClock(NOW, timedelta(0)))
    with api_client(app) as client:
        yield client


@pytest.fixture
def document_id(clean_ops: Engine, tmp_path: Path) -> int:
    return add_document(clean_ops, tmp_path, may_send=False)


def extract(clean_ops: Engine, document_id: int, themes: list[dict[str, Any]]) -> None:
    """What the worker does when the API wakes it, against a fake OpenAI."""
    with Session(clean_ops) as session:
        ref = runs.identity(session.get_one(SourceDocument, document_id)).ref
    openai = FakeOpenAI(answer=response([theme(ref=ref, **kwargs) for kwargs in themes]))
    with openai.client() as http:
        runs.process_queue(clean_ops, http, FakeClock(NOW))


def marked(client: TestClient, document_id: int) -> None:
    response = client.put(f"/api/documents/{document_id}/sending", json={"may_send": True})
    assert response.json()["may_send"] is True


def test_a_document_must_be_marked_before_it_is_queued(
    client: TestClient, clean_ops: Engine, document_id: int
) -> None:
    assert client.get(f"/api/documents/{document_id}").json()["may_send"] is False
    refused = client.post(f"/api/documents/{document_id}/extractions")
    assert refused.status_code == 409
    assert "not marked as safe to send" in refused.json()["detail"]

    marked(client, document_id)
    queued = client.post(f"/api/documents/{document_id}/extractions")
    again = client.post(f"/api/documents/{document_id}/extractions")

    assert (queued.status_code, queued.json()["outcome"]) == (201, "queued")
    assert (again.status_code, again.json()["outcome"]) == (200, "already")
    run = queued.json()["run"]
    assert (run["status"], run["model"], run["prompt_version"], run["sent_at"]) == (
        "queued",
        "gpt-6.2-sol",
        "r0-theme-en/1",
        None,
    )
    with Session(clean_ops) as session:
        woken = session.scalars(select(JobRun.job_name).where(JobRun.status == "pending")).all()
        actions = session.scalars(select(AuditLog.action)).all()
    assert woken == ["extract_documents"]
    assert actions == ["set_document_may_send"]
    assert client.post("/api/documents/99/extractions").status_code == 404


def test_runs_spend_and_the_cap_are_shown(
    client: TestClient, clean_ops: Engine, document_id: int
) -> None:
    marked(client, document_id)
    client.post(f"/api/documents/{document_id}/extractions")
    extract(clean_ops, document_id, [{}])

    [run] = client.get(f"/api/documents/{document_id}/extractions").json()["runs"]
    assert (run["status"], run["outcome"], run["cost_usd"], run["proposals"]) == (
        "done",
        "proposals",
        "0.0077",
        1,
    )
    assert run["awaiting_review"] == 1
    assert client.get("/api/extraction/spend").json() == {
        "month": "2026-11-01",
        "spent_usd": "0.0077",
        "cap_usd": "10",
        "remaining_usd": "9.9923",
    }
    capped = client.put("/api/extraction/cap", json={"monthly_usd": "2.50"})
    assert capped.json()["cap_usd"] == "2.5"
    assert client.put("/api/extraction/cap", json={"monthly_usd": "-1"}).status_code == 422


def test_a_proposal_is_accepted_into_a_theme_with_its_quotes_and_chosen_exposures(
    client: TestClient, clean_ops: Engine, document_id: int
) -> None:
    marked(client, document_id)
    client.post(f"/api/documents/{document_id}/extractions")
    extract(clean_ops, document_id, [{}])
    [proposal] = client.get(
        "/api/extraction/proposals", params={"status": "awaiting_review"}
    ).json()["proposals"]
    assert proposal["title"] == "Crude oil prices falling"
    assert proposal["quotes"][0]["result"] == "found"
    assert (
        proposal["quotes"][0]["excerpt"]["match"]
        == "Oil prices are projected to fall\r\nby 12 percent"
    )
    assert [s["sector_code"] for s in proposal["sectors"]] == ["autos", "oil_gas"]

    accepted = client.post(
        f"/api/extraction/proposals/{proposal['id']}/accept",
        json={
            "details": {
                "title": "Crude oil falling",
                "geography": "global",
                "driver": "commodity",
                "direction": "down",
                "horizon": "6_to_18_months",
                "stage": "emerging",
            },
            "strength": 1,
            "exposures": [{"sector_code": "autos", "exposure": 2, "reason": "Cheaper fuel"}],
        },
    )

    assert accepted.status_code == 200
    body = accepted.json()
    assert body["proposal"]["status"] == "accepted"
    detail = client.get(f"/api/themes/{body['theme_id']}").json()
    assert detail["theme"]["strength"] == 1
    assert [e["quote"] for e in detail["evidence"]] == [OIL]
    assert [(e["sector_code"], e["exposure"]) for e in detail["exposures"]] == [("autos", 2)]
    again = client.post(f"/api/extraction/proposals/{proposal['id']}/reject")
    assert again.status_code == 409
    assert "accepted" in again.json()["detail"]


def test_proposals_are_added_to_an_existing_theme_or_rejected(
    client: TestClient, clean_ops: Engine, document_id: int
) -> None:
    marked(client, document_id)
    client.post(f"/api/documents/{document_id}/extractions")
    extract(clean_ops, document_id, [{}, {"title": "Rates falling"}])
    first, second = client.get("/api/extraction/proposals").json()["proposals"]
    created = client.post(
        "/api/themes",
        json={
            "details": {
                "title": "Oil",
                "geography": "global",
                "driver": "commodity",
                "direction": "down",
                "horizon": "6_to_18_months",
                "stage": "emerging",
            },
            "strength": 1,
            "evidence": {"parse_id": first["parse_id"], "page_number": 1, "quote": OIL},
        },
    ).json()

    added = client.post(
        f"/api/extraction/proposals/{first['id']}/add-to-theme",
        json={"theme_id": created["theme"]["id"]},
    ).json()
    rejected = client.post(f"/api/extraction/proposals/{second['id']}/reject").json()

    assert (added["proposal"]["status"], added["quotes_added"]) == ("added_to_theme", 0)
    assert (rejected["proposal"]["status"], rejected["theme_id"]) == ("rejected", None)
    with Session(clean_ops) as session:
        actions = session.scalars(
            select(AuditLog.action).where(AuditLog.entity_type == "extraction_proposal")
        ).all()
    assert sorted(actions) == ["add_proposal_to_theme", "reject_proposal"]
    assert client.post("/api/extraction/proposals/999/reject").status_code == 404
