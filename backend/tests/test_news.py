"""The two news jobs: which names Upstox is asked about, how items are stored and linked, the
official feeds, the cadence and retention. Upstox's items are built here; the feeds are the
live answers of 20 Nov 2026, trimmed.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
from ledger_seed import BUY, SELL, demat, entry, trade
from picks_seed import ingest, month, standard_rows
from picks_seed import instrument as fund_instrument
from picks_seed import isin as fund_isin
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from test_upstox_client import fake_jwt

from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import (
    Candidate,
    Instrument,
    NewsItem,
    NewsItemInstrument,
    RawArtifact,
    WatchlistEntry,
)
from alphapulse.models.enums import (
    AssetClass,
    CandidateState,
    JobStatus,
    NewsSource,
    Source,
    WatchlistBook,
    WatchlistOrigin,
)
from alphapulse.news.feeds import FEED_BY_SOURCE, FEEDS, enabled_feeds, feed_client
from alphapulse.news.jobs import fetch_feeds, fetch_upstox_news
from alphapulse.news.rss import RssError, parse_rss
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox import open_client

NOW = datetime(2026, 11, 20, 10, 0, tzinfo=IST)
FIXTURES = Path(__file__).parent / "fixtures" / "news"
JSON = {"Content-Type": "application/json"}
XML = {"Content-Type": "text/xml"}


def isin(n: int) -> str:
    return f"INE{n:07d}01"


def article(n: int, *, at: datetime = NOW, heading: str | None = None) -> dict[str, object]:
    return {
        "heading": heading or f"Story {n}",
        "summary": f"  What story {n} says.  ",
        "thumbnail": "https://assets.example.com/t.png",
        "article_link": f"https://upstox.com/news/story-{n}",
        "published_time": int(at.timestamp() * 1000),
    }


class Upstox:
    """Answers each request with the stored items of the keys it asks for."""

    def __init__(self) -> None:
        self.items: dict[str, list[dict[str, object]]] = {}
        self.asked: list[list[str]] = []
        self.pages = 1

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        params = dict(part.split("=", 1) for part in request.url.query.decode().split("&"))
        keys = [key.removeprefix("NSE_EQ|") for key in params["instrument_keys"].split(",")]
        self.asked.append(keys)
        data = {f"NSE_EQ|{k}": self.items[k] for k in keys if k in self.items}
        page = {
            "page_number": int(params["page_number"]),
            "page_size": 100,
            "total_records": sum(len(v) for v in data.values()),
            "total_pages": self.pages,
        }
        body = {"status": "success", "data": data, "metadata": {"page": page}}
        return httpx2.Response(200, content=json.dumps(body).encode(), headers=JSON)


class Harness:
    def __init__(self, engine: Engine, tmp_path: Path) -> None:
        self.engine = engine
        self.store = RawStore(tmp_path / "raw")
        self.login = tmp_path / "upstox_analytics_token"
        self.login.write_text(fake_jwt(NOW + timedelta(days=300)))
        self.upstox = Upstox()
        self.feeds: dict[str, Callable[[], httpx2.Response]] = {
            feed.url: (lambda: httpx2.Response(200, content=b"", headers=XML)) for feed in FEEDS
        }
        self.serve_feed(NewsSource.SEBI, "sebi-empty.xml")
        self.serve_feed(NewsSource.RBI_PRESS_RELEASES, "rbi-press-releases.xml")
        self.serve_feed(NewsSource.RBI_NOTIFICATIONS, "sebi-empty.xml")
        self.serve_feed(NewsSource.PIB_PRESS_RELEASES, "pib-press-releases.xml")
        self.fetched: list[str] = []

    def serve_feed(self, source: NewsSource, fixture: str) -> None:
        content = (FIXTURES / fixture).read_bytes()
        self.feeds[FEED_BY_SOURCE[source].url] = lambda: httpx2.Response(
            200, content=content, headers=XML
        )

    def _job(self, name: str, body: Callable[[JobContext], int], at: datetime) -> RunResult:
        clock = FakeClock(at, step=timedelta(0))
        return Runner(self.engine, clock=clock).run_now(
            Job(name, "test", JOBS[name].schedule, body)
        )

    def run_upstox(self, at: datetime = NOW) -> RunResult:
        def body(context: JobContext) -> int:
            settings = Settings(upstox_analytics_token_file=self.login)
            with open_client(
                settings, transport=httpx2.MockTransport(self.upstox), clock=lambda: at
            ) as client:
                return fetch_upstox_news(context, client, self.store)

        return self._job("news_upstox", body, at)

    def run_rss(self, at: datetime = NOW) -> RunResult:
        def answer(request: httpx2.Request) -> httpx2.Response:
            self.fetched.append(str(request.url))
            return self.feeds[str(request.url)]()

        def body(context: JobContext) -> int:
            with feed_client(httpx2.MockTransport(answer)) as http:
                return fetch_feeds(context, http, self.store)

        return self._job("news_rss", body, at)

    def items(self, source: NewsSource | None = None) -> list[NewsItem]:
        with Session(self.engine) as session:
            statement = select(NewsItem).order_by(NewsItem.published_at.desc(), NewsItem.id)
            if source is not None:
                statement = statement.where(NewsItem.source == source)
            return list(session.scalars(statement))

    def links(self) -> set[tuple[str, str]]:
        with Session(self.engine) as session:
            found = session.execute(
                select(NewsItem.heading, Instrument.isin)
                .join(NewsItemInstrument, NewsItemInstrument.news_item_id == NewsItem.id)
                .join(Instrument, Instrument.id == NewsItemInstrument.instrument_id)
            )
            return {(heading, isin) for heading, isin in found}

    def count(self, model: type[RawArtifact]) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def rows(result: RunResult) -> int:
    assert result.status is JobStatus.SUCCEEDED, result.error
    assert result.rows_changed is not None
    return result.rows_changed


def follow(
    engine: Engine,
    count: int,
    *,
    watched: bool = True,
    removed: bool = False,
    state: CandidateState | None = None,
    start: int = 0,
) -> list[str]:
    """Instruments `start` to `start + count`, watched or with a candidate state."""
    with Session(engine) as session:
        for n in range(start, start + count):
            company = Instrument(
                isin=isin(n), symbol=f"CO{n}", name=f"Company {n}", asset_class=AssetClass.EQUITY
            )
            session.add(company)
            session.flush()
            if watched:
                session.add(
                    WatchlistEntry(
                        instrument_id=company.id,
                        book=WatchlistBook.LONG_TERM,
                        origin=WatchlistOrigin.MANUAL,
                        added_at=NOW - timedelta(days=2),
                        removed_at=NOW - timedelta(days=1) if removed else None,
                    )
                )
            if state is not None:
                session.add(
                    Candidate(
                        instrument_id=company.id,
                        state=state,
                        started_at=NOW - timedelta(days=3),
                        changed_at=NOW - timedelta(days=3),
                        reject_reason="Too dear." if state is CandidateState.REJECTED else None,
                    )
                )
        session.commit()
    return [isin(n) for n in range(start, start + count)]


def test_upstox_is_asked_about_the_watchlist_and_names_in_research_candidate_or_watchlist(
    harness: Harness,
) -> None:
    watched = follow(harness.engine, 2)
    follow(harness.engine, 1, removed=True, start=2)
    researching = follow(
        harness.engine, 1, watched=False, state=CandidateState.RESEARCHING, start=3
    )
    candidate = follow(harness.engine, 1, watched=False, state=CandidateState.CANDIDATE, start=4)
    board = follow(harness.engine, 1, state=CandidateState.WATCHLIST, start=5)
    follow(harness.engine, 1, watched=False, state=CandidateState.REJECTED, start=6)
    follow(harness.engine, 1, watched=False, start=7)

    assert rows(harness.run_upstox()) == 0
    assert harness.upstox.asked == [sorted(watched + researching + candidate + board)]


def test_a_share_with_units_left_is_followed_and_a_sold_out_one_is_not(
    harness: Harness,
) -> None:
    held, sold = follow(harness.engine, 2, watched=False)
    with Session(harness.engine) as session, session.begin():
        account = demat(session)
        trade(session, account, held, entry(BUY, NOW.date() - timedelta(days=30), "5", "100"))
        trade(session, account, sold, entry(BUY, NOW.date() - timedelta(days=30), "5", "100"))
        trade(session, account, sold, entry(SELL, NOW.date() - timedelta(days=2), "5", "110"))

    assert rows(harness.run_upstox()) == 0
    assert harness.upstox.asked == [[held]]


def test_a_fund_pick_down_to_rank_35_is_followed_though_neither_held_nor_watched(
    harness: Harness, tmp_path: Path
) -> None:
    with Session(harness.engine) as session:
        for i in (1, 35, 36):
            fund_instrument(session, i)
        session.commit()
    ingest(harness.engine, tmp_path / "funds", month("2026-10", standard_rows()), NOW)

    assert rows(harness.run_upstox()) == 0
    assert harness.upstox.asked == [[fund_isin(1), fund_isin(35)]]


def test_names_go_thirty_to_a_call_and_every_page_is_read(harness: Harness) -> None:
    followed = follow(harness.engine, 61)
    harness.upstox.pages = 2
    rows(harness.run_upstox())
    assert [len(keys) for keys in harness.upstox.asked] == [30, 30, 30, 30, 1, 1]
    assert harness.upstox.asked[0] == harness.upstox.asked[1] == followed[:30]
    assert harness.upstox.asked[4] == followed[60:]


def test_no_followed_name_asks_nothing(harness: Harness) -> None:
    follow(harness.engine, 1, watched=False)
    assert rows(harness.run_upstox()) == 0
    assert harness.upstox.asked == []


def test_items_are_stored_as_sent_once_and_a_rerun_writes_nothing(harness: Harness) -> None:
    first, second = follow(harness.engine, 2)
    harness.upstox.items = {first: [article(1), article(2, at=NOW - timedelta(days=3))]}
    harness.upstox.items[second] = [article(3)]

    assert rows(harness.run_upstox()) == 6
    stored = harness.items()
    assert [(i.heading, i.summary, i.published_sent) for i in stored] == [
        ("Story 1", "What story 1 says.", True),
        ("Story 3", "What story 3 says.", True),
        ("Story 2", "What story 2 says.", True),
    ]
    assert stored[0].external_id == stored[0].link == "https://upstox.com/news/story-1"
    assert stored[0].published_at == NOW
    assert stored[0].fetched_at == NOW
    assert harness.links() == {("Story 1", first), ("Story 2", first), ("Story 3", second)}

    assert rows(harness.run_upstox(NOW + timedelta(minutes=30))) == 0
    assert len(harness.items()) == 3
    assert harness.count(RawArtifact) == 1


def test_one_article_for_several_names_is_one_item_linked_to_each(harness: Harness) -> None:
    first, second, third = follow(harness.engine, 3)
    harness.upstox.items = {first: [article(1)], second: [article(1)]}
    assert rows(harness.run_upstox()) == 3
    assert harness.links() == {("Story 1", first), ("Story 1", second)}

    # Later Upstox lists it under a third name too, with a corrected heading.
    harness.upstox.items[third] = [article(1, heading="Story 1, corrected")]
    harness.upstox.items[first] = harness.upstox.items[second] = [
        article(1, heading="Story 1, corrected")
    ]
    assert rows(harness.run_upstox(NOW + timedelta(hours=1))) == 2
    (item,) = harness.items()
    assert item.fetched_at == NOW
    assert harness.links() == {("Story 1, corrected", n) for n in (first, second, third)}


def test_items_past_90_days_are_swept_and_never_stored(harness: Harness) -> None:
    (name,) = follow(harness.engine, 1)
    harness.upstox.items = {name: [article(1), article(2, at=NOW - timedelta(days=89))]}
    assert rows(harness.run_upstox()) == 4
    rows(harness.run_rss())

    later = NOW + timedelta(days=2)
    harness.upstox.items = {name: [article(3, at=later - timedelta(days=91))]}
    assert rows(harness.run_upstox(later)) == 1
    assert [i.heading for i in harness.items(NewsSource.UPSTOX)] == ["Story 1"]
    assert harness.links() == {("Story 1", name)}
    # Upstox's sweep leaves the feeds' items to their own job.
    assert len(harness.items(NewsSource.RBI_PRESS_RELEASES)) == 3


def test_upstox_runs_every_30_minutes_in_session_hours_on_weekdays_and_hourly_otherwise() -> None:
    def slots(name: str, start: datetime, count: int) -> list[str]:
        trigger, at, found = JOBS[name].trigger, start, []
        for _ in range(count):
            slot = trigger.get_next_fire_time(None, at)
            assert slot is not None
            found.append(slot.astimezone(IST).strftime("%a %H:%M"))
            at = slot + timedelta(seconds=1)
        return found

    friday = datetime(2026, 11, 20, 8, 1, tzinfo=IST)
    assert slots("news_upstox", friday, 17) == [
        *(f"Fri {h:02d}:{m:02d}" for h in range(9, 16) for m in (0, 30)),
        "Fri 16:00",
        "Fri 17:00",
        "Fri 18:00",
    ]
    saturday = datetime(2026, 11, 21, 8, 1, tzinfo=IST)
    assert slots("news_upstox", saturday, 3) == ["Sat 09:00", "Sat 10:00", "Sat 11:00"]
    assert slots("news_rss", friday, 3) == ["Fri 08:15", "Fri 09:15", "Fri 10:15"]
    assert not JOBS["news_upstox"].trading_days_only
    assert JOBS["news_upstox"].catch_up is None


def test_each_official_feed_is_stored_with_its_own_source_and_response(harness: Harness) -> None:
    assert rows(harness.run_rss()) == 6
    assert harness.fetched == [feed.url for feed in FEEDS]

    rbi = harness.items(NewsSource.RBI_PRESS_RELEASES)
    assert [i.published_at for i in rbi] == [
        datetime(2026, 11, 20, 14, 15, tzinfo=UTC),
        datetime(2026, 11, 20, 13, 55, tzinfo=UTC),
        datetime(2026, 11, 20, 12, 5, tzinfo=UTC),
    ]
    first = rbi[0]
    assert first.heading == "Conversion/Switch of State Government Securities"
    assert first.link == first.external_id
    assert first.link == "https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=64017"
    assert first.summary is not None
    assert first.summary.startswith("The following State Governments have announced the ")
    assert "₹10,800 crore" in first.summary
    assert "<" not in first.summary
    assert rbi[2].summary is not None and len(rbi[2].summary) == 1000
    assert rbi[2].summary.endswith("…")

    pib = harness.items(NewsSource.PIB_PRESS_RELEASES)
    assert [(i.published_at, i.published_sent, i.summary) for i in pib] == [(NOW, False, None)] * 3
    assert pib[0].link.startswith("https://pib.gov.in/PressReleaseIframePage.aspx?PRID=")

    with Session(harness.engine) as session:
        kept = session.execute(select(RawArtifact.source, RawArtifact.name)).all()
    assert sorted(kept) == sorted((feed.publisher, f"GET {feed.url}") for feed in FEEDS)
    assert {feed.publisher for feed in FEEDS} == {Source.SEBI, Source.RBI, Source.PIB}


def test_a_feed_rerun_writes_nothing_and_keeps_when_an_undated_item_was_first_seen(
    harness: Harness,
) -> None:
    rows(harness.run_rss())
    assert rows(harness.run_rss(NOW + timedelta(hours=1))) == 0
    assert {i.published_at for i in harness.items(NewsSource.PIB_PRESS_RELEASES)} == {NOW}


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (
            lambda: httpx2.Response(
                200, content=b"<html>Just a moment...</html>", headers={"Content-Type": "text/html"}
            ),
            "sent text/html, not RSS",
        ),
        (
            lambda: httpx2.Response(302, headers={"Location": "https://www.pib.gov.in/x"}),
            "redirected to https://www.pib.gov.in/x, which is not followed",
        ),
        (lambda: httpx2.Response(403, headers=XML), "answered HTTP 403"),
        (
            lambda: httpx2.Response(200, content=b"<html><body/></html>", headers=XML),
            "root is <html>, not an RSS channel",
        ),
    ],
    ids=["challenge page", "redirect", "refused", "not rss"],
)
def test_a_failing_feed_fails_the_run_by_name_and_the_others_are_stored(
    harness: Harness, answer: Callable[[], httpx2.Response], reason: str
) -> None:
    harness.feeds[FEED_BY_SOURCE[NewsSource.PIB_PRESS_RELEASES].url] = answer
    result = harness.run_rss()
    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "3 rows stored; failed: PIB press releases: " in result.error
    assert reason in result.error
    assert len(harness.items(NewsSource.RBI_PRESS_RELEASES)) == 3
    assert harness.items(NewsSource.PIB_PRESS_RELEASES) == []


def test_a_feed_with_a_doctype_is_refused_before_it_is_parsed() -> None:
    feed = b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY a "aaaa">]><rss><channel/></rss>'
    with pytest.raises(RssError, match="DOCTYPE"):
        parse_rss(feed)


def test_an_item_without_a_title_or_a_web_link_is_skipped_and_counted() -> None:
    feed = (
        b"<rss><channel>"
        b"<item><title>Kept</title><link>https://www.sebi.gov.in/a.html</link>"
        b"<guid>sebi-1</guid><pubDate>20 Nov 2026 22:00:06 +0530</pubDate></item>"
        b"<item><title> </title><link>https://www.sebi.gov.in/b.html</link></item>"
        b"<item><title>No web link</title><link>javascript:alert(1)</link></item>"
        b"</channel></rss>"
    )
    items, skipped = parse_rss(feed)
    assert skipped == 2
    (item,) = items
    assert (item.external_id, item.heading, item.summary) == ("sebi-1", "Kept", "")
    assert item.published_at == datetime(2026, 11, 20, 16, 30, 6, tzinfo=UTC)


def test_rbi_feeds_are_read_only_when_enabled() -> None:
    off = enabled_feeds(rbi=False)
    assert Source.RBI not in {feed.publisher for feed in off}
    assert {feed.publisher for feed in off} == {Source.SEBI, Source.PIB}
    assert enabled_feeds(rbi=True) == FEEDS
