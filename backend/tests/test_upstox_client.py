import base64
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from candle_fakes import FakeHistory, candles_body, flat, stamp

from alphapulse.models.enums import (
    FundamentalLine,
    Holder,
    ListedAction,
    PeriodKind,
    PerShareLine,
    Statement,
    StatementBasis,
)
from alphapulse.settings import Settings
from alphapulse.upstox import (
    ForbiddenRequestError,
    StaticIpRequiredError,
    UpstoxClient,
    UpstoxError,
    UpstoxLoginExpiredError,
    UpstoxLoginMissingError,
    UpstoxLoginRejectedError,
    UpstoxRateLimitedError,
    UpstoxRefusedError,
    UpstoxResponseError,
    UpstoxUnavailableError,
    open_client,
)
from alphapulse.upstox.client import INSTRUMENTS_URL, CircuitLimits
from alphapulse.upstox.corporate_actions import ActionKey, ActionTerms, ListedActions
from alphapulse.upstox.keys import EquityKey, IndexKey
from alphapulse.upstox.limiter import UPSTOX_WINDOWS, RateLimiter
from alphapulse.upstox.login import read_login
from alphapulse.upstox.statements import StatementResponse

NOW = datetime(2026, 11, 19, 9, 0, tzinfo=UTC)
STATUS_URL = "https://api.upstox.com/v2/market/status/NSE"
GZIP = {"Content-Type": "application/gzip", "Last-Modified": "Wed, 18 Nov 2026 23:51:25 GMT"}
JSON = {"Content-Type": "application/json"}


def fake_jwt(expires: datetime) -> str:
    def part(claims: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'exp': int(expires.timestamp())})}.not-a-signature"


def status_body(status: str = "NORMAL_OPEN") -> bytes:
    data = {"exchange": "NSE", "status": status, "last_updated": 1763535600000}
    return json.dumps({"status": "success", "data": data}).encode()


def error_body(code: str, message: str) -> bytes:
    errors = [{"errorCode": code, "message": message, "propertyPath": None}]
    return json.dumps({"status": "error", "errors": errors}).encode()


class FakeUpstox:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.answer: Callable[[httpx2.Request], httpx2.Response] = self.default

    def default(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "assets.upstox.com":
            return httpx2.Response(200, content=b"\x1f\x8bgz", headers=GZIP)
        return httpx2.Response(200, content=status_body(), headers=JSON)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.answer(request)


class Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.upstox = FakeUpstox()
        self.sleeps: list[float] = []
        self.now = NOW
        self.limiter = RateLimiter(UPSTOX_WINDOWS, clock=lambda: self.now, sleep=self.sleeps.append)
        self.login_file = tmp_path / "upstox_analytics_token"
        self.jwt = fake_jwt(NOW + timedelta(days=288))
        self.login_file.write_text(f"{self.jwt}\n")

    @contextmanager
    def client(self, login_file: Path | None = None) -> Iterator[UpstoxClient]:
        settings = Settings(upstox_analytics_token_file=login_file or self.login_file)
        with open_client(
            settings,
            transport=httpx2.MockTransport(self.upstox),
            limiter=self.limiter,
            clock=lambda: self.now,
        ) as client:
            yield client


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def test_the_instruments_file_comes_back_as_sent_with_its_date(harness: Harness) -> None:
    with harness.client() as client:
        file = client.instruments_file()
    assert file.content == b"\x1f\x8bgz"
    assert file.last_modified == datetime(2026, 11, 18, 23, 51, 25, tzinfo=UTC)
    assert [str(r.url) for r in harness.upstox.requests] == [INSTRUMENTS_URL]


def test_the_public_file_carries_no_login_and_the_api_carries_the_bearer(
    harness: Harness,
) -> None:
    with harness.client() as client:
        client.instruments_file()
        assert client.market_status() == "NORMAL_OPEN"
    public, signed = harness.upstox.requests
    assert "Authorization" not in public.headers
    assert signed.headers["Authorization"] == f"Bearer {harness.jwt}"


def test_the_client_shows_when_the_login_expires_but_never_the_login(harness: Harness) -> None:
    with harness.client() as client:
        assert client.login_expires_at == NOW + timedelta(days=288)
    login = read_login(harness.login_file)
    assert harness.jwt not in repr(login)
    assert harness.jwt not in str(login)


@pytest.mark.parametrize(
    "send",
    [
        lambda http: http.post(STATUS_URL, json={}),
        lambda http: http.delete(STATUS_URL),
        lambda http: http.get("https://api.upstox.com/v2/user/profile"),
        lambda http: http.get("https://api.upstox.com/v2/market/status/NSE/extra"),
        lambda http: http.get("http://api.upstox.com/v2/market/status/NSE"),
        lambda http: http.get("https://example.com/market-quote/instruments/exchange/NSE.json.gz"),
        lambda http: http.get(INSTRUMENTS_URL, headers={"Authorization": "Bearer stolen"}),
    ],
    ids=["post", "delete", "unlisted path", "longer path", "plain http", "other host", "login"],
)
def test_anything_but_an_allowlisted_get_is_refused_before_the_network(
    harness: Harness, send: Callable[[httpx2.Client], object]
) -> None:
    with harness.client() as client, pytest.raises(ForbiddenRequestError):
        send(client._http)
    assert harness.upstox.requests == []


def test_a_redirect_is_refused_not_followed(harness: Harness) -> None:
    harness.upstox.answer = lambda _: httpx2.Response(
        302, headers={"Location": "https://example.com/elsewhere"}
    )
    with harness.client() as client, pytest.raises(ForbiddenRequestError):
        client.market_status()
    assert [r.url.host for r in harness.upstox.requests] == ["api.upstox.com"]


def test_an_expired_login_fails_before_the_network(harness: Harness) -> None:
    harness.login_file.write_text(fake_jwt(NOW - timedelta(seconds=1)))
    with harness.client() as client, pytest.raises(UpstoxLoginExpiredError):
        client.market_status()
    assert harness.upstox.requests == []


@pytest.mark.parametrize("content", ["", "not a jwt", "a.b.c", "missing"])
def test_a_missing_login_fails_signed_routes_before_the_network_and_spares_the_file(
    harness: Harness, content: str
) -> None:
    login_file = harness.login_file.with_name("other")
    if content != "missing":
        login_file.write_text(content)
    with harness.client(login_file) as client:
        assert client.login_expires_at is None
        with pytest.raises(UpstoxLoginMissingError):
            client.market_status()
        client.instruments_file()
    assert [r.url.host for r in harness.upstox.requests] == ["assets.upstox.com"]


def test_no_login_file_setting_fails_signed_routes(harness: Harness) -> None:
    settings = Settings(upstox_analytics_token_file=None)
    with (
        open_client(settings, transport=httpx2.MockTransport(harness.upstox)) as client,
        pytest.raises(UpstoxLoginMissingError, match="UPSTOX_ANALYTICS_TOKEN_FILE"),
    ):
        client.market_status()
    assert harness.upstox.requests == []


def test_the_limiter_sleeps_once_the_per_second_bucket_is_spent(harness: Harness) -> None:
    with harness.client() as client:
        for _ in range(25):
            client.market_status()
        assert harness.sleeps == []
        client.market_status()
        assert harness.sleeps == [pytest.approx(1 / 25)]
        for _ in range(30):
            client.instruments_file()
    assert len(harness.sleeps) == 1


def test_a_run_past_the_30_minute_limit_waits_inside_it_rather_than_failing() -> None:
    clock = [NOW]
    limiter = RateLimiter(
        UPSTOX_WINDOWS,
        clock=lambda: clock[0],
        sleep=lambda seconds: clock.__setitem__(0, clock[0] + timedelta(seconds=seconds)),
    )
    sent = []
    for _ in range(3000):
        limiter.acquire("fundamentals")
        sent.append(clock[0])

    oldest = 0
    for newest, at in enumerate(sent):
        while sent[oldest] <= at - timedelta(minutes=30):
            oldest += 1
        assert newest - oldest + 1 <= 2000
    assert sent[-1] - NOW < timedelta(minutes=62)


def test_the_bucket_refills_with_time(harness: Harness) -> None:
    with harness.client() as client:
        for _ in range(25):
            client.market_status()
        harness.now += timedelta(seconds=1)
        for _ in range(25):
            client.market_status()
    assert harness.sleeps == []


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (401, error_body("UDAPI1221", "permitted only from the static IP"), StaticIpRequiredError),
        (401, error_body("UDAPI100050", "Invalid credentials"), UpstoxLoginRejectedError),
        (429, b"Too Many Requests", UpstoxRateLimitedError),
        (400, error_body("UDAPI1148", "Invalid date range"), UpstoxRefusedError),
        (503, b"<html>down</html>", UpstoxUnavailableError),
        (200, json.dumps({"status": "success", "data": None}).encode(), UpstoxError),
    ],
    ids=["static ip", "rejected", "rate limited", "refused", "unavailable", "no data"],
)
def test_upstox_errors_map_to_types_callers_branch_on(
    harness: Harness, status: int, body: bytes, error: type[UpstoxError]
) -> None:
    harness.upstox.answer = lambda _: httpx2.Response(status, content=body, headers=JSON)
    with harness.client() as client, pytest.raises(error) as raised:
        client.market_status()
    assert harness.jwt not in str(raised.value)
    if isinstance(raised.value, UpstoxRefusedError):
        assert raised.value.code == "UDAPI1148"


def test_an_unreachable_upstox_is_unavailable(harness: Harness) -> None:
    def unreachable(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route", request=request)

    harness.upstox.answer = unreachable
    with harness.client() as client:
        with pytest.raises(UpstoxUnavailableError):
            client.market_status()
        with pytest.raises(UpstoxUnavailableError):
            client.instruments_file()


RELIANCE = EquityKey("INE002A01018")
CANDLES = "https://api.upstox.com/v3/historical-candle"


def test_daily_candles_walk_back_in_windows_inside_ten_years_and_come_back_oldest_first(
    harness: Harness,
) -> None:
    closes = {
        date(2000, 1, 3): 10.5,
        date(2006, 11, 20): 20.25,
        date(2016, 11, 18): 30.0,
        date(2016, 11, 21): 40.0,
        date(2026, 11, 18): 1363.05,
    }
    history = FakeHistory({RELIANCE.wire(): {day: flat(c) for day, c in closes.items()}})
    harness.upstox.answer = history
    with harness.client() as client:
        candles = client.daily_candles(RELIANCE, date(2000, 1, 1), date(2026, 11, 19))
    windows = history.windows()
    # 2016-11-20 to 2026-11-19 is the longest range the spike saw Upstox accept.
    assert windows == [
        (RELIANCE.wire(), date(2016, 11, 20), date(2026, 11, 19)),
        (RELIANCE.wire(), date(2006, 11, 20), date(2016, 11, 19)),
        (RELIANCE.wire(), date(2000, 1, 1), date(2006, 11, 19)),
    ]
    assert all(start > to.replace(year=to.year - 10) for _, start, to in windows)
    assert [(c.day, c.close) for c in candles] == [
        (day, Decimal(str(close))) for day, close in closes.items()
    ]
    assert candles[-1].close == Decimal("1363.05")
    assert {r.headers["Authorization"] for r in history.requests} == {f"Bearer {harness.jwt}"}


def test_a_window_ending_on_29_february_still_stays_inside_ten_years(harness: Harness) -> None:
    history = FakeHistory({RELIANCE.wire(): {date(2024, 2, 29): flat(10)}})
    harness.upstox.answer = history
    with harness.client() as client:
        client.daily_candles(RELIANCE, date(2014, 3, 1), date(2024, 2, 29))
    assert history.windows() == [(RELIANCE.wire(), date(2014, 3, 1), date(2024, 2, 29))]


def test_daily_candles_stop_at_the_first_empty_window_which_is_the_listing(
    harness: Harness,
) -> None:
    listed = {date(2024, 10, 22): flat(1960), date(2026, 11, 18): flat(2100)}
    history = FakeHistory({RELIANCE.wire(): listed})
    harness.upstox.answer = history
    with harness.client() as client:
        candles = client.daily_candles(RELIANCE, date(2000, 1, 1), date(2026, 11, 19))
    assert [c.day for c in candles] == [date(2024, 10, 22), date(2026, 11, 18)]
    assert [start for _, start, _ in history.windows()] == [date(2016, 11, 20), date(2006, 11, 20)]


def test_an_index_key_is_sent_with_its_space_escaped_and_its_old_09_15_stamps_read_as_the_day(
    harness: Harness,
) -> None:
    vix = IndexKey("India VIX")
    days = {date(2018, 11, 29): flat(19.5, None), date(2018, 11, 30): flat(19.75, 0)}
    history = FakeHistory({vix.wire(): days})
    history.stamp = lambda day: stamp(day, time(9, 15) if day < date(2018, 11, 30) else time(0))
    harness.upstox.answer = history
    with harness.client() as client:
        candles = client.daily_candles(vix, date(2018, 11, 1), date(2018, 11, 30))
    assert [(c.day, c.volume) for c in candles] == [
        (date(2018, 11, 29), 0),
        (date(2018, 11, 30), 0),
    ]
    assert history.requests[0].url.raw_path == (
        b"/v3/historical-candle/NSE_INDEX|India%20VIX/days/1/2018-11-30/2018-11-01"
    )


@pytest.mark.parametrize(
    "row",
    [
        [stamp(date(2026, 11, 18)), 10, 11, 9],
        [stamp(date(2026, 11, 18)), "10", 11, 9, 10, 0, 0],
        [stamp(date(2026, 11, 18)), 10, 11, 9, 10, 1.5, 0],
        ["2026-11-18T00:00:00", 10, 11, 9, 10, 0, 0],
        [stamp(date(2016, 11, 1)), 10, 11, 9, 10, 0, 0],
    ],
    ids=["missing field", "text price", "fractional volume", "no offset", "outside window"],
)
def test_a_candle_in_another_shape_fails_the_read_instead_of_being_dropped(
    harness: Harness, row: list[object]
) -> None:
    body = candles_body([row])
    harness.upstox.answer = lambda _: httpx2.Response(200, content=body, headers=JSON)
    with harness.client() as client, pytest.raises(UpstoxResponseError):
        client.daily_candles(RELIANCE, date(2026, 11, 1), date(2026, 11, 19))


def test_values_come_back_as_sent_for_the_caller_to_judge(harness: Harness) -> None:
    rows = [[stamp(date(2004, 12, 13)), 0, 0, 0, 0, 17601600, 0]]
    rows += [[stamp(date(2009, 5, 18)), 3197.95, 3291.5, 3197.95, 3293.35, -81259413, 0]]
    harness.upstox.answer = lambda _: httpx2.Response(200, content=candles_body(rows), headers=JSON)
    with harness.client() as client:
        candles = client.daily_candles(RELIANCE, date(2000, 1, 1), date(2009, 11, 19))
    assert [(c.low, c.close, c.volume) for c in candles] == [
        (Decimal(0), Decimal(0), 17601600),
        (Decimal("3197.95"), Decimal("3293.35"), -81259413),
    ]


def test_a_day_sent_twice_keeps_its_midnight_row(harness: Harness) -> None:
    day = date(2015, 12, 31)
    rows = [
        [stamp(date(2016, 1, 1), time(9, 15)), 15.0, 15.95, 14.8, 15.0, 456242, 0],
        [stamp(day, time(9, 21)), 15.8, 16.4, 14.8, 15.05, 410374, 0],
        [stamp(day), 15.8, 16.39, 14.8, 15.05, 410374, 0],
    ]
    harness.upstox.answer = lambda _: httpx2.Response(200, content=candles_body(rows), headers=JSON)
    with harness.client() as client:
        candles = client.daily_candles(RELIANCE, date(2015, 12, 1), date(2016, 1, 1))
    assert [(c.day, c.high) for c in candles] == [
        (day, Decimal("16.39")),
        (date(2016, 1, 1), Decimal("15.95")),
    ]


def test_two_different_candles_for_one_day_fail_the_read(harness: Harness) -> None:
    day = stamp(date(2026, 11, 18))
    rows = [[day, 10, 11, 9, 10, 0, 0], [day, 10, 11, 9, 10.5, 0, 0]]
    harness.upstox.answer = lambda _: httpx2.Response(200, content=candles_body(rows), headers=JSON)
    with harness.client() as client, pytest.raises(UpstoxResponseError):
        client.daily_candles(RELIANCE, date(2026, 11, 1), date(2026, 11, 19))


def test_a_share_sent_twice_for_one_day_off_midnight_fails_the_read(harness: Harness) -> None:
    day = date(2015, 11, 11)
    rows = [
        [stamp(day, time(17, 35)), 10, 11, 9, 10.5, 0, 0],
        [stamp(day, time(16, 9)), 10, 10, 10, 10, 0, 0],
    ]
    harness.upstox.answer = lambda _: httpx2.Response(200, content=candles_body(rows), headers=JSON)
    with harness.client() as client, pytest.raises(UpstoxResponseError, match="two candles"):
        client.daily_candles(RELIANCE, date(2015, 11, 1), date(2015, 11, 12))


def test_an_index_sent_twice_for_one_day_off_midnight_keeps_the_later_row(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    # Nifty Bank's answer for 10 to 12 Nov 2015, as Upstox sent it on 21 Nov 2026: a 16:09 tick
    # at the last close, then the Muhurat session at 17:35.
    day = date(2015, 11, 11)
    rows = [
        ["2015-11-11T17:35:10+05:30", 16944.7, 17016.8, 16935.9, 16956.0, 0, 0],
        ["2015-11-11T16:09:08+05:30", 16836.0, 16836.0, 16836.0, 16836.0, 0, 0],
        ["2015-11-10T07:47:15+05:30", 16895.2, 17047.3, 16805.05, 16836.0, 0, 0],
    ]
    harness.upstox.answer = lambda _: httpx2.Response(200, content=candles_body(rows), headers=JSON)
    with (
        caplog.at_level(logging.WARNING, logger="alphapulse.upstox.client"),
        harness.client() as client,
    ):
        candles = client.daily_candles(
            IndexKey("Nifty Bank"), date(2015, 11, 10), date(2015, 11, 12)
        )
    assert [(c.day, c.close) for c in candles] == [
        (date(2015, 11, 10), Decimal("16836.0")),
        (day, Decimal("16956.0")),
    ]
    (warning,) = caplog.records
    assert (vars(warning)["key"], str(vars(warning)["day"])) == ("NSE_INDEX|Nifty Bank", str(day))


def test_a_range_upstox_calls_too_long_is_a_refusal_with_its_code(harness: Harness) -> None:
    body = error_body("UDAPI1148", "Invalid date range")
    harness.upstox.answer = lambda _: httpx2.Response(400, content=body, headers=JSON)
    with harness.client() as client, pytest.raises(UpstoxRefusedError) as raised:
        client.daily_candles(RELIANCE, date(2026, 11, 1), date(2026, 11, 19))
    assert raised.value.code == "UDAPI1148"


@pytest.mark.parametrize(
    "path",
    [
        "/NSE_EQ|INE002A01018/minutes/1/2026-11-19/2026-11-01",
        "/NSE_EQ|INE002A01018/days/2/2026-11-19/2016-11-20",
        "/NSE_EQ|INE002A01018/weeks/1/2026-11-19/2016-11-20",
        "/intraday/NSE_EQ|INE002A01018/days/1",
        "/NSE_EQ|INE002A01018/days/1/2026-11-19/2016-11-20/extra",
        "/NSE_EQ%7CINE002A01018/days/1/2026-11-19/2016-11-20",
        "/NSE_EQ|INE002A01018%2F..%2F..%2Fv2%2Fuser/days/1/2026-11-19/2016-11-20",
        "/NSE_FO|51498/days/1/2026-11-19/2016-11-20",
        "/NSE_INDEX|Nifty/500/days/1/2026-11-19/2016-11-20",
    ],
    ids=[
        "minutes",
        "two days",
        "weeks",
        "intraday",
        "longer",
        "escaped pipe",
        "escaped slash",
        "future",
        "slash in name",
    ],
)
def test_only_the_daily_candles_path_is_allowlisted(harness: Harness, path: str) -> None:
    with harness.client() as client, pytest.raises(ForbiddenRequestError):
        client._http.get(CANDLES + path)
    assert harness.upstox.requests == []


FUNDAMENTALS = "https://api.upstox.com/v2/fundamentals/INE002A01018"
INCOME = f"{FUNDAMENTALS}/income-statement"
BALANCE_SHEET = f"{FUNDAMENTALS}/balance-sheet"
CASH_FLOW = f"{FUNDAMENTALS}/cash-flow"
SHARE_HOLDINGS = f"{FUNDAMENTALS}/share-holdings"
CORPORATE_ACTIONS = f"{FUNDAMENTALS}/corporate-actions"


@pytest.mark.parametrize(
    "url",
    [
        f"{INCOME}?type=consolidated&time_period=quarterly",
        f"{INCOME}?type=standalone&time_period=quarterly",
        f"{INCOME}?type=consolidated&time_period=yearly&fs=true",
        f"{INCOME}?type=standalone&time_period=yearly&fs=true",
        f"{BALANCE_SHEET}?type=consolidated&time_period=yearly&fs=true",
        f"{BALANCE_SHEET}?type=standalone&time_period=yearly&fs=true",
        f"{CASH_FLOW}?type=consolidated&time_period=yearly&fs=true",
        f"{CASH_FLOW}?type=standalone&time_period=yearly&fs=true",
        SHARE_HOLDINGS,
        CORPORATE_ACTIONS,
    ],
)
def test_each_statement_and_the_shareholding_are_allowlisted_with_their_exact_query(
    harness: Harness, url: str
) -> None:
    with harness.client() as client:
        client._http.get(url)
    assert [str(r.url) for r in harness.upstox.requests] == [url]


@pytest.mark.parametrize(
    "url",
    [
        INCOME,
        f"{INCOME}?type=consolidated&time_period=quarterly&fs=true",
        f"{INCOME}?type=consolidated&time_period=yearly",
        f"{INCOME}?type=consolidated&time_period=yearly&fs=false",
        f"{INCOME}?time_period=quarterly&type=consolidated",
        f"{INCOME}?type=consolidated&time_period=monthly",
        f"{INCOME}?type=consolidated&time_period=quarterly&type=standalone",
        f"{INCOME}/extra?type=consolidated&time_period=quarterly",
        f"{BALANCE_SHEET}?type=consolidated&time_period=quarterly&fs=true",
        f"{BALANCE_SHEET}?type=consolidated&time_period=yearly",
        f"{CASH_FLOW}?type=consolidated&time_period=quarterly",
        f"{SHARE_HOLDINGS}?type=consolidated",
        f"{CORPORATE_ACTIONS}?type=consolidated",
        f"{CORPORATE_ACTIONS}/extra",
        f"{FUNDAMENTALS}/key-ratios",
        "https://api.upstox.com/v2/fundamentals/NSE_EQ%7CINE002A01018/income-statement"
        "?type=consolidated&time_period=quarterly",
        f"{STATUS_URL}?type=consolidated&time_period=quarterly",
    ],
    ids=[
        "no query",
        "full statement of a quarter",
        "year without its full statement",
        "fs false",
        "reordered",
        "unknown period",
        "repeated parameter",
        "longer path",
        "quarterly balance sheet",
        "balance sheet without its full statement",
        "quarterly cash flow",
        "query on the shareholding",
        "query on the corporate actions",
        "longer corporate actions path",
        "unlisted fundamentals route",
        "instrument key",
        "query on another route",
    ],
)
def test_only_the_statements_with_their_exact_parameters_are_allowlisted(
    harness: Harness, url: str
) -> None:
    with harness.client() as client, pytest.raises(ForbiddenRequestError):
        client._http.get(url)
    assert harness.upstox.requests == []


def test_the_fundamentals_routes_share_one_limiter_bucket(harness: Harness) -> None:
    harness.upstox.answer = answer(EMPTY.read_bytes())
    with harness.client() as client:
        for _ in range(13):
            client._http.get(f"{INCOME}?type=consolidated&time_period=quarterly")
        for _ in range(12):
            client._http.get(f"{BALANCE_SHEET}?type=consolidated&time_period=yearly&fs=true")
        assert harness.sleeps == []
        client._http.get(CORPORATE_ACTIONS)
        assert harness.sleeps == [pytest.approx(1 / 25)]
        client._http.get(STATUS_URL)
    assert len(harness.sleeps) == 1


FIXTURES = Path(__file__).parent / "fixtures" / "upstox"
RELIANCE_QUARTERS = FIXTURES / "income-statement-reliance-consolidated-quarterly.json"
EMPTY = FIXTURES / "income-statement-empty.json"
CONSOLIDATED = StatementBasis.CONSOLIDATED
QUARTERLY, YEARLY = PeriodKind.QUARTERLY, PeriodKind.YEARLY
MAR_2026, MAR_2023 = date(2026, 3, 1), date(2023, 3, 1)
Line = FundamentalLine


def answer(content: bytes) -> Callable[[httpx2.Request], httpx2.Response]:
    return lambda _: httpx2.Response(200, content=content, headers=JSON)


def read_statement(
    harness: Harness, fixture: str, statement: Statement, kind: PeriodKind = YEARLY
) -> StatementResponse:
    harness.upstox.answer = answer((FIXTURES / fixture).read_bytes())
    with harness.client() as client:
        return client.statement(RELIANCE.isin, statement, CONSOLIDATED, kind)


def test_a_quarterly_income_statement_comes_back_in_crore_as_sent_by_the_month_each_period_ends(
    harness: Harness,
) -> None:
    statement = read_statement(harness, RELIANCE_QUARTERS.name, Statement.INCOME, QUARTERLY)
    (request,) = harness.upstox.requests
    assert str(request.url) == f"{INCOME}?type=consolidated&time_period=quarterly"
    assert request.headers["Authorization"] == f"Bearer {harness.jwt}"
    assert statement.body == RELIANCE_QUARTERS.read_bytes()
    assert len(statement.values) == 12
    assert statement.values[(date(2026, 9, 1), Line.REVENUE)] == Decimal(336394)
    assert statement.values[(date(2025, 12, 1), Line.OPERATING_PROFIT)] == Decimal(29697)
    assert statement.values[(MAR_2026, Line.NET_PROFIT)] == Decimal(20616)
    assert statement.per_share == {}


def test_a_yearly_income_statement_keeps_its_summary_line_items_and_eps_in_rupees(
    harness: Harness,
) -> None:
    statement = read_statement(
        harness, "income-statement-reliance-consolidated-yearly.json", Statement.INCOME
    )
    (request,) = harness.upstox.requests
    assert str(request.url) == f"{INCOME}?type=consolidated&time_period=yearly&fs=true"
    assert {line for _, line in statement.values} == {
        Line.REVENUE,
        Line.OPERATING_PROFIT,
        Line.NET_PROFIT,
        Line.REVENUE_FROM_OPERATIONS,
        Line.OTHER_INCOME,
        Line.TOTAL_REVENUE,
        Line.TOTAL_EXPENSES,
        Line.PROFIT_BEFORE_TAX,
        Line.TAX,
        Line.PROFIT_AFTER_TAX,
    }
    assert len(statement.values) == 10 * 4
    assert statement.values[(MAR_2026, Line.REVENUE)] == Decimal(1086181)
    assert statement.values[(MAR_2026, Line.REVENUE_FROM_OPERATIONS)] == Decimal(1057219)
    assert statement.values[(MAR_2023, Line.PROFIT_BEFORE_TAX)] == Decimal(94046)
    assert statement.per_share == {
        (date(year, 3, 1), line): Decimal(eps)
        for year, eps in ((2026, "59.69"), (2025, "51.47"), (2024, "51.45"), (2023, "98.59"))
        for line in PerShareLine
    }
    assert statement.skipped == frozenset()


def test_a_balance_sheet_keeps_its_summary_and_line_items(harness: Harness) -> None:
    statement = read_statement(
        harness, "balance-sheet-reliance-consolidated-yearly.json", Statement.BALANCE_SHEET
    )
    (request,) = harness.upstox.requests
    assert str(request.url) == f"{BALANCE_SHEET}?type=consolidated&time_period=yearly&fs=true"
    assert len(statement.values) == 10 * 4
    newest = {line: value for (month, line), value in statement.values.items() if month == MAR_2026}
    assert newest == {
        Line.TOTAL_ASSET: Decimal(2178140),
        Line.TOTAL_LIABILITY: Decimal(1092274),
        Line.NON_CURRENT_ASSETS: Decimal(1583891),
        Line.CURRENT_ASSETS: Decimal(594249),
        Line.TOTAL_ASSETS: Decimal(2178140),
        Line.CURRENT_LIABILITIES: Decimal(541254),
        Line.NET_CURRENT_ASSET: Decimal(52995),
        Line.NON_CURRENT_LIABILITIES: Decimal(551020),
        Line.EQUITY_CAPITAL: Decimal(1085866),
        Line.TOTAL_EQUITY_AND_LIABILITIES: Decimal(2178140),
    }


def test_a_banks_balance_sheet_has_fewer_line_items(harness: Harness) -> None:
    statement = read_statement(
        harness, "balance-sheet-hdfcbank-consolidated-yearly.json", Statement.BALANCE_SHEET
    )
    newest = {line: value for (month, line), value in statement.values.items() if month == MAR_2026}
    assert newest == {
        Line.TOTAL_ASSET: Decimal("4908040.84"),
        Line.TOTAL_LIABILITY: Decimal("4299596.41"),
        Line.TOTAL_ASSETS: Decimal("4908040.84"),
        Line.EQUITY_CAPITAL: Decimal("608444.43"),
        Line.TOTAL_EQUITY_AND_LIABILITIES: Decimal("4908040.84"),
    }


def test_a_banks_income_statement_has_no_revenue_from_operations(harness: Harness) -> None:
    statement = read_statement(
        harness, "income-statement-hdfcbank-consolidated-yearly.json", Statement.INCOME
    )
    lines = {line for _, line in statement.values}
    assert Line.REVENUE_FROM_OPERATIONS not in lines
    assert statement.values[(MAR_2026, Line.PROFIT_AFTER_TAX)] == Decimal("79219.46")
    assert statement.per_share[(MAR_2026, PerShareLine.EPS_DILUTED)] == Decimal("49.28")


def test_a_cash_flow_keeps_its_rounded_summary_apart_from_its_line_items(
    harness: Harness,
) -> None:
    statement = read_statement(
        harness, "cash-flow-reliance-consolidated-yearly.json", Statement.CASH_FLOW
    )
    (request,) = harness.upstox.requests
    assert str(request.url) == f"{CASH_FLOW}?type=consolidated&time_period=yearly&fs=true"
    assert len(statement.values) == 14 * 4
    assert statement.values[(MAR_2026, Line.OPERATING)] == Decimal(192113)
    assert statement.values[(MAR_2026, Line.CASH_FLOW_FROM_OPERATIONS)] == Decimal(192113)
    assert statement.values[(MAR_2023, Line.PROFIT_BEFORE_TAX)] == Decimal(94801)
    assert statement.values[(MAR_2026, Line.CASH_END_OF_YEAR)] == Decimal(145977)


def test_a_line_item_without_a_value_is_left_out_and_an_unknown_one_is_reported(
    harness: Harness,
) -> None:
    content = (FIXTURES / "income-statement-reliance-consolidated-yearly.json").read_text()
    sent = '{"particular":"Revenue","history":[{"value":1057219.0,"period":"Mar 2026"}'
    assert sent in content
    content = content.replace(sent, '{"particular":"Revenue","history":[{"period":"Mar 2026"}')
    content = content.replace('"particular":"Tax"', '"particular":"Exceptional Items"')
    harness.upstox.answer = answer(content.encode())
    with harness.client() as client:
        statement = client.statement(RELIANCE.isin, Statement.INCOME, CONSOLIDATED, YEARLY)
    assert (MAR_2026, Line.REVENUE_FROM_OPERATIONS) not in statement.values
    assert (date(2025, 3, 1), Line.REVENUE_FROM_OPERATIONS) in statement.values
    assert not any(line == Line.TAX for _, line in statement.values)
    assert statement.skipped == {"Exceptional Items"}


def test_a_company_without_such_accounts_has_a_statement_with_no_values(
    harness: Harness,
) -> None:
    statement = read_statement(harness, EMPTY.name, Statement.INCOME, QUARTERLY)
    assert (statement.values, statement.per_share, statement.newest) == ({}, {}, None)


@pytest.mark.parametrize(
    "change",
    [
        ('"units_in":"crore"', '"units_in":"lakh"'),
        ('"time_period":"quarterly"', '"time_period":"yearly"'),
        ('"period":"Sep 2026"', '"period":"Q2 FY27"'),
        ('"value":336394.0', '"value":"336394"'),
        ('"value":336394.0', '"value":336394.0000000000000000000000001'),
        ('"value":316018.0,"period":"Jun 2026"', '"value":316018.0,"period":"Sep 2026"'),
    ],
    ids=["units", "other period kind", "period label", "string value", "too many places", "twice"],
)
def test_a_statement_in_another_shape_fails_the_read(
    harness: Harness, change: tuple[str, str]
) -> None:
    content = RELIANCE_QUARTERS.read_text()
    assert change[0] in content
    harness.upstox.answer = answer(content.replace(*change, 1).encode())
    with harness.client() as client, pytest.raises(UpstoxResponseError, match="bad statement"):
        client.statement(RELIANCE.isin, Statement.INCOME, CONSOLIDATED, QUARTERLY)


def test_eps_with_more_places_than_a_price_keeps_fails_the_read(harness: Harness) -> None:
    content = (FIXTURES / "income-statement-reliance-consolidated-yearly.json").read_text()
    assert content.count('"value":59.69,') == 2
    harness.upstox.answer = answer(
        content.replace('"value":59.69,', '"value":59.690000001,').encode()
    )
    with harness.client() as client, pytest.raises(UpstoxResponseError, match="more places"):
        client.statement(RELIANCE.isin, Statement.INCOME, CONSOLIDATED, YEARLY)


SEP_2026 = date(2026, 9, 1)


def test_the_shareholding_comes_back_as_percent_by_quarter_and_holder(harness: Harness) -> None:
    fixture = FIXTURES / "share-holdings-reliance.json"
    harness.upstox.answer = answer(fixture.read_bytes())
    with harness.client() as client:
        holding = client.share_holdings(RELIANCE.isin)
    (request,) = harness.upstox.requests
    assert str(request.url) == SHARE_HOLDINGS
    assert holding.body == fixture.read_bytes()
    assert len(holding.percents) == 5 * 4
    assert {holder: holding.percents[(SEP_2026, holder)] for holder in Holder} == {
        Holder.PROMOTERS: Decimal("50.44"),
        Holder.FII: Decimal("16.67"),
        Holder.OTHER_DII: Decimal("11.4"),
        Holder.MUTUAL_FUNDS: Decimal("10.31"),
        Holder.RETAIL_AND_OTHER: Decimal("11.17"),
    }


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (('"value":50.44', '"value":100.01'), "is 100.01%"),
        (('"value":50.44', '"value":-0.01'), "is -0.01%"),
        (('"value":50.44', '"value":50.44001'), "more places"),
        (('"period":"Sep 2026"', '"period":"Q2 FY27"'), "not a month"),
    ],
    ids=["over 100", "negative", "too many places", "period label"],
)
def test_a_shareholding_in_another_shape_fails_the_read(
    harness: Harness, change: tuple[str, str], error: str
) -> None:
    content = (FIXTURES / "share-holdings-reliance.json").read_text()
    assert change[0] in content
    harness.upstox.answer = answer(content.replace(*change, 1).encode())
    with harness.client() as client, pytest.raises(UpstoxResponseError, match=error):
        client.share_holdings(RELIANCE.isin)


def read_actions(harness: Harness, fixture: str) -> ListedActions:
    harness.upstox.answer = answer((FIXTURES / fixture).read_bytes())
    with harness.client() as client:
        return client.corporate_actions(RELIANCE.isin)


def test_a_split_and_a_dividend_come_back_with_the_split_as_shares_held_to_shares_after(
    harness: Harness,
) -> None:
    actions = read_actions(harness, "corporate-actions-cams.json")
    (request,) = harness.upstox.requests
    assert str(request.url) == CORPORATE_ACTIONS
    assert actions.body == (FIXTURES / "corporate-actions-cams.json").read_bytes()
    assert actions.actions == {
        ActionKey(ListedAction.DIVIDEND, date(2026, 11, 13), date(2026, 9, 25), "Interim"): (
            ActionTerms(
                date(2026, 11, 13),
                None,
                None,
                Decimal("3.25"),
                "Rs.3.2500 per share(162.5%)Interim Dividend",
            )
        ),
        ActionKey(ListedAction.SPLIT, date(2025, 12, 5), date(2025, 10, 10), ""): ActionTerms(
            date(2025, 12, 5), 2, 10, None, "Stock Split from Rs. 10/- to Rs. 2/-."
        ),
    }
    assert actions.skipped == frozenset()


def test_a_bonus_and_a_rights_issue_read_as_new_shares_for_shares_held(harness: Harness) -> None:
    bonus = read_actions(harness, "corporate-actions-hdfcamc.json").actions
    rights = read_actions(harness, "corporate-actions-olaelec.json").actions
    assert [(k.kind, k.ex_date, t.ratio_from, t.ratio_to) for k, t in bonus.items()] == [
        (ListedAction.DIVIDEND, date(2026, 6, 5), None, None),
        (ListedAction.BONUS, date(2025, 11, 26), 1, 1),
    ]
    assert [(k.kind, t.ratio_from, t.ratio_to) for k, t in rights.items()] == [
        (ListedAction.RIGHTS, 25, 2)
    ]


def test_a_company_without_actions_in_the_last_12_months_reads_empty(harness: Harness) -> None:
    assert read_actions(harness, "corporate-actions-swiggy.json").actions == {}


def test_an_unknown_kind_of_action_is_skipped_and_named(harness: Harness) -> None:
    content = (FIXTURES / "corporate-actions-olaelec.json").read_text()
    harness.upstox.answer = answer(content.replace('"Rights Issue"', '"Buyback"').encode())
    with harness.client() as client:
        actions = client.corporate_actions(RELIANCE.isin)
    assert (actions.actions, actions.skipped) == ({}, frozenset({"Buyback"}))


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (('"ratio":"2:10"', '"ratio":"1:2.5"'), "whole numbers"),
        (('"New face value","value":"2.0"', '"New face value","value":"5.0"'), "face values"),
        (('"expiry_date":"05 Dec 2025"', '"expiry_date":"2025-12-05"'), "not a date"),
        (('"amount":3.25', '"amount":"3.25"'), "not a number"),
        (('"value":"Interim"', '"value":"' + "x" * 41 + '"'), "too long"),
    ],
    ids=["fractional ratio", "face values disagree", "date format", "amount as text", "type"],
)
def test_corporate_actions_in_another_shape_fail_the_read(
    harness: Harness, change: tuple[str, str], error: str
) -> None:
    content = (FIXTURES / "corporate-actions-cams.json").read_text()
    assert change[0] in content
    harness.upstox.answer = answer(content.replace(*change, 1).encode())
    with harness.client() as client, pytest.raises(UpstoxResponseError, match=error):
        client.corporate_actions(RELIANCE.isin)


def test_a_null_detail_reads_as_not_sent(harness: Harness) -> None:
    content = (FIXTURES / "corporate-actions-hdfcamc.json").read_text()
    details = '"name":"Details","value":"Rs.54.0000 per share(1080%)Final Dividend"'
    assert details in content
    harness.upstox.answer = answer(
        content.replace(details, '"name":"Details","value":null').encode()
    )
    with harness.client() as client:
        actions = client.corporate_actions(RELIANCE.isin)
    assert [terms.details for terms in actions.actions.values()] == [
        "",
        "Bonus issue of equity shares in the ratio of 1:1 of Rs. 5/-.",
    ]


def test_the_same_action_sent_twice_with_different_terms_fails_the_read(harness: Harness) -> None:
    body = json.loads((FIXTURES / "corporate-actions-hdfcamc.json").read_text())
    revised = json.loads(json.dumps(body["data"][0]))
    revised["amount"] = 55.0
    body["data"].append(revised)
    harness.upstox.answer = answer(json.dumps(body).encode())
    with harness.client() as client, pytest.raises(UpstoxResponseError, match="sent twice"):
        client.corporate_actions(RELIANCE.isin)


HOLIDAYS = "https://api.upstox.com/v2/market/holidays"


def test_the_holiday_list_is_allowlisted_without_a_query(harness: Harness) -> None:
    with harness.client() as client:
        client._http.get(HOLIDAYS)
    assert [str(r.url) for r in harness.upstox.requests] == [HOLIDAYS]


@pytest.mark.parametrize(
    "url",
    [f"{HOLIDAYS}?year=2027", f"{HOLIDAYS}/2027-01-26", f"{HOLIDAYS}/", f"{HOLIDAYS}%2F2027"],
    ids=["query", "one day", "trailing slash", "escaped slash"],
)
def test_only_the_whole_holiday_list_is_allowlisted(harness: Harness, url: str) -> None:
    with harness.client() as client, pytest.raises(ForbiddenRequestError):
        client._http.get(url)
    assert harness.upstox.requests == []


def test_a_holiday_list_that_is_not_a_list_fails_the_read(harness: Harness) -> None:
    body = json.dumps({"status": "success", "data": {"date": "2026-12-25"}}).encode()
    harness.upstox.answer = lambda _: httpx2.Response(200, content=body, headers=JSON)
    with harness.client() as client, pytest.raises(UpstoxResponseError, match="not a list"):
        client.market_holidays()


LOCKED, NO_BAND, GOLD = "INE002A01018", "INE009A01021", "INF204KB17I5"


def full_quote(isin: str, lower: object, upper: object) -> dict[str, object]:
    return {
        "instrument_token": f"NSE_EQ|{isin}",
        "last_price": 100.0,
        "lower_circuit_limit": lower,
        "upper_circuit_limit": upper,
    }


def quotes_answer(data: object) -> Callable[[httpx2.Request], httpx2.Response]:
    return lambda _: httpx2.Response(
        200, content=json.dumps({"status": "success", "data": data}).encode(), headers=JSON
    )


def test_circuit_limits_come_in_one_request_mapped_by_instrument_key(harness: Harness) -> None:
    harness.upstox.answer = quotes_answer(
        {
            "NSE_EQ:RELIANCE": full_quote(LOCKED, 1238.1, 1513.2),
            # Upstox states no band for it, or a zero one.
            "NSE_EQ:INFY": full_quote(NO_BAND, None, None),
            "NSE_EQ:GOLDBEES": full_quote(GOLD, 0, 0),
        }
    )
    with harness.client() as client:
        found = client.circuit_limits([LOCKED, NO_BAND, GOLD])

    assert found == {LOCKED: CircuitLimits(Decimal("1238.1"), Decimal("1513.2"))}
    (request,) = harness.upstox.requests
    assert str(request.url).endswith(
        f"/v2/market-quote/quotes?instrument_key=NSE_EQ|{LOCKED},NSE_EQ|{NO_BAND},NSE_EQ|{GOLD}"
    )


def test_circuit_limits_take_1_to_500_names(harness: Harness) -> None:
    harness.upstox.answer = quotes_answer({})
    names = [f"INE{n:03d}T01010" for n in range(501)]
    with harness.client() as client:
        for bad in ([], names):
            with pytest.raises(ValueError):
                client.circuit_limits(bad)
        assert client.circuit_limits(names[:500]) == {}
    assert len(harness.upstox.requests) == 1


@pytest.mark.parametrize(
    "data", [{"NSE_EQ:X": {"last_price": 1}}, {"NSE_EQ:X": full_quote(LOCKED, "1", 2)}]
)
def test_a_quote_in_another_shape_fails_the_read(harness: Harness, data: object) -> None:
    harness.upstox.answer = quotes_answer(data)
    with harness.client() as client, pytest.raises(UpstoxResponseError):
        client.circuit_limits([LOCKED])
