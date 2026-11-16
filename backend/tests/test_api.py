from fastapi.testclient import TestClient

from alphapulse.api import create_app
from alphapulse.settings import Settings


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
