"""A test client for routes behind the login. It lifts the session gate and sends the CSRF
header, so a test exercises its own route; tests/test_auth_api.py tests the gate itself.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from alphapulse.auth_api import CSRF_HEADER, require_session


def api_client(app: FastAPI) -> TestClient:
    app.dependency_overrides[require_session] = lambda: None
    return TestClient(app, headers={CSRF_HEADER: "1"})
