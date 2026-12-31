import base64
import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from conftest import FakeClock
from fastapi import APIRouter, FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse import auth
from alphapulse.api import create_app
from alphapulse.auth_api import (
    CSRF_HEADER,
    book_visible,
    require_csrf_header,
    require_portfolio_unlock,
    require_session,
)
from alphapulse.models import AuditLog, AuthSession
from alphapulse.settings import Settings

PASSWORD = "test-password-not-real"
START = datetime(2026, 11, 20, 4, 0, tzinfo=UTC)
CSRF = {CSRF_HEADER: "1"}

# The only routes a logged-out browser may reach.
OPEN_ROUTES = {
    ("GET", "/healthz"),
    ("GET", "/api/auth/state"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
}
# FastAPI's own pages: the schema and its viewers, none under /api.
FRAMEWORK_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
# The routes that return Kushagra's book. Once a portfolio lock is set they also need this
# browser's unlock. A new route in a portfolio router belongs here.
PORTFOLIO_ROUTES = {
    ("GET", "/api/holdings"),
    ("GET", "/api/holdings/{target}/lots"),
    ("GET", "/api/accounts"),
    ("POST", "/api/accounts"),
    ("PATCH", "/api/accounts/{account_id}"),
    ("GET", "/api/transactions"),
    ("POST", "/api/transactions"),
    ("PUT", "/api/transactions/{transaction_id}"),
    ("DELETE", "/api/transactions/{transaction_id}"),
    ("GET", "/api/payouts"),
    ("POST", "/api/payouts"),
    ("PUT", "/api/payouts/{payout_id}"),
    ("DELETE", "/api/payouts/{payout_id}"),
    ("GET", "/api/ledger/instruments"),
    ("GET", "/api/ledger/schemes"),
    ("GET", "/api/corporate-actions"),
    ("GET", "/api/corporate-actions/listed"),
    ("POST", "/api/corporate-actions"),
    ("DELETE", "/api/corporate-actions/{action_id}"),
    ("POST", "/api/ledger/trade-files"),
    ("GET", "/api/cas/imports"),
    ("POST", "/api/cas/imports"),
    ("GET", "/api/tax/realised"),
    ("GET", "/api/tax/realised.csv"),
    ("POST", "/api/tax/preview"),
    ("GET", "/api/tax/profile"),
    ("PUT", "/api/tax/profile"),
    ("GET", "/api/exit-loads"),
    ("GET", "/api/exit-loads/{amfi_code}"),
    ("PUT", "/api/exit-loads/{amfi_code}"),
    ("DELETE", "/api/exit-loads/{amfi_code}"),
    ("GET", "/api/picks/today"),
    ("PUT", "/api/picks/plan/{plan_id}/lines/{isin}/placed"),
    ("POST", "/api/picks/plan/rebuild"),
    ("GET", "/api/rules"),
    ("POST", "/api/rules"),
    ("GET", "/api/rules/events"),
    ("PUT", "/api/rules/{rule_id}"),
    ("DELETE", "/api/rules/{rule_id}"),
    ("GET", "/api/suggestions"),
    ("POST", "/api/suggestions/{suggestion_id}/snooze"),
    ("POST", "/api/suggestions/{suggestion_id}/dismiss"),
    ("POST", "/api/suggestions/{suggestion_id}/act"),
    ("POST", "/api/suggestions/{suggestion_id}/confirm-action"),
    ("GET", "/api/suggestions/alert-channels"),
    ("PUT", "/api/suggestions/alert-channels"),
    ("GET", "/api/connections"),
    ("GET", "/api/raw-artifacts"),
    ("GET", "/api/raw-artifacts/{artifact_id}"),
    ("GET", "/api/raw-artifacts/{artifact_id}/content"),
    ("GET", "/api/audit-log"),
    ("POST", "/api/trendcalm/advice"),
    ("GET", "/api/today"),
    ("GET", "/api/positions"),
    ("GET", "/api/overview"),
    ("GET", "/api/mutual-funds/advice"),
    ("PUT", "/api/mutual-funds/goals/{bucket}"),
    ("PUT", "/api/mutual-funds/holdings/{account_id}/{amfi_code}/bucket"),
}
# Routes anyone logged in may read that could name a holding, so they read the lock and leave
# it out. Each has a test of what it leaves out.
REDACTING_ROUTES = {
    ("GET", "/api/picks"),
    ("GET", "/api/picks/conviction"),
    ("GET", "/api/news"),
    ("GET", "/api/live"),
    ("GET", "/api/watchlist/instruments"),
    ("GET", "/api/instruments/etfs"),
    ("PUT", "/api/instruments/{isin}/tracking"),
    ("DELETE", "/api/instruments/{isin}/tracking"),
}
NO_LOCK = {"portfolio_lock_set": False, "portfolio_unlocked": False, "unlocked_until": None}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(START, step=timedelta(0))


@pytest.fixture
def app(clean_ops: Engine, clock: FakeClock) -> FastAPI:
    return create_app(Settings(auth_cookie_secure=False), clock=clock)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, headers=CSRF) as client:
        yield client


def set_password(engine: Engine, password: str = PASSWORD) -> None:
    with Session(engine) as db:
        auth.set_password(db, password, START, via="terminal")


def log_in(client: TestClient, password: str = PASSWORD) -> int:
    return client.post("/api/auth/login", json={"password": password}).status_code


def audit(engine: Engine) -> list[AuditLog]:
    with Session(engine) as db:
        return list(db.scalars(select(AuditLog).order_by(AuditLog.id)))


def sessions(engine: Engine) -> list[AuthSession]:
    with Session(engine) as db:
        return list(db.scalars(select(AuthSession).order_by(AuthSession.id)))


# Hashing


@pytest.mark.full_scrypt
def test_a_hash_names_scrypt_and_its_parameters_and_verifies_only_its_password() -> None:
    encoded = auth.hash_password(PASSWORD)

    scheme, params, salt, key = encoded.split("$")
    assert (scheme, params) == ("scrypt", "n=32768,r=8,p=1")
    assert (len(base64.b64decode(salt)), len(base64.b64decode(key))) == (16, 64)
    assert auth.verify_password(PASSWORD, encoded)
    assert not auth.verify_password(PASSWORD + "x", encoded)
    assert not auth.verify_password(PASSWORD.upper(), encoded)


def test_the_same_password_hashes_differently_each_time() -> None:
    assert auth.hash_password(PASSWORD) != auth.hash_password(PASSWORD)


# With no password set


def test_with_no_password_every_protected_route_refuses_with_what_to_run(
    client: TestClient,
) -> None:
    client.cookies.set(auth.COOKIE_NAME, "forged")
    for response in (client.get("/api/jobs"), client.post("/api/themes", json={})):
        assert response.status_code == 503
        assert response.json() == {"detail": auth.NO_PASSWORD}
    assert "alphapulse auth set-password" in auth.NO_PASSWORD


def test_with_no_password_login_refuses_and_the_state_says_so(client: TestClient) -> None:
    response = client.post("/api/auth/login", json={"password": PASSWORD})

    assert (response.status_code, response.json()) == (503, {"detail": auth.NO_PASSWORD})
    assert client.get("/api/auth/state").json() == {
        "password_set": False,
        "authenticated": False,
        **NO_LOCK,
    }


def test_health_answers_without_a_session(client: TestClient) -> None:
    assert client.get("/healthz").status_code == 200


# Logging in


def test_a_protected_route_needs_a_session(clean_ops: Engine, client: TestClient) -> None:
    set_password(clean_ops)

    assert client.get("/api/jobs").status_code == 401
    client.cookies.set(auth.COOKIE_NAME, "not-a-session")
    response = client.get("/api/jobs")
    assert (response.status_code, response.json()) == (401, {"detail": "Log in to continue."})
    assert client.get("/api/auth/state").json() == {
        "password_set": True,
        "authenticated": False,
        **NO_LOCK,
    }


def test_logging_in_sets_a_strict_http_only_cookie_and_opens_the_api(
    clean_ops: Engine, client: TestClient
) -> None:
    set_password(clean_ops)

    response = client.post("/api/auth/login", json={"password": PASSWORD})

    assert response.status_code == 204
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{auth.COOKIE_NAME}=")
    for attribute in ("HttpOnly", "Max-Age=2592000", "Path=/", "SameSite=strict"):
        assert attribute in cookie
    assert "Secure" not in cookie
    assert client.get("/api/jobs").status_code == 200
    assert client.get("/api/auth/state").json() == {
        "password_set": True,
        "authenticated": True,
        **NO_LOCK,
    }


def test_only_the_tokens_hash_is_stored(clean_ops: Engine, client: TestClient) -> None:
    set_password(clean_ops)
    log_in(client)
    token = client.cookies[auth.COOKIE_NAME]

    [stored] = sessions(clean_ops)

    assert len(base64.urlsafe_b64decode(token + "=")) == 32
    assert stored.token_sha256 == hashlib.sha256(token.encode()).digest()
    assert (stored.created_at, stored.last_seen_at) == (START, START)
    assert stored.expires_at == START + timedelta(days=30)


def test_the_cookie_is_secure_by_default(clean_ops: Engine, clock: FakeClock) -> None:
    set_password(clean_ops)
    app = create_app(Settings(), clock=clock)
    with TestClient(app, base_url="https://testserver", headers=CSRF) as client:
        response = client.post("/api/auth/login", json={"password": PASSWORD})
        assert "Secure" in response.headers["set-cookie"]
        assert client.get("/api/jobs").status_code == 200


def test_a_wrong_password_is_refused_and_audited_without_the_password(
    clean_ops: Engine, client: TestClient
) -> None:
    set_password(clean_ops)

    response = client.post(
        "/api/auth/login",
        json={"password": "guess-number-one"},
        headers={"x-forwarded-for": "100.64.0.7"},
    )

    assert (response.status_code, response.json()) == (401, {"detail": "Wrong password."})
    assert "set-cookie" not in response.headers
    [failed] = [entry for entry in audit(clean_ops) if entry.action == "auth.login_failed"]
    assert failed.after == {
        "client": "testclient",
        "forwarded_for": "100.64.0.7",
        "source": "testclient",
        "failures": 1,
    }
    logged = json.dumps([entry.after for entry in audit(clean_ops)])
    assert "guess-number-one" not in logged
    assert PASSWORD not in logged
    assert "scrypt" not in logged


@pytest.mark.parametrize(
    "body",
    [
        b'{"password": ""}',
        b'{"password": "' + b"p" * 1025 + b'"}',
        b'{"password": "secret-guess-1", "remember": true}',
        b"secret-guess-2",
    ],
    ids=["empty", "too long", "extra field", "not json"],
)
def test_a_malformed_login_gets_one_fixed_answer(
    clean_ops: Engine, client: TestClient, body: bytes
) -> None:
    set_password(clean_ops)

    response = client.post(
        "/api/auth/login", content=body, headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert response.json() == {"detail": 'Send JSON of the form {"password": "..."}.'}
    assert [entry.action for entry in audit(clean_ops)] == ["auth.password_set"]


# The throttle

KUSHAGRA = "203.0.113.99"
STRANGER = "198.51.100.7"


@contextmanager
def browser(app: FastAPI, address: str) -> Iterator[TestClient]:
    """A browser at `address` as the deployed chain delivers it: through vite preview on
    loopback, which passes on the X-Forwarded-For that Caddy set to the address it saw.
    """
    headers = {**CSRF, "x-forwarded-for": address}
    with TestClient(app, headers=headers, client=("127.0.0.1", 50000)) as client:
        yield client


def test_five_failures_refuse_an_address_until_the_oldest_is_fifteen_minutes_old(
    clean_ops: Engine, app: FastAPI, clock: FakeClock
) -> None:
    set_password(clean_ops)

    with browser(app, KUSHAGRA) as client:
        assert [log_in(client, f"wrong-guess-{n}") for n in range(4)] == [401] * 4
        clock.now += timedelta(minutes=10)
        fifth = client.post("/api/auth/login", json={"password": "wrong-guess-5"})
        assert fifth.status_code == 429
        assert fifth.json() == {"detail": "Too many failed logins. Try again in 5 minutes."}
        assert fifth.headers["retry-after"] == "300"

        clock.now += timedelta(minutes=4, seconds=30)
        refused = client.post("/api/auth/login", json={"password": PASSWORD})
        assert refused.status_code == 429
        assert refused.json() == {"detail": "Too many failed logins. Try again in 1 minute."}
        assert refused.headers["retry-after"] == "30"
        assert client.get("/api/jobs").status_code == 401

        clock.now += timedelta(seconds=30)
        assert log_in(client) == 204
        assert client.get("/api/jobs").status_code == 200


def test_a_strangers_failures_never_refuse_kushagras_address(
    clean_ops: Engine, app: FastAPI
) -> None:
    set_password(clean_ops)

    with browser(app, STRANGER) as stranger:
        assert [log_in(stranger, f"wrong-guess-{n}") for n in range(6)] == [401] * 4 + [429] * 2
        assert log_in(stranger) == 429

    with browser(app, KUSHAGRA) as kushagra:
        assert log_in(kushagra) == 204
        assert kushagra.get("/api/jobs").status_code == 200


def test_x_forwarded_for_counts_only_from_a_local_proxy(clean_ops: Engine, app: FastAPI) -> None:
    """A client that reaches the api itself cannot name Kushagra's address to frame him, nor a
    fresh one each try to dodge its own count.
    """
    set_password(clean_ops)

    for n in range(5):
        headers = {**CSRF, "x-forwarded-for": KUSHAGRA if n % 2 else f"192.0.2.{n}"}
        with TestClient(app, headers=headers, client=(STRANGER, 40000 + n)) as direct:
            log_in(direct, f"wrong-guess-{n}")

    with TestClient(app, headers=CSRF, client=(STRANGER, 50000)) as direct:
        assert log_in(direct) == 429
    with browser(app, KUSHAGRA) as kushagra:
        assert log_in(kushagra) == 204


def test_behind_a_local_proxy_the_address_it_saw_counts_not_what_the_client_wrote(
    clean_ops: Engine, app: FastAPI
) -> None:
    set_password(clean_ops)

    with browser(app, f"{KUSHAGRA}, {STRANGER}") as stranger:
        for n in range(5):
            log_in(stranger, f"wrong-guess-{n}")
        assert log_in(stranger) == 429

    with browser(app, KUSHAGRA) as kushagra:
        assert log_in(kushagra) == 204
    [lock_out] = [entry for entry in audit(clean_ops) if entry.action == "auth.locked_out"]
    assert lock_out.after is not None
    assert (lock_out.after["client"], lock_out.after["source"]) == (STRANGER, STRANGER)


def test_an_ipv6_address_counts_as_its_slash_64(clean_ops: Engine, app: FastAPI) -> None:
    set_password(clean_ops)

    for n in range(5):
        with browser(app, f"2001:db8:1:2::{n + 1}") as client:
            log_in(client, f"wrong-guess-{n}")

    with browser(app, "2001:db8:1:2:ffff::1") as same_block:
        assert log_in(same_block) == 429
    with browser(app, "2001:db8:1:3::1") as next_block:
        assert log_in(next_block) == 204


def test_the_lock_out_survives_a_restart(clean_ops: Engine, clock: FakeClock) -> None:
    set_password(clean_ops)
    settings = Settings(auth_cookie_secure=False)

    with browser(create_app(settings, clock=clock), STRANGER) as stranger:
        for n in range(5):
            log_in(stranger, f"wrong-guess-{n}")

    restarted = create_app(settings, clock=clock)
    with browser(restarted, STRANGER) as stranger:
        assert log_in(stranger) == 429
    with browser(restarted, KUSHAGRA) as kushagra:
        assert log_in(kushagra) == 204


def test_a_lock_out_is_audited_with_the_client_and_its_end(
    clean_ops: Engine, client: TestClient, clock: FakeClock
) -> None:
    set_password(clean_ops)
    for n in range(5):
        log_in(client, f"wrong-guess-{n}")
    log_in(client)

    actions = [entry.action for entry in audit(clean_ops)]
    assert actions == ["auth.password_set"] + ["auth.login_failed"] * 5 + ["auth.locked_out"]
    locked = audit(clean_ops)[-1]
    assert locked.after == {
        "client": "testclient",
        "forwarded_for": None,
        "source": "testclient",
        "until": (START + timedelta(minutes=15)).isoformat(),
    }


def test_failures_older_than_fifteen_minutes_do_not_count(
    clean_ops: Engine, client: TestClient, clock: FakeClock
) -> None:
    set_password(clean_ops)
    for n in range(4):
        log_in(client, f"wrong-guess-{n}")

    clock.now += timedelta(minutes=15)
    assert log_in(client, "wrong-guess-late") == 401
    assert [log_in(client, f"wrong-guess-again-{n}") for n in range(4)] == [401, 401, 401, 429]


def test_a_success_clears_the_failure_count(
    clean_ops: Engine, client: TestClient, clock: FakeClock
) -> None:
    set_password(clean_ops)
    for n in range(4):
        log_in(client, f"wrong-guess-{n}")

    assert log_in(client) == 204
    assert [log_in(client, f"wrong-guess-after-{n}") for n in range(5)] == [401] * 4 + [429]


def test_after_a_lock_out_ends_the_count_starts_again(
    clean_ops: Engine, client: TestClient, clock: FakeClock
) -> None:
    set_password(clean_ops)
    for n in range(5):
        log_in(client, f"wrong-guess-{n}")

    clock.now += timedelta(minutes=15)
    assert [log_in(client, f"wrong-guess-after-{n}") for n in range(5)] == [401] * 4 + [429]


# Sessions


def test_a_session_slides_at_most_once_an_hour(
    clean_ops: Engine, client: TestClient, clock: FakeClock
) -> None:
    set_password(clean_ops)
    log_in(client)

    clock.now = START + timedelta(minutes=59)
    quiet = client.get("/api/jobs")
    assert quiet.status_code == 200
    assert "set-cookie" not in quiet.headers
    assert sessions(clean_ops)[0].last_seen_at == START

    clock.now = START + timedelta(hours=1)
    renewed = client.get("/api/jobs")
    assert renewed.status_code == 200
    assert "Max-Age=2592000" in renewed.headers["set-cookie"]
    [stored] = sessions(clean_ops)
    assert stored.last_seen_at == START + timedelta(hours=1)
    assert stored.expires_at == START + timedelta(hours=1, days=30)

    clock.now = START + timedelta(hours=1, days=30) - timedelta(seconds=1)
    assert client.get("/api/jobs").status_code == 200


def test_an_unused_session_expires_after_thirty_days(
    clean_ops: Engine, client: TestClient, clock: FakeClock
) -> None:
    set_password(clean_ops)
    log_in(client)
    token = client.cookies[auth.COOKIE_NAME]

    clock.now = START + timedelta(days=30)
    client.cookies.set(auth.COOKIE_NAME, token)
    assert client.get("/api/jobs").status_code == 401
    assert sessions(clean_ops) == []


def test_logging_in_again_replaces_this_browsers_session(
    clean_ops: Engine, client: TestClient
) -> None:
    set_password(clean_ops)
    log_in(client)
    first = client.cookies[auth.COOKIE_NAME]

    log_in(client)

    assert client.cookies[auth.COOKIE_NAME] != first
    [stored] = sessions(clean_ops)
    assert stored.token_sha256 == hashlib.sha256(client.cookies[auth.COOKIE_NAME].encode()).digest()


def test_logging_out_ends_the_session_and_clears_the_cookie(
    clean_ops: Engine, client: TestClient
) -> None:
    set_password(clean_ops)
    log_in(client)
    token = client.cookies[auth.COOKIE_NAME]

    response = client.post("/api/auth/logout")

    assert response.status_code == 204
    assert f'{auth.COOKIE_NAME}=""' in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert sessions(clean_ops) == []
    client.cookies.set(auth.COOKIE_NAME, token)
    assert client.get("/api/jobs").status_code == 401
    assert [entry.action for entry in audit(clean_ops)][-1] == "auth.logout"


def test_logging_out_with_no_session_still_answers(clean_ops: Engine, client: TestClient) -> None:
    set_password(clean_ops)
    assert client.post("/api/auth/logout").status_code == 204


def test_log_out_everywhere_ends_every_session(
    clean_ops: Engine, app: FastAPI, client: TestClient
) -> None:
    set_password(clean_ops)
    log_in(client)
    with TestClient(app, headers=CSRF) as phone:
        log_in(phone)
        assert phone.get("/api/jobs").status_code == 200

        response = client.post("/api/auth/logout-everywhere")

        assert response.status_code == 204
        assert phone.get("/api/jobs").status_code == 401
    assert client.get("/api/jobs").status_code == 401
    assert sessions(clean_ops) == []
    assert audit(clean_ops)[-1].action == "auth.logout_everywhere"
    assert audit(clean_ops)[-1].after == {
        "client": "testclient",
        "forwarded_for": None,
        "sessions_ended": 2,
    }


def test_log_out_everywhere_needs_a_session(clean_ops: Engine, client: TestClient) -> None:
    set_password(clean_ops)
    log_in(client)
    with TestClient(client.app, headers=CSRF) as stranger:
        assert stranger.post("/api/auth/logout-everywhere").status_code == 401
    assert len(sessions(clean_ops)) == 1


def test_setting_a_new_password_ends_every_session(clean_ops: Engine, client: TestClient) -> None:
    set_password(clean_ops)
    log_in(client)

    set_password(clean_ops, "another-test-password")

    assert client.get("/api/jobs").status_code == 401
    assert log_in(client) == 401
    assert log_in(client, "another-test-password") == 204


# Cross-site requests


@pytest.mark.parametrize("header", [None, "0", "true"], ids=["missing", "zero", "other value"])
def test_an_unsafe_method_without_the_csrf_header_is_refused(
    clean_ops: Engine, app: FastAPI, header: str | None
) -> None:
    set_password(clean_ops)
    with TestClient(app, headers=CSRF) as client:
        log_in(client)
        headers = {} if header is None else {CSRF_HEADER: header}
        del client.headers[CSRF_HEADER]
        for method, path in [
            ("POST", "/api/auth/login"),
            ("POST", "/api/auth/logout"),
            ("POST", "/api/themes"),
            ("PUT", "/api/calendar/days/2026-12-25"),
            ("DELETE", "/api/calendar/days/2026-12-25"),
            ("PUT", "/api/sectors/allocation"),
            ("DELETE", "/api/sectors/banks/activity-series"),
        ]:
            response = client.request(method, path, headers=headers, json={})
            assert response.status_code == 403, (method, path)
            assert response.json() == {
                "detail": f"A request that changes something needs `{CSRF_HEADER}: 1`."
            }
        assert client.get("/api/jobs", headers=headers).status_code == 200
        assert len(sessions(clean_ops)) == 1


# Every route is guarded


def _calls(dependant: Dependant) -> Iterator[object]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


def gates(app: FastAPI) -> dict[tuple[str, str], set[object]]:
    """Each (method, path) with every dependency it runs under. Routes are walked with the
    dependencies their routers were included with, which `app.routes` alone does not show.
    """
    found: dict[tuple[str, str], set[object]] = {}
    walked: set[str] = set()
    for route in iter_route_contexts(app.routes):
        if not isinstance(route.original_route, APIRoute):
            assert route.path in FRAMEWORK_PATHS
            continue
        assert route.path is not None
        walked.add(route.path)
        calls = set(_calls(route.dependant))
        assert require_csrf_header in calls, route.path
        for method in route.methods or ():
            found[method, route.path] = calls
    assert walked == set(app.openapi()["paths"]), "the walk missed a route"
    return found


def unguarded(app: FastAPI) -> set[tuple[str, str]]:
    return {route for route, calls in gates(app).items() if require_session not in calls}


def test_every_route_but_the_open_ones_needs_a_session() -> None:
    assert unguarded(create_app(Settings())) == OPEN_ROUTES


def test_the_portfolio_routes_and_only_they_need_the_unlock() -> None:
    """With the test above, every route is in exactly one class: open to a logged-out browser,
    behind the login, or behind the login and the portfolio unlock.
    """
    found = gates(create_app(Settings()))

    locked = {route for route, calls in found.items() if require_portfolio_unlock in calls}
    assert locked == PORTFOLIO_ROUTES
    assert all(require_session in found[route] for route in locked)


def test_only_the_redacting_routes_read_the_lock_without_needing_the_unlock() -> None:
    found = gates(create_app(Settings()))

    reads = {
        route
        for route, calls in found.items()
        if book_visible in calls and require_portfolio_unlock not in calls
    }
    assert reads == REDACTING_ROUTES


def test_the_route_walk_sees_a_router_included_without_the_gate() -> None:
    app = create_app(Settings())
    forgotten = APIRouter(prefix="/api/forgotten")

    @forgotten.get("/secrets")
    def secrets() -> None: ...

    app.include_router(forgotten)

    assert unguarded(app) == OPEN_ROUTES | {("GET", "/api/forgotten/secrets")}
