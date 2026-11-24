"""A test client for routes behind the login. It lifts the session gate and sends the CSRF
header, so a test exercises its own route; tests/test_auth_api.py tests the gate itself.
"""

from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse import auth
from alphapulse.auth_api import CSRF_HEADER, require_session


def api_client(app: FastAPI) -> TestClient:
    app.dependency_overrides[require_session] = lambda: None
    return TestClient(app, headers={CSRF_HEADER: "1"})


def lock_portfolio(engine: Engine) -> None:
    """Sets a portfolio lock, which no `api_client` has unlocked. Until this is called a test's
    client sees the book, as a login does before any lock is set.
    """
    with Session(engine) as db:
        auth.set_portfolio_lock(db, "test-lock", datetime.now(UTC), via="terminal")
