import json
from pathlib import Path

from fastapi.testclient import TestClient

from alphapulse.api import create_app
from alphapulse.settings import Settings

FRONTEND_SCHEMA = Path(__file__).resolve().parents[2] / "frontend" / "src" / "api" / "openapi.json"


def test_healthz_reports_ok_when_database_answers() -> None:
    with TestClient(create_app(Settings())) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_healthz_reports_degraded_when_database_is_down() -> None:
    settings = Settings(database_url="postgresql://alphapulse@127.0.0.1:1/alphapulse")
    with TestClient(create_app(settings)) as client:
        response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "error"}


def test_openapi_schema_lists_healthz() -> None:
    with TestClient(create_app(Settings())) as client:
        schema = client.get("/openapi.json").json()
    assert "/healthz" in schema["paths"]


def test_the_frontend_types_are_generated_from_this_schema() -> None:
    # CI type-checks the frontend against the committed copy, so a stale copy would pass there.
    committed = json.loads(FRONTEND_SCHEMA.read_text())

    assert committed == create_app(Settings()).openapi(), "run `bun run gen:api` in frontend/"
