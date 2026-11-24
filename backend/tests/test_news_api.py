"""`GET /api/news`, over items stored by the real jobs."""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import BUY, demat, entry, trade
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from test_news import NOW, Harness, article, follow, rows

from alphapulse.api import create_app
from alphapulse.models.enums import CandidateState
from alphapulse.news.feeds import FEEDS
from alphapulse.settings import Settings

NEWS = "/api/news"


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    harness = Harness(clean_ops, tmp_path)
    first, second = follow(harness.engine, 2)
    follow(harness.engine, 1, watched=False, state=CandidateState.CANDIDATE, start=2)
    harness.upstox.items = {
        first: [article(1, at=NOW - timedelta(hours=1)), article(2, at=NOW - timedelta(days=8))],
        second: [article(1, at=NOW - timedelta(hours=1)), article(3, at=NOW - timedelta(days=2))],
    }
    rows(harness.run_upstox())
    rows(harness.run_rss())
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def read(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get(NEWS, params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_the_last_7_days_come_newest_first_with_their_names_in_ist(client: TestClient) -> None:
    body = read(client)
    # RBI's releases are stamped that evening, after this clock's morning.
    sources = [i["source"] for i in body["items"]]
    assert sources == ["rbi_press_releases"] * 3 + ["pib_press_releases"] * 3 + ["upstox"] * 2
    headings = [i["heading"] for i in body["items"]]
    assert headings[6:] == ["Story 1", "Story 3"]
    assert body["total"] == 8
    story = body["items"][6]
    assert story["published_at"] == "2026-11-20T09:00:00+05:30"
    assert story["published_sent"] is True
    assert story["link"] == "https://upstox.com/news/story-1"
    assert [n["isin"] for n in story["names"]] == ["INE000000001", "INE000000101"]
    assert body["items"][3]["published_sent"] is False
    assert body["items"][3]["published_at"] == "2026-11-20T10:00:00+05:30"
    assert [s["source"] for s in body["sources"]] == ["upstox"] + [f.source for f in FEEDS]
    assert body["sources"][0]["url"] is None
    followed = [
        (f["symbol"], f["held"], f["watched"], f["candidate_state"]) for f in body["followed"]
    ]
    assert followed == [
        ("CO0", False, True, None),
        ("CO1", False, True, None),
        ("CO2", False, False, "candidate"),
    ]


def test_pages_follow_one_another(client: TestClient) -> None:
    first = read(client, limit=5)
    assert (len(first["items"]), first["next_offset"]) == (5, 5)
    rest = read(client, limit=5, offset=5)
    assert (len(rest["items"]), rest["next_offset"]) == (3, None)
    ids = [i["id"] for i in first["items"] + rest["items"]]
    assert ids == [i["id"] for i in read(client)["items"]]


def test_filters_by_days_source_and_name(client: TestClient) -> None:
    assert [i["heading"] for i in read(client, source="upstox")["items"]] == ["Story 1", "Story 3"]
    longer = read(client, source="upstox", days=10)
    assert [i["heading"] for i in longer["items"]] == ["Story 1", "Story 3", "Story 2"]
    assert [i["heading"] for i in read(client, isin="INE000000001", days=10)["items"]] == [
        "Story 1",
        "Story 2",
    ]
    assert read(client, isin="INE000000201")["items"] == []
    assert [i["heading"] for i in read(client, source="rbi_press_releases")["items"]] == [
        "Conversion/Switch of State Government Securities",
        "RBI to conduct 4-day Variable Rate Repo (VRR) auction under LAF on November 23, 2026",
        "RBI imposes monetary penalty on Fusion Finance Limited",
    ]


def test_an_unknown_name_is_not_found_and_bad_filters_are_refused(client: TestClient) -> None:
    assert client.get(NEWS, params={"isin": "INE999999901"}).status_code == 404
    for params in ({"isin": "RELIANCE"}, {"days": 0}, {"days": 91}, {"source": "twitter"}):
        assert client.get(NEWS, params=params).status_code == 422


def test_a_locked_portfolio_hides_the_names_followed_only_because_they_are_held(
    clean_ops: Engine, tmp_path: Path
) -> None:
    harness = Harness(clean_ops, tmp_path)
    [watched] = follow(harness.engine, 1)
    [held] = follow(harness.engine, 1, watched=False, start=1)
    with Session(harness.engine) as session, session.begin():
        bought = entry(BUY, NOW.date() - timedelta(days=30), "5", "100")
        trade(session, demat(session), held, bought)
    harness.upstox.items = {
        watched: [article(1, at=NOW - timedelta(hours=1))],
        held: [article(1, at=NOW - timedelta(hours=1)), article(2, at=NOW - timedelta(hours=2))],
    }
    rows(harness.run_upstox())
    rows(harness.run_rss())
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        shown = read(client, source="upstox")
        assert [i["heading"] for i in shown["items"]] == ["Story 1", "Story 2"]
        assert [(f["isin"], f["held"]) for f in shown["followed"]] == [
            (watched, False),
            (held, True),
        ]
        everything = read(client)["total"]

        lock_portfolio(clean_ops)

        locked = read(client, source="upstox")
        assert [i["heading"] for i in locked["items"]] == ["Story 1"]
        assert [n["isin"] for n in locked["items"][0]["names"]] == [watched]
        assert locked["total"] == 1
        assert [(f["isin"], f["held"]) for f in locked["followed"]] == [(watched, None)]
        assert read(client, isin=held, days=10)["items"] == []
        assert [i["heading"] for i in read(client, isin=watched)["items"]] == ["Story 1"]
        # The official feeds name no one, so they stay whole.
        assert read(client)["total"] == everything - 1
        assert held not in client.get(NEWS).text
