import base64
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from candle_fakes import FakeHistory, candles_body, flat, stamp

from alphapulse.models.enums import FundamentalLine, PeriodKind, StatementBasis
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
from alphapulse.upstox.client import INSTRUMENTS_URL
from alphapulse.upstox.keys import EquityKey, IndexKey
from alphapulse.upstox.limiter import UPSTOX_WINDOWS, RateLimiter
from alphapulse.upstox.login import read_login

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


INCOME = "https://api.upstox.com/v2/fundamentals/INE002A01018/income-statement"


@pytest.mark.parametrize(
    "url",
    [
        f"{INCOME}?type=consolidated&time_period=quarterly",
        f"{INCOME}?type=consolidated&time_period=yearly",
        f"{INCOME}?type=standalone&time_period=quarterly",
        f"{INCOME}?type=standalone&time_period=yearly",
    ],
)
def test_the_income_statement_is_allowlisted_for_each_basis_and_period(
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
        f"{INCOME}?time_period=quarterly&type=consolidated",
        f"{INCOME}?type=consolidated&time_period=monthly",
        f"{INCOME}?type=consolidated&time_period=quarterly&type=standalone",
        f"{INCOME}/extra?type=consolidated&time_period=quarterly",
        "https://api.upstox.com/v2/fundamentals/INE002A01018/balance-sheet"
        "?type=consolidated&time_period=quarterly",
        "https://api.upstox.com/v2/fundamentals/NSE_EQ%7CINE002A01018/income-statement"
        "?type=consolidated&time_period=quarterly",
        f"{STATUS_URL}?type=consolidated&time_period=quarterly",
    ],
    ids=[
        "no query",
        "extra parameter",
        "reordered",
        "unknown period",
        "repeated parameter",
        "longer path",
        "other statement",
        "instrument key",
        "query on another route",
    ],
)
def test_only_the_income_statement_with_its_exact_parameters_is_allowlisted(
    harness: Harness, url: str
) -> None:
    with harness.client() as client, pytest.raises(ForbiddenRequestError):
        client._http.get(url)
    assert harness.upstox.requests == []


FIXTURES = Path(__file__).parent / "fixtures" / "upstox"
RELIANCE_QUARTERS = FIXTURES / "income-statement-reliance-consolidated-quarterly.json"


def income_answer(content: bytes) -> Callable[[httpx2.Request], httpx2.Response]:
    return lambda _: httpx2.Response(200, content=content, headers=JSON)


def test_an_income_statement_comes_back_in_crore_as_sent_by_the_month_each_period_ends(
    harness: Harness,
) -> None:
    harness.upstox.answer = income_answer(RELIANCE_QUARTERS.read_bytes())
    with harness.client() as client:
        statement = client.income_statement(
            "INE002A01018", StatementBasis.CONSOLIDATED, PeriodKind.QUARTERLY
        )
    (request,) = harness.upstox.requests
    assert str(request.url) == f"{INCOME}?type=consolidated&time_period=quarterly"
    assert request.headers["Authorization"] == f"Bearer {harness.jwt}"
    assert statement.body == RELIANCE_QUARTERS.read_bytes()
    assert len(statement.values) == 12
    assert statement.values[(date(2026, 9, 1), FundamentalLine.REVENUE)] == Decimal(336394)
    assert statement.values[(date(2025, 12, 1), FundamentalLine.OPERATING_PROFIT)] == Decimal(29697)
    assert statement.values[(date(2026, 3, 1), FundamentalLine.NET_PROFIT)] == Decimal(20616)


def test_a_company_without_such_accounts_has_a_statement_with_no_values(
    harness: Harness,
) -> None:
    harness.upstox.answer = income_answer((FIXTURES / "income-statement-empty.json").read_bytes())
    with harness.client() as client:
        statement = client.income_statement(
            "INE01TY01017", StatementBasis.CONSOLIDATED, PeriodKind.QUARTERLY
        )
    assert statement.values == {}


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
    harness.upstox.answer = income_answer(content.replace(*change, 1).encode())
    with harness.client() as client, pytest.raises(UpstoxResponseError, match="bad statement"):
        client.income_statement("INE002A01018", StatementBasis.CONSOLIDATED, PeriodKind.QUARTERLY)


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
