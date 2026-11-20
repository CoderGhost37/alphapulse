"""Themes over HTTP: entering one with a checked quote, reviews and the review-by lapse,
retiring, evidence, corrections, and what is refused.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.documents import library
from alphapulse.documents.pdf_text import PdfText
from alphapulse.models import AuditLog, Theme, ThemeEvidence
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

# 10:00 IST on 18 Nov 2026.
NOW = datetime(2026, 11, 18, 4, 30, tzinfo=UTC)
PAGES = (
    "Oil prices are projected to fall\r\nby 12 percent in 2027.",
    "Second page. Rates were cut by\r\n25 basis points. Crude\x02oil supply rose.",
)
CRUDE = {
    "title": "Crude oil falling",
    "geography": "global",
    "driver": "commodity",
    "direction": "down",
    "horizon": "6_to_18_months",
    "stage": "emerging",
}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW, step=timedelta(0))


@pytest.fixture
def parse_id(clean_ops: Engine, tmp_path: Path) -> int:
    with Session(clean_ops) as session:
        added = library.add_document(
            session,
            RawStore(tmp_path / "raw"),
            file_name="weo.pdf",
            content=b"%PDF-1.7 weo",
            details=library.Details("International Monetary Fund", "World Economic Outlook", None),
            clock=FakeClock(NOW),
            read=lambda _: PdfText("test-reader", PAGES),
        )
        session.commit()
        found = library.document(session, added.document_id)
        assert found is not None
        return found.parse.id


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with api_client(create_app(Settings(raw_data_dir=tmp_path / "raw"), clock=clock)) as client:
        yield client


def evidence(parse_id: int, quote: str, page: int = 1) -> dict[str, Any]:
    return {"parse_id": parse_id, "page_number": page, "quote": quote}


def create(
    client: TestClient,
    parse_id: int,
    *,
    details: dict[str, str] = CRUDE,
    quote: str = "Oil prices are projected to fall by 12 percent",
    strength: int = 2,
    **extra: Any,
) -> tuple[int, Any]:
    response = client.post(
        "/api/themes",
        json={
            "details": details,
            "strength": strength,
            "evidence": evidence(parse_id, quote),
            **extra,
        },
    )
    return response.status_code, response.json()


def written(engine: Engine) -> tuple[int, int, int]:
    """Themes, evidence and audit rows."""
    with Session(engine) as session:
        return tuple(  # type: ignore[return-value]
            session.scalar(select(func.count()).select_from(model)) or 0
            for model in (Theme, ThemeEvidence, AuditLog)
        )


def audit_actions(engine: Engine) -> list[str]:
    with Session(engine) as session:
        return list(session.scalars(select(AuditLog.action).order_by(AuditLog.id)))


def test_a_theme_is_entered_with_a_checked_quote(
    client: TestClient, parse_id: int, clean_ops: Engine
) -> None:
    status, body = create(client, parse_id)

    assert status == 201
    theme = body["theme"]
    assert theme == {
        "id": theme["id"],
        **CRUDE,
        "status": "active",
        "strength": 2,
        "counted_strength": "2",
        "review_by": "2027-02-18",
        "review_state": "current",
        "created_at": "2026-11-18T10:00:00+05:30",
        "reviewed_at": "2026-11-18T10:00:00+05:30",
        "evidence_count": 1,
    }
    [cited] = body["evidence"]
    assert cited["document"] == {
        "id": cited["document"]["id"],
        "publisher": "International Monetary Fund",
        "title": "World Economic Outlook",
        "published_on": None,
    }
    assert (cited["parse_id"], cited["page_number"], cited["policy"]) == (
        parse_id,
        1,
        "quote-check/1",
    )
    assert cited["quote"] == "Oil prices are projected to fall by 12 percent"
    assert cited["excerpt"] == {
        "start": 0,
        "end": 47,
        "before": "",
        "match": "Oil prices are projected to fall\r\nby 12 percent",
        "after": " in 2027.",
    }
    assert client.get(f"/api/themes/{theme['id']}").json() == body
    assert audit_actions(clean_ops) == ["create_theme", "add_theme_evidence"]


@pytest.mark.parametrize(
    ("quote", "page", "message"),
    [
        ("Oil prices are projected to rise", 1, "is not on the stored page"),
        ("12 percent in 202", 1, "only as part of a longer word or number"),
        ("Oil prices", 3, "has no page 3"),
        ("   ", 1, "Type or paste the text"),
    ],
    ids=["not-found", "partial", "no-page", "empty"],
)
def test_a_quote_that_fails_the_check_saves_nothing(
    client: TestClient, parse_id: int, clean_ops: Engine, quote: str, page: int, message: str
) -> None:
    response = client.post(
        "/api/themes",
        json={"details": CRUDE, "strength": 1, "evidence": evidence(parse_id, quote, page)},
    )

    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert written(clean_ops) == (0, 0, 0)


def test_a_title_already_taken_in_any_case_is_refused(
    client: TestClient, parse_id: int, clean_ops: Engine
) -> None:
    create(client, parse_id)
    before = written(clean_ops)

    status, body = create(client, parse_id, details={**CRUDE, "title": "  CRUDE OIL falling "})

    assert status == 409
    assert body["detail"] == (
        "A theme called “Crude oil falling” already exists. Add this evidence to it instead."
    )
    assert written(clean_ops) == before


@pytest.mark.parametrize(
    ("extra", "status"),
    [
        ({"strength": 3}, 422),
        ({"strength": -3}, 422),
        ({"review_by": "2026-11-18"}, 422),
        ({"review_by": "2026-11-19"}, 201),
    ],
    ids=["above", "below", "today", "tomorrow"],
)
def test_strength_and_review_day_are_bounded(
    client: TestClient, parse_id: int, extra: dict[str, Any], status: int
) -> None:
    assert create(client, parse_id, **extra)[0] == status


def test_a_lapsed_review_halves_the_strength_until_the_next_review(
    client: TestClient, parse_id: int, clock: FakeClock
) -> None:
    _, body = create(client, parse_id, strength=-1, review_by="2026-12-01")
    theme_id = body["theme"]["id"]

    clock.now = datetime(2026, 12, 1, 18, 29, tzinfo=UTC)  # 23:59 IST on the review-by day
    assert client.get(f"/api/themes/{theme_id}").json()["theme"]["review_state"] == "current"

    clock.now = datetime(2026, 12, 1, 18, 30, tzinfo=UTC)  # midnight IST
    lapsed = client.get(f"/api/themes/{theme_id}").json()["theme"]
    assert (lapsed["strength"], lapsed["counted_strength"], lapsed["review_state"]) == (
        -1,
        "-0.5",
        "overdue",
    )

    reviewed = client.post(f"/api/themes/{theme_id}/review", json={"strength": 2}).json()["theme"]
    assert (reviewed["counted_strength"], reviewed["review_by"], reviewed["review_state"]) == (
        "2",
        "2027-03-02",
        "current",
    )
    assert reviewed["reviewed_at"] == "2026-12-02T00:00:00+05:30"


def test_retiring_counts_a_theme_for_nothing_and_reopening_keeps_its_review(
    client: TestClient, parse_id: int, clock: FakeClock, clean_ops: Engine
) -> None:
    _, body = create(client, parse_id, review_by="2026-12-01")
    theme_id = body["theme"]["id"]

    retired = client.put(f"/api/themes/{theme_id}/status", json={"status": "retired"})
    assert retired.status_code == 200
    assert (
        retired.json()["theme"]["counted_strength"],
        retired.json()["theme"]["review_state"],
    ) == ("0", "retired")
    refused = client.post(f"/api/themes/{theme_id}/review", json={"strength": 1})
    assert refused.status_code == 409
    assert "retired" in refused.json()["detail"]
    assert client.put(f"/api/themes/{theme_id}/status", json={"status": "retired"}).is_success

    clock.now = datetime(2026, 12, 5, 4, 30, tzinfo=UTC)
    reopened = client.put(f"/api/themes/{theme_id}/status", json={"status": "active"}).json()
    assert (reopened["theme"]["counted_strength"], reopened["theme"]["review_state"]) == (
        "1",
        "overdue",
    )
    assert audit_actions(clean_ops) == [
        "create_theme",
        "add_theme_evidence",
        "retire_theme",
        "reopen_theme",
    ]


def test_the_list_puts_active_themes_first_then_titles(client: TestClient, parse_id: int) -> None:
    for title in ("rates falling", "Crude oil falling", "Monsoon risk"):
        create(client, parse_id, details={**CRUDE, "title": title})
    listed = client.get("/api/themes").json()
    monsoon = next(t for t in listed["themes"] if t["title"] == "Monsoon risk")
    client.put(f"/api/themes/{monsoon['id']}/status", json={"status": "retired"})

    everything = client.get("/api/themes").json()
    assert everything["today"] == "2026-11-18"
    assert [t["title"] for t in everything["themes"]] == [
        "Crude oil falling",
        "rates falling",
        "Monsoon risk",
    ]
    retired = client.get("/api/themes", params={"status": "retired"}).json()["themes"]
    assert [t["title"] for t in retired] == ["Monsoon risk"]


def test_evidence_is_added_once_per_place_and_the_last_piece_stays(
    client: TestClient, parse_id: int, clean_ops: Engine
) -> None:
    _, body = create(client, parse_id)
    theme_id = body["theme"]["id"]
    first = body["evidence"][0]["id"]

    added = client.post(
        f"/api/themes/{theme_id}/evidence", json=evidence(parse_id, "Crude-oil supply rose", 2)
    )
    assert added.status_code == 201
    assert added.json()["outcome"] == "added"
    assert added.json()["detail"]["theme"]["evidence_count"] == 2
    assert added.json()["detail"]["evidence"][1]["excerpt"]["match"] == "Crude\x02oil supply rose"

    again = client.post(
        f"/api/themes/{theme_id}/evidence",
        json=evidence(parse_id, "Crude-oil   supply\nrose", 2),
    )
    assert again.status_code == 200
    assert again.json()["outcome"] == "already_recorded"
    assert again.json()["evidence_id"] == added.json()["evidence_id"]

    removed = client.delete(f"/api/themes/{theme_id}/evidence/{first}")
    assert removed.status_code == 200
    [left] = removed.json()["evidence"]
    last = client.delete(f"/api/themes/{theme_id}/evidence/{left['id']}")
    assert last.status_code == 409
    assert "only evidence" in last.json()["detail"]
    assert client.delete(f"/api/themes/{theme_id}/evidence/{first}").status_code == 404
    assert audit_actions(clean_ops) == [
        "create_theme",
        "add_theme_evidence",
        "add_theme_evidence",
        "remove_theme_evidence",
    ]


def test_evidence_that_fails_the_check_is_refused(
    client: TestClient, parse_id: int, clean_ops: Engine
) -> None:
    _, body = create(client, parse_id)
    before = written(clean_ops)

    refused = client.post(
        f"/api/themes/{body['theme']['id']}/evidence",
        json=evidence(parse_id, "Rates were cut by 2", 2),
    )

    assert refused.status_code == 422
    assert written(clean_ops) == before


def test_details_are_corrected_and_audited_once(
    client: TestClient, parse_id: int, clean_ops: Engine
) -> None:
    _, crude = create(client, parse_id)
    create(client, parse_id, details={**CRUDE, "title": "Rates falling", "driver": "rates"})
    theme_id = crude["theme"]["id"]
    corrected = {**CRUDE, "title": "Crude falling", "stage": "underway"}

    response = client.put(f"/api/themes/{theme_id}/details", json=corrected)
    assert response.status_code == 200
    assert response.json()["theme"]["title"] == "Crude falling"
    assert response.json()["theme"]["stage"] == "underway"
    assert response.json()["theme"]["strength"] == 2
    client.put(f"/api/themes/{theme_id}/details", json=corrected)

    taken = client.put(
        f"/api/themes/{theme_id}/details", json={**corrected, "title": "rates FALLING"}
    )
    assert taken.status_code == 409
    assert taken.json()["detail"] == (
        "A theme called “Rates falling” already exists. Choose another title."
    )
    assert audit_actions(clean_ops).count("correct_theme_details") == 1
    recased = client.put(
        f"/api/themes/{theme_id}/details", json={**corrected, "title": "CRUDE FALLING"}
    )
    assert recased.json()["theme"]["title"] == "CRUDE FALLING"
    with Session(clean_ops) as session:
        change = session.scalars(
            select(AuditLog).where(AuditLog.action == "correct_theme_details").order_by(AuditLog.id)
        ).all()[0]
    assert change.before is not None and change.after is not None
    assert (change.before["title"], change.after["title"]) == ("Crude oil falling", "Crude falling")


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/themes/99", None),
        ("PUT", "/api/themes/99/details", CRUDE),
        ("POST", "/api/themes/99/review", {"strength": 1}),
        ("PUT", "/api/themes/99/status", {"status": "retired"}),
        ("POST", "/api/themes/99/evidence", {"parse_id": 1, "page_number": 1, "quote": "Oil"}),
        ("DELETE", "/api/themes/99/evidence/1", None),
    ],
)
def test_an_unknown_theme_is_404(
    client: TestClient, parse_id: int, method: str, path: str, body: Any
) -> None:
    assert client.request(method, path, json=body).status_code == 404


@pytest.mark.parametrize(
    ("ist_now", "review_by"),
    [
        (datetime(2026, 11, 30, 19, 0, tzinfo=UTC), "2027-03-01"),  # 00:30 IST, 1 Dec
        (datetime(2026, 11, 30, 6, 0, tzinfo=UTC), "2027-02-28"),
        (datetime(2027, 11, 30, 6, 0, tzinfo=UTC), "2028-02-29"),
        (datetime(2026, 10, 31, 6, 0, tzinfo=UTC), "2027-01-31"),
    ],
)
def test_the_default_review_day_is_three_months_on_in_india(
    client: TestClient, parse_id: int, clock: FakeClock, ist_now: datetime, review_by: str
) -> None:
    clock.now = ist_now
    assert create(client, parse_id)[1]["theme"]["review_by"] == review_by


def expose(
    client: TestClient, theme_id: int, sector: str, exposure: int, reason: str = "Input costs"
) -> Any:
    return client.put(
        f"/api/themes/{theme_id}/exposures/{sector}", json={"exposure": exposure, "reason": reason}
    )


def test_a_theme_is_exposed_to_sectors_with_reasons(
    client: TestClient, parse_id: int, clean_ops: Engine
) -> None:
    _, body = create(client, parse_id)
    theme_id = body["theme"]["id"]
    assert body["exposures"] == []

    expose(client, theme_id, "power", -1, "Fuel is a pass-through")
    response = expose(client, theme_id, "autos", 2, "  Cheaper fuel lifts demand ")
    assert response.status_code == 200
    assert response.json()["exposures"] == [
        {
            "sector_code": "autos",
            "sector_name": "Autos and auto components",
            "exposure": 2,
            "reason": "Cheaper fuel lifts demand",
            "updated_at": "2026-11-18T10:00:00+05:30",
        },
        {
            "sector_code": "power",
            "sector_name": "Power",
            "exposure": -1,
            "reason": "Fuel is a pass-through",
            "updated_at": "2026-11-18T10:00:00+05:30",
        },
    ]
    expose(client, theme_id, "autos", 2, "Cheaper fuel lifts demand")
    changed = expose(client, theme_id, "autos", 1, "Cheaper fuel lifts demand")
    assert changed.json()["exposures"][0]["exposure"] == 1

    removed = client.delete(f"/api/themes/{theme_id}/exposures/power")
    assert [e["sector_code"] for e in removed.json()["exposures"]] == ["autos"]
    assert client.delete(f"/api/themes/{theme_id}/exposures/power").status_code == 404
    assert audit_actions(clean_ops)[2:] == [
        "set_theme_exposure",
        "set_theme_exposure",
        "set_theme_exposure",
        "remove_theme_exposure",
    ]
    with Session(clean_ops) as session:
        change = session.scalars(
            select(AuditLog).where(AuditLog.action == "set_theme_exposure").order_by(AuditLog.id)
        ).all()[-1]
    assert (change.before, change.after) == (
        {"sector_code": "autos", "exposure": 2, "reason": "Cheaper fuel lifts demand"},
        {"sector_code": "autos", "exposure": 1, "reason": "Cheaper fuel lifts demand"},
    )


@pytest.mark.parametrize(
    ("sector", "exposure", "reason", "status"),
    [
        ("power", 0, "No effect", 422),
        ("power", 3, "Too much", 422),
        ("power", 1, "   ", 422),
        ("shipping", 1, "Freight", 404),
    ],
    ids=["zero", "above", "no-reason", "unknown-sector"],
)
def test_an_exposure_out_of_bounds_is_refused(
    client: TestClient,
    parse_id: int,
    clean_ops: Engine,
    sector: str,
    exposure: int,
    reason: str,
    status: int,
) -> None:
    _, body = create(client, parse_id)
    before = audit_actions(clean_ops)

    assert expose(client, body["theme"]["id"], sector, exposure, reason).status_code == status
    assert audit_actions(clean_ops) == before
    assert expose(client, 99, "power", 1).status_code == 404


def test_the_tailwind_sums_counted_strength_times_exposure_over_active_themes(
    client: TestClient, parse_id: int, clock: FakeClock
) -> None:
    crude = create(client, parse_id)[1]["theme"]["id"]  # strength +2
    rates = create(
        client,
        parse_id,
        details={**CRUDE, "title": "Rates rising", "driver": "rates"},
        strength=-1,
        review_by="2026-12-01",
    )[1]["theme"]["id"]
    retired = create(client, parse_id, details={**CRUDE, "title": "Old theme"})[1]["theme"]["id"]
    expose(client, crude, "autos", 2)
    expose(client, crude, "oil_gas", -2)
    expose(client, rates, "autos", 1)
    expose(client, retired, "autos", 2)
    client.put(f"/api/themes/{retired}/status", json={"status": "retired"})
    clock.now = datetime(2026, 12, 2, 4, 30, tzinfo=UTC)  # the rates review has lapsed

    body = client.get("/api/themes/tailwind").json()

    assert body["today"] == "2026-12-02"
    sectors = {sector["sector_code"]: sector for sector in body["sectors"]}
    assert len(body["sectors"]) == 24
    assert body["sectors"][0]["sector_code"] == "banks"
    assert sectors["autos"] == {
        "sector_code": "autos",
        "sector_name": "Autos and auto components",
        "tailwind": "3.5",
        "contributions": [
            {
                "theme_id": crude,
                "title": "Crude oil falling",
                "counted_strength": "2",
                "exposure": 2,
                "contribution": "4",
            },
            {
                "theme_id": rates,
                "title": "Rates rising",
                "counted_strength": "-0.5",
                "exposure": 1,
                "contribution": "-0.5",
            },
        ],
    }
    assert sectors["oil_gas"]["tailwind"] == "-4"
    assert sectors["power"] == {
        "sector_code": "power",
        "sector_name": "Power",
        "tailwind": "0",
        "contributions": [],
    }


def test_a_sector_that_left_the_list_still_shows_with_its_exposure(
    client: TestClient, parse_id: int, clean_ops: Engine
) -> None:
    theme_id = create(client, parse_id, strength=0)[1]["theme"]["id"]
    expose(client, theme_id, "power", -2)
    with clean_ops.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sector (code, name, nse_industry, sort_order) "
                "VALUES ('shipping', 'Shipping', 'Shipping', 99)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO theme_sector_exposure (theme_id, sector_code, exposure, reason, "
                "updated_at) VALUES (:theme, 'shipping', 1, 'Freight', now())"
            ),
            {"theme": theme_id},
        )

    detail = client.get(f"/api/themes/{theme_id}").json()
    assert [e["sector_code"] for e in detail["exposures"]] == ["power", "shipping"]
    sectors = client.get("/api/themes/tailwind").json()["sectors"]
    assert sectors[-1]["sector_name"] == "Shipping"
    power = next(s for s in sectors if s["sector_code"] == "power")
    assert (power["tailwind"], power["contributions"][0]["contribution"]) == ("0", "0")
