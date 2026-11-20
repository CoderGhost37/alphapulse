"""Upstox's news route through the guarded client. The fixture is Upstox's answer of 20 Nov
2026 for RELIANCE, TCS and INFY, trimmed to 7 items; TCS and INFY share one article.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from test_upstox_client import JSON, Harness

from alphapulse.upstox import ForbiddenRequestError, UpstoxResponseError

FIXTURE = Path(__file__).parent / "fixtures" / "upstox" / "news-three-names.json"
RELIANCE, TCS, INFY = "INE002A01018", "INE467B01029", "INE009A01021"
NEWS = "https://api.upstox.com/v2/news"
SHARED = (
    "https://upstox.com/news/market-news/stocks/indian-rupee-at-7-month-high-against-us-dollar-"
)


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def isins(count: int) -> list[str]:
    return [f"INE{n:07d}01" for n in range(count)]


def query(keys: list[str], page: str = "1", size: str = "100") -> str:
    listed = ",".join(f"NSE_EQ|{isin}" for isin in keys)
    return (
        f"{NEWS}?category=instrument_keys&instrument_keys={listed}"
        f"&page_number={page}&page_size={size}"
    )


def serve(harness: Harness, body: bytes) -> None:
    harness.upstox.answer = lambda _: httpx2.Response(200, content=body, headers=JSON)


def test_a_page_comes_back_one_article_per_link_with_every_name_it_was_listed_under(
    harness: Harness,
) -> None:
    serve(harness, FIXTURE.read_bytes())
    with harness.client() as client:
        page = client.news([INFY, RELIANCE, TCS])
    (request,) = harness.upstox.requests
    assert request.url.raw_path.decode() == query([INFY, RELIANCE, TCS]).removeprefix(
        "https://api.upstox.com"
    )
    assert (page.page_number, page.total_pages, len(page.articles)) == (1, 1, 6)
    assert page.body == FIXTURE.read_bytes()
    shared = [a for a in page.articles if a.link.startswith(SHARED)]
    assert [a.isins for a in shared] == [frozenset({TCS, INFY})]
    newest = page.articles[0]
    assert newest.isins == frozenset({RELIANCE})
    assert newest.published_at == datetime(2026, 11, 20, 17, 57, 50, 706000, tzinfo=UTC)
    assert newest.heading.startswith("From Reliance Retail to Adani Airports")
    assert newest.summary and newest.link.startswith("https://upstox.com/news/")


def test_thirty_names_are_one_call_and_the_thirty_first_is_refused_before_the_network(
    harness: Harness,
) -> None:
    empty = {
        "status": "success",
        "data": {},
        "metadata": {
            "page": {"page_number": 1, "page_size": 100, "total_records": 0, "total_pages": 0}
        },
    }
    serve(harness, json.dumps(empty).encode())
    with harness.client() as client:
        assert client.news(isins(30)).articles == ()
        with pytest.raises(ValueError, match="1 to 30"):
            client.news(isins(31))
        with pytest.raises(ForbiddenRequestError):
            client._http.get(query(isins(31)))
    assert len(harness.upstox.requests) == 1


@pytest.mark.parametrize(
    "url",
    [
        NEWS,
        f"{NEWS}?category=holdings",
        f"{NEWS}?category=positions&page_number=1&page_size=100",
        query([RELIANCE], size="10"),
        query([RELIANCE], page="0"),
        query([RELIANCE], page="101"),
        query([RELIANCE]).replace("page_number=1&page_size=100", "page_size=100&page_number=1"),
        query([RELIANCE]).replace("NSE_EQ|", "NSE_FO|"),
        query([RELIANCE]).replace("NSE_EQ|", "NSE_EQ%7C"),
        query([RELIANCE]) + "&page_size=100",
        query([RELIANCE]).replace(RELIANCE, "INE002A0101"),
        query([RELIANCE]).replace(RELIANCE, f"{RELIANCE},"),
        f"{NEWS}/extra?category=instrument_keys&instrument_keys=NSE_EQ|{RELIANCE}"
        "&page_number=1&page_size=100",
    ],
    ids=[
        "no query",
        "holdings",
        "positions",
        "page size",
        "page zero",
        "page past 100",
        "reordered",
        "derivative key",
        "escaped pipe",
        "repeated parameter",
        "short isin",
        "trailing comma",
        "longer path",
    ],
)
def test_only_instrument_news_with_its_exact_query_is_allowlisted(
    harness: Harness, url: str
) -> None:
    with harness.client() as client, pytest.raises(ForbiddenRequestError):
        client._http.get(url)
    assert harness.upstox.requests == []


def test_news_has_its_own_limiter_bucket(harness: Harness) -> None:
    serve(harness, FIXTURE.read_bytes())
    with harness.client() as client:
        for _ in range(25):
            client._http.get(query([RELIANCE]))
        assert harness.sleeps == []
        client._http.get("https://api.upstox.com/v2/market/status/NSE")
        assert harness.sleeps == []
        client._http.get(query([RELIANCE]))
    assert harness.sleeps == [pytest.approx(1 / 25)]


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body["data"].update({"NSE_EQ|INE848E01016": []}),
        lambda body: body["data"][f"NSE_EQ|{RELIANCE}"][0].update({"article_link": "javascript:x"}),
        lambda body: body["data"][f"NSE_EQ|{RELIANCE}"][0].update({"heading": " "}),
        lambda body: body["data"][f"NSE_EQ|{RELIANCE}"][0].update({"published_time": "today"}),
        lambda body: body.update({"metadata": {}}),
    ],
    ids=["key not asked", "link not https", "no heading", "time not epoch", "no pages"],
)
def test_news_in_another_shape_fails_the_read(harness: Harness, change: object) -> None:
    body = json.loads(FIXTURE.read_bytes())
    assert callable(change)
    change(body)
    serve(harness, json.dumps(body).encode())
    with harness.client() as client, pytest.raises(UpstoxResponseError):
        client.news([INFY, RELIANCE, TCS])
