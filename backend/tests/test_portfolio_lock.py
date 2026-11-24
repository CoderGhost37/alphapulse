"""The portfolio lock: a second password on the routes that return Kushagra's book, so the
login password can be shared without the book.
"""

import hashlib
import json
import re
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import FakeClock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from ledger_seed import BUY, demat, entry, trade
from picks_seed import bar, groww, ingest, month, standard_rows
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_auth_api import (
    CSRF,
    KUSHAGRA,
    OPEN_ROUTES,
    PASSWORD,
    PORTFOLIO_ROUTES,
    START,
    STRANGER,
    audit,
    browser,
    gates,
    log_in,
    set_password,
)

from alphapulse import auth
from alphapulse.api import create_app
from alphapulse.auth_api import CSRF_HEADER
from alphapulse.clock import IST
from alphapulse.models import (
    AuthCredential,
    Instrument,
    NewsItem,
    NewsItemInstrument,
    PortfolioUnlock,
    RawArtifact,
)
from alphapulse.models.enums import AssetClass, NewsSource, Source
from alphapulse.settings import Settings

LOCK = "test-lock"
LOCKED = (423, {"detail": "Unlock the portfolio to see this."})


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


def set_lock(engine: Engine, password: str = LOCK) -> None:
    with Session(engine) as db:
        auth.set_portfolio_lock(db, password, START, via="terminal")


def unlock(client: TestClient, password: str = LOCK) -> int:
    return client.post("/api/auth/portfolio/unlock", json={"password": password}).status_code


def unlocks(engine: Engine) -> list[PortfolioUnlock]:
    with Session(engine) as db:
        return list(db.scalars(select(PortfolioUnlock).order_by(PortfolioUnlock.id)))


def actions(engine: Engine) -> list[str]:
    return [entry.action for entry in audit(engine)]


def book(client: TestClient) -> tuple[int, object]:
    response = client.get("/api/holdings")
    return response.status_code, response.json() if response.status_code == 423 else None


@pytest.fixture
def locked(clean_ops: Engine, client: TestClient) -> TestClient:
    """A logged-in browser, with a portfolio lock set that it has not unlocked."""
    set_password(clean_ops)
    set_lock(clean_ops)
    assert log_in(client) == 204
    return client


# With no lock set


def test_with_no_lock_set_a_login_shows_the_book(clean_ops: Engine, client: TestClient) -> None:
    set_password(clean_ops)
    log_in(client)

    assert client.get("/api/holdings").status_code == 200
    assert client.get("/api/suggestions").status_code == 200
    state = client.get("/api/auth/state").json()
    assert (state["portfolio_lock_set"], state["portfolio_unlocked"]) == (False, False)


def test_with_no_lock_set_an_unlock_says_what_to_run(clean_ops: Engine, client: TestClient) -> None:
    set_password(clean_ops)
    log_in(client)

    response = client.post("/api/auth/portfolio/unlock", json={"password": LOCK})

    assert (response.status_code, response.json()) == (409, {"detail": auth.NO_PORTFOLIO_LOCK})
    assert "alphapulse auth set-portfolio-lock" in auth.NO_PORTFOLIO_LOCK


# Locked


def test_every_portfolio_route_answers_locked_until_this_browser_unlocks(
    locked: TestClient,
) -> None:
    def answers() -> dict[tuple[str, str], int]:
        return {
            (method, path): locked.request(
                method, re.sub(r"\{[^}]+\}", "1", path), json={}
            ).status_code
            for method, path in sorted(PORTFOLIO_ROUTES)
        }

    assert set(answers().values()) == {423}
    assert book(locked) == LOCKED

    assert unlock(locked) == 204

    assert {route: code for route, code in answers().items() if code in (401, 423, 500)} == {}


def test_a_lock_leaves_the_other_routes_to_anyone_logged_in(locked: TestClient) -> None:
    assert locked.get("/api/jobs").status_code == 200
    assert locked.get("/api/tax/rules").status_code == 200
    assert locked.get("/api/watchlist").status_code == 200
    assert locked.get("/api/auth/state").json() == {
        "password_set": True,
        "authenticated": True,
        "portfolio_lock_set": True,
        "portfolio_unlocked": False,
        "unlocked_until": None,
    }


def test_a_logged_out_browser_is_sent_to_log_in_before_it_hears_of_the_lock(
    clean_ops: Engine, client: TestClient
) -> None:
    set_password(clean_ops)
    set_lock(clean_ops)

    assert client.get("/api/holdings").status_code == 401
    assert unlock(client) == 401
    assert client.post("/api/auth/portfolio/lock").status_code == 401


# Unlocking


def test_the_portfolio_password_opens_the_book_for_twelve_hours_in_its_own_cookie(
    clean_ops: Engine, locked: TestClient
) -> None:
    response = locked.post("/api/auth/portfolio/unlock", json={"password": LOCK})

    assert response.status_code == 204
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{auth.PORTFOLIO_COOKIE_NAME}=")
    for attribute in ("HttpOnly", "Max-Age=43200", "Path=/", "SameSite=strict"):
        assert attribute in cookie
    assert "Secure" not in cookie
    assert locked.get("/api/holdings").status_code == 200
    until = (START + timedelta(hours=12)).astimezone(IST).isoformat()
    state = locked.get("/api/auth/state").json()
    assert (state["portfolio_unlocked"], state["unlocked_until"]) == (True, until)
    assert actions(clean_ops)[-1] == "auth.portfolio_unlock"


def test_the_unlock_cookie_is_secure_by_default(clean_ops: Engine, clock: FakeClock) -> None:
    set_password(clean_ops)
    set_lock(clean_ops)
    app = create_app(Settings(), clock=clock)
    with TestClient(app, base_url="https://testserver", headers=CSRF) as client:
        log_in(client)
        response = client.post("/api/auth/portfolio/unlock", json={"password": LOCK})
        assert "Secure" in response.headers["set-cookie"]
        assert client.get("/api/holdings").status_code == 200


def test_only_the_unlock_tokens_hash_is_stored(clean_ops: Engine, locked: TestClient) -> None:
    unlock(locked)
    token = locked.cookies[auth.PORTFOLIO_COOKIE_NAME]

    [stored] = unlocks(clean_ops)

    assert stored.token_sha256 == hashlib.sha256(token.encode()).digest()
    assert stored.expires_at == START + timedelta(hours=12)


def test_using_the_book_does_not_extend_the_unlock(
    clean_ops: Engine, locked: TestClient, clock: FakeClock
) -> None:
    unlock(locked)

    clock.now = START + timedelta(hours=12) - timedelta(seconds=1)
    assert locked.get("/api/holdings").status_code == 200

    clock.now = START + timedelta(hours=12)
    assert book(locked) == LOCKED
    state = locked.get("/api/auth/state").json()
    assert (state["portfolio_unlocked"], state["unlocked_until"]) == (False, None)
    assert locked.get("/api/jobs").status_code == 200


def test_the_login_password_does_not_unlock(clean_ops: Engine, locked: TestClient) -> None:
    response = locked.post(
        "/api/auth/portfolio/unlock",
        json={"password": PASSWORD},
        headers={"x-forwarded-for": "100.64.0.7"},
    )

    assert (response.status_code, response.json()) == (
        403,
        {"detail": "Wrong portfolio password."},
    )
    assert "set-cookie" not in response.headers
    assert book(locked) == LOCKED
    [failed] = [e for e in audit(clean_ops) if e.action == "auth.portfolio_unlock_failed"]
    assert (failed.actor, failed.after) == (
        "unlock",
        {
            "client": "testclient",
            "forwarded_for": "100.64.0.7",
            "source": "testclient",
            "failures": 1,
        },
    )
    logged = json.dumps([entry.after for entry in audit(clean_ops)])
    assert PASSWORD not in logged
    assert LOCK not in logged


@pytest.mark.parametrize(
    "body",
    [
        b'{"password": ""}',
        b'{"password": "secret-guess-1", "remember": true}',
        b"secret-guess-2",
    ],
    ids=["empty", "extra field", "not json"],
)
def test_a_malformed_unlock_gets_one_fixed_answer(
    clean_ops: Engine, locked: TestClient, body: bytes
) -> None:
    response = locked.post(
        "/api/auth/portfolio/unlock", content=body, headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert response.json() == {"detail": 'Send JSON of the form {"password": "..."}.'}
    assert "auth.portfolio_unlock_failed" not in actions(clean_ops)


def test_an_unlock_without_the_csrf_header_is_refused(locked: TestClient) -> None:
    del locked.headers[CSRF_HEADER]

    assert locked.post("/api/auth/portfolio/unlock", json={"password": LOCK}).status_code == 403
    assert locked.post("/api/auth/portfolio/lock").status_code == 403
    assert book(locked) == LOCKED


# The unlock throttle


def test_five_failed_unlocks_refuse_that_address_for_fifteen_minutes(
    clean_ops: Engine, locked: TestClient, clock: FakeClock
) -> None:
    assert [unlock(locked, f"guess-{n}") for n in range(4)] == [403] * 4
    fifth = locked.post("/api/auth/portfolio/unlock", json={"password": "guess-5"})
    assert fifth.status_code == 429
    assert fifth.json() == {"detail": "Too many failed unlocks. Try again in 15 minutes."}
    assert fifth.headers["retry-after"] == "900"

    clock.now += timedelta(minutes=14, seconds=30)
    refused = locked.post("/api/auth/portfolio/unlock", json={"password": LOCK})
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "30"
    assert book(locked) == LOCKED

    clock.now += timedelta(seconds=30)
    assert unlock(locked) == 204
    assert locked.get("/api/holdings").status_code == 200
    assert actions(clean_ops).count("auth.portfolio_locked_out") == 1


def test_a_guests_failed_unlocks_never_refuse_kushagras_address(
    clean_ops: Engine, app: FastAPI
) -> None:
    set_password(clean_ops)
    set_lock(clean_ops)

    with browser(app, STRANGER) as guest:
        assert log_in(guest) == 204
        assert [unlock(guest, f"guess-{n}") for n in range(5)] == [403] * 4 + [429]
        assert unlock(guest) == 429

    with browser(app, KUSHAGRA) as kushagra:
        assert log_in(kushagra) == 204
        assert unlock(kushagra) == 204
        assert kushagra.get("/api/holdings").status_code == 200


def test_a_login_does_not_clear_the_failed_unlocks(
    clean_ops: Engine, app: FastAPI, locked: TestClient
) -> None:
    for n in range(4):
        unlock(locked, f"guess-{n}")

    with TestClient(app, headers=CSRF) as guest:
        assert log_in(guest) == 204
        assert unlock(guest, "guess-after-login") == 429


def test_failed_unlocks_leave_logins_alone(
    clean_ops: Engine, app: FastAPI, locked: TestClient
) -> None:
    for n in range(5):
        unlock(locked, f"guess-{n}")

    with TestClient(app, headers=CSRF) as phone:
        assert log_in(phone) == 204
        assert phone.get("/api/jobs").status_code == 200


def test_an_unlock_clears_the_failed_unlocks(locked: TestClient) -> None:
    for n in range(4):
        unlock(locked, f"guess-{n}")

    assert unlock(locked) == 204
    assert [unlock(locked, f"guess-after-{n}") for n in range(5)] == [403] * 4 + [429]


# Locking again


def test_locking_ends_this_browsers_unlock_and_clears_its_cookie(
    clean_ops: Engine, locked: TestClient
) -> None:
    unlock(locked)
    token = locked.cookies[auth.PORTFOLIO_COOKIE_NAME]

    response = locked.post("/api/auth/portfolio/lock")

    assert response.status_code == 204
    assert f'{auth.PORTFOLIO_COOKIE_NAME}=""' in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert unlocks(clean_ops) == []
    locked.cookies.set(auth.PORTFOLIO_COOKIE_NAME, token)
    assert book(locked) == LOCKED
    assert locked.get("/api/jobs").status_code == 200
    assert actions(clean_ops)[-1] == "auth.portfolio_lock"


def test_locking_with_no_unlock_still_answers(clean_ops: Engine, locked: TestClient) -> None:
    assert locked.post("/api/auth/portfolio/lock").status_code == 204
    assert "auth.portfolio_lock" not in actions(clean_ops)


def test_locking_one_browser_leaves_another_unlocked(
    clean_ops: Engine, app: FastAPI, locked: TestClient
) -> None:
    unlock(locked)
    with TestClient(app, headers=CSRF) as phone:
        log_in(phone)
        unlock(phone)

        locked.post("/api/auth/portfolio/lock")

        assert phone.get("/api/holdings").status_code == 200
    assert book(locked) == LOCKED


def test_unlocking_again_replaces_this_browsers_unlock(
    clean_ops: Engine, locked: TestClient
) -> None:
    unlock(locked)
    first = locked.cookies[auth.PORTFOLIO_COOKIE_NAME]

    unlock(locked)

    assert locked.cookies[auth.PORTFOLIO_COOKIE_NAME] != first
    assert len(unlocks(clean_ops)) == 1


# The unlock ends with its session


def test_logging_out_ends_the_unlock_and_clears_both_cookies(
    clean_ops: Engine, locked: TestClient
) -> None:
    unlock(locked)
    token = locked.cookies[auth.PORTFOLIO_COOKIE_NAME]

    response = locked.post("/api/auth/logout")

    cleared = response.headers.get_list("set-cookie")
    assert {cookie.split("=")[0] for cookie in cleared} == {
        auth.COOKIE_NAME,
        auth.PORTFOLIO_COOKIE_NAME,
    }
    assert unlocks(clean_ops) == []
    log_in(locked)
    locked.cookies.set(auth.PORTFOLIO_COOKIE_NAME, token)
    assert book(locked) == LOCKED


def test_log_out_everywhere_ends_every_unlock(
    clean_ops: Engine, app: FastAPI, locked: TestClient
) -> None:
    unlock(locked)
    with TestClient(app, headers=CSRF) as phone:
        log_in(phone)
        unlock(phone)
        assert len(unlocks(clean_ops)) == 2

        phone.post("/api/auth/logout-everywhere")

    assert unlocks(clean_ops) == []


def test_logging_in_again_needs_a_new_unlock(clean_ops: Engine, locked: TestClient) -> None:
    unlock(locked)

    log_in(locked)

    assert unlocks(clean_ops) == []
    assert book(locked) == LOCKED


def test_an_unlock_does_not_carry_to_another_session(
    clean_ops: Engine, app: FastAPI, locked: TestClient
) -> None:
    unlock(locked)
    with TestClient(app, headers=CSRF) as guest:
        log_in(guest)
        guest.cookies.set(auth.PORTFOLIO_COOKIE_NAME, locked.cookies[auth.PORTFOLIO_COOKIE_NAME])

        assert book(guest) == LOCKED
        assert guest.get("/api/auth/state").json()["portfolio_unlocked"] is False
    assert locked.get("/api/holdings").status_code == 200


# Setting and clearing the lock


def test_setting_the_lock_again_ends_every_unlock(clean_ops: Engine, locked: TestClient) -> None:
    unlock(locked)

    set_lock(clean_ops, "another-lock")

    assert book(locked) == LOCKED
    assert unlock(locked) == 403
    assert unlock(locked, "another-lock") == 204
    entry = [e for e in audit(clean_ops) if e.action == "auth.portfolio_lock_set"][-1]
    assert (entry.actor, entry.after) == (
        "cli",
        {"replaced": True, "unlocks_ended": 1, "via": "terminal"},
    )


def test_clearing_the_lock_opens_the_book_to_a_login_again(
    clean_ops: Engine, locked: TestClient
) -> None:
    with Session(clean_ops) as db:
        assert auth.clear_portfolio_lock(db) is True
        assert auth.clear_portfolio_lock(db) is False

    assert locked.get("/api/holdings").status_code == 200
    assert locked.get("/api/auth/state").json()["portfolio_lock_set"] is False
    assert actions(clean_ops)[-1] == "auth.portfolio_lock_cleared"


def test_the_two_passwords_must_differ(clean_ops: Engine) -> None:
    set_password(clean_ops)
    with Session(clean_ops) as db, pytest.raises(auth.PasswordRuleError, match="must differ"):
        auth.set_portfolio_lock(db, PASSWORD, START, via="terminal")

    set_lock(clean_ops, "a-long-portfolio-lock")
    with Session(clean_ops) as db, pytest.raises(auth.PasswordRuleError, match="must differ"):
        auth.set_password(db, "a-long-portfolio-lock", START, via="terminal")
    with Session(clean_ops) as db:
        assert auth.verify_password(PASSWORD, db.get_one(AuthCredential, 1).password_hash)


def test_setting_a_new_login_password_ends_every_unlock(
    clean_ops: Engine, locked: TestClient
) -> None:
    unlock(locked)

    set_password(clean_ops, "another-test-password")

    assert unlocks(clean_ops) == []
    assert log_in(locked, "another-test-password") == 204
    assert book(locked) == LOCKED


# Nothing behind the login alone names a holding

CANARY_ISIN, CANARY_SYMBOL, CANARY_NAME = "INE0CANARY01", "CANARYMILL", "Canary Mills Limited"
# The stream never ends, and tests/test_live_api.py covers what it leaves out.
STREAMS = {"/api/live"}


def hold_the_canary(engine: Engine, store: Path) -> None:
    """A stock no fund holds and no list follows, in his lots and in Groww's latest holdings,
    with a close and a news item Upstox sent for it.
    """
    ingest(engine, store, month("2026-10", standard_rows(40), previous="2026-09"), START)
    with Session(engine) as session:
        canary = Instrument(
            isin=CANARY_ISIN,
            symbol=CANARY_SYMBOL,
            name=CANARY_NAME,
            asset_class=AssetClass.EQUITY,
        )
        session.add(canary)
        session.flush()
        bar(session, canary.id, date(2026, 11, 19), "100", "99", "101")
        trade(session, demat(session), canary.isin, entry(BUY, date(2026, 10, 1), "5", "100"))
        groww(session, date(2026, 11, 19), [(canary.id, "5", "100")])
        artifact = RawArtifact(
            source=Source.UPSTOX, name="news", sha256="c" * 64, content_type="x", size_bytes=0
        )
        session.add(artifact)
        session.flush()
        item = NewsItem(
            source=NewsSource.UPSTOX,
            external_id="canary",
            heading="A mill wins an order",
            link="https://upstox.com/news/canary",
            published_at=START - timedelta(hours=1),
            published_sent=True,
            fetched_at=START,
            raw_artifact_id=artifact.id,
        )
        session.add(item)
        session.flush()
        session.add(NewsItemInstrument(news_item_id=item.id, instrument_id=canary.id))
        session.commit()


def naming_the_canary(app: FastAPI, client: TestClient) -> tuple[set[str], set[str]]:
    """Of the GET routes behind the login alone that need no path parameter: those whose
    answer names the canary, and those that answered 200.
    """
    named, answered = set(), set()
    for (method, path), _ in sorted(gates(app).items()):
        route = (method, path)
        if method != "GET" or "{" in path or path in STREAMS:
            continue
        if route in OPEN_ROUTES or route in PORTFOLIO_ROUTES:
            continue
        response = client.get(path)
        assert response.status_code < 500, path
        if response.status_code == 200:
            answered.add(path)
        if any(word in response.text for word in (CANARY_ISIN, CANARY_SYMBOL, CANARY_NAME)):
            named.add(path)
    return named, answered


def test_no_route_behind_the_login_alone_names_a_stock_he_only_holds(
    clean_ops: Engine, tmp_path: Path, clock: FakeClock
) -> None:
    hold_the_canary(clean_ops, tmp_path)
    set_password(clean_ops)
    app = create_app(Settings(auth_cookie_secure=False, raw_data_dir=tmp_path), clock=clock)
    with TestClient(app, headers=CSRF) as client:
        log_in(client)
        # Before a lock is set a login shows the book, so the sweep can see a name when it is there.
        named, _ = naming_the_canary(app, client)
        assert named == {"/api/news", "/api/watchlist/instruments"}

        set_lock(clean_ops)

        named, answered = naming_the_canary(app, client)
        assert named == set()
        assert len(answered) > 40
        assert {"/api/news", "/api/picks", "/api/feed", "/api/jobs", "/api/watchlist"} <= answered

        unlock(client)

        assert CANARY_ISIN in client.get("/api/picks/today").text
        assert CANARY_ISIN in client.get("/api/news").text
