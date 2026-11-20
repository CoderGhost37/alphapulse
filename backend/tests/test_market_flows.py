"""FII and DII cash market flows from Upstox. The fixtures are Upstox's answers of 21 Nov 2026,
trimmed to the 5 newest sessions. The history the fake serves is made up.
"""

import json
import logging
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs

import httpx2
import pytest
from candle_fakes import weekdays
from conftest import FakeClock
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from test_upstox_client import Harness as ClientHarness
from test_upstox_client import fake_jwt

from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import MarketFlow, RawArtifact
from alphapulse.models.enums import FlowParticipant, JobStatus
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox import ROUTES, ForbiddenRequestError, Route, UpstoxResponseError, open_client
from alphapulse.upstox.fii_dii import HISTORY_START, current_figures, store_flows

FIXTURES = Path(__file__).parent / "fixtures" / "upstox"
JSON = {"Content-Type": "application/json"}
CASH = "NSE_EQ|CASH"
FII, DII = FlowParticipant.FII, FlowParticipant.DII
MARKET = "https://api.upstox.com/v2/market"
FRIDAY = date(2026, 11, 20)
FRIDAY_EVENING = datetime.combine(FRIDAY, time(19, 0), IST)


@pytest.fixture
def client_harness(tmp_path: Path) -> ClientHarness:
    return ClientHarness(tmp_path)


def serve_file(name: str) -> Callable[[httpx2.Request], httpx2.Response]:
    return lambda _: httpx2.Response(200, content=(FIXTURES / name).read_bytes(), headers=JSON)


def test_fii_and_dii_come_back_oldest_first_in_crore_by_ist_session(
    client_harness: ClientHarness,
) -> None:
    client_harness.upstox.answer = serve_file("fii-cash-daily.json")
    with client_harness.client() as client:
        fii = client.market_flows(FII)
        client_harness.upstox.answer = serve_file("dii-cash-daily.json")
        dii = client.market_flows(DII, date(2026, 11, 20))

    assert [row.day for row in fii.rows] == weekdays(date(2026, 11, 16), FRIDAY)
    newest = fii.rows[-1]
    assert (newest.segment, newest.buy, newest.sell) == (
        CASH,
        Decimal("23596.4"),
        Decimal("13287.98"),
    )
    assert newest.net == Decimal("10308.42")
    assert (dii.rows[-1].day, dii.rows[-1].net) == (FRIDAY, Decimal("-4859.80"))
    sent = [request.url.raw_path.decode() for request in client_harness.upstox.requests]
    assert sent == [
        "/v2/market/fii?data_type=NSE_EQ%7CCASH&interval=1D",
        "/v2/market/dii?data_type=NSE_EQ%7CCASH&interval=1D&from=2026-11-20",
    ]
    assert fii.body == (FIXTURES / "fii-cash-daily.json").read_bytes()


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?data_type=NSE_EQ%7CCASH&interval=1M",
        "?data_type=NSE_FO%7CINDEX_FUTURES&interval=1D",
        "?data_type=NSE_EQ|CASH&interval=1D",
        "?interval=1D&data_type=NSE_EQ%7CCASH",
        "?data_type=NSE_EQ%7CCASH&interval=1D&from=20-11-2026",
        "?data_type=NSE_EQ%7CCASH&interval=1D&from=2026-11-20&to=2026-11-21",
        "?data_type=NSE_EQ%7CCASH&data_type=NSE_FO%7CSTOCK_OPTIONS&interval=1D",
    ],
    ids=[
        "no query",
        "monthly",
        "derivatives",
        "unescaped pipe",
        "reordered",
        "other date shape",
        "extra parameter",
        "two segments",
    ],
)
@pytest.mark.parametrize("participant", ["fii", "dii"])
def test_only_the_daily_cash_query_is_allowlisted(
    client_harness: ClientHarness, participant: str, query: str
) -> None:
    with client_harness.client() as client, pytest.raises(ForbiddenRequestError):
        client._http.get(f"{MARKET}/{participant}{query}")
    assert client_harness.upstox.requests == []


def test_fii_and_dii_share_their_own_limiter_bucket() -> None:
    buckets = {route: ROUTES[route].bucket or route for route in Route}
    assert buckets[Route.FII_FLOWS] == buckets[Route.DII_FLOWS]
    others = {
        bucket
        for route, bucket in buckets.items()
        if route not in (Route.FII_FLOWS, Route.DII_FLOWS)
    }
    assert buckets[Route.FII_FLOWS] not in others


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ({"time_stamp": 1795113000000, "buy_amount": "1", "sell_amount": 1}, "buy_amount"),
        ({"time_stamp": 1795113000000, "buy_amount": 1, "sell_amount": -1}, "below 0"),
        ({"time_stamp": 1795115000000, "buy_amount": 1, "sell_amount": 1}, "IST midnight"),
        ({"buy_amount": 1, "sell_amount": 1}, "time_stamp"),
    ],
    ids=["text amount", "negative", "not midnight", "no time"],
)
def test_a_row_in_another_shape_fails_the_read(
    client_harness: ClientHarness, row: dict[str, object], reason: str
) -> None:
    body = json.dumps({"status": "success", "data": {CASH: [row]}}).encode()
    client_harness.upstox.answer = lambda _: httpx2.Response(200, content=body, headers=JSON)
    with client_harness.client() as client, pytest.raises(UpstoxResponseError, match=reason):
        client.market_flows(FII)


class FakeFlows:
    """Serves each participant's days as Upstox does: the 30 sessions up to `from`, or the
    latest 30, newest first.
    """

    def __init__(self, days: list[date]) -> None:
        self.figures: dict[FlowParticipant, dict[date, tuple[str, str]]] = {
            FII: {day: (f"{1000 + n}.25", f"{900 + 2 * n}.5") for n, day in enumerate(days)},
            DII: {day: (f"{800 + n}.75", f"{850 - n}.1") for n, day in enumerate(days)},
        }
        self.requests: list[tuple[FlowParticipant, date | None]] = []
        self.broken = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        participant = FlowParticipant(request.url.path.rsplit("/", 1)[1])
        sent = request.url.raw_path.decode().partition("?")[2]
        through = parse_qs(sent).get("from")
        last = date.fromisoformat(through[0]) if through else None
        self.requests.append((participant, last))
        if self.broken:
            body = {"status": "success", "data": {CASH: [{"time_stamp": "today"}]}}
            return httpx2.Response(200, content=json.dumps(body).encode(), headers=JSON)
        held = self.figures[participant]
        days = sorted((d for d in held if last is None or d <= last), reverse=True)[:30]
        rows = [
            {
                "time_stamp": int(datetime.combine(day, time(0), IST).timestamp() * 1000),
                "buy_amount": float(held[day][0]),
                "sell_amount": float(held[day][1]),
                "buy_contracts": 0,
                "oi_amount": 0.0,
            }
            for day in days
        ]
        body = {"status": "success", "data": {CASH: rows}}
        return httpx2.Response(200, content=json.dumps(body).encode(), headers=JSON)


class JobHarness:
    def __init__(self, engine: Engine, tmp_path: Path) -> None:
        self.engine = engine
        self.store = RawStore(tmp_path / "raw")
        self.login = tmp_path / "upstox_analytics_token"
        self.login.write_text(fake_jwt(FRIDAY_EVENING + timedelta(days=300)))
        self.upstox = FakeFlows(weekdays(HISTORY_START, FRIDAY))

    def run(self, at: datetime) -> RunResult:
        def body(context: JobContext) -> int:
            settings = Settings(upstox_analytics_token_file=self.login)
            with open_client(
                settings, transport=httpx2.MockTransport(self.upstox), clock=lambda: at
            ) as client:
                return store_flows(context, client, self.store)

        self.upstox.requests.clear()
        job = JOBS["fii_dii"]
        clock = FakeClock(at, step=timedelta(0))
        return Runner(self.engine, clock=clock).run_now(Job(job.name, "test", job.schedule, body))

    def current(self, participant: FlowParticipant) -> dict[date, tuple[Decimal, Decimal]]:
        with Session(self.engine) as session:
            held = current_figures(session, participant)
        assert {segment for segment, _ in held} <= {CASH}
        return {day: figures for (_, day), figures in held.items()}

    def stored_rows(self) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(MarketFlow)) or 0

    def expected(self, participant: FlowParticipant) -> dict[date, tuple[Decimal, Decimal]]:
        return {
            day: (Decimal(buy), Decimal(sell))
            for day, (buy, sell) in self.upstox.figures[participant].items()
        }


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> JobHarness:
    return JobHarness(clean_ops, tmp_path)


def rows(result: RunResult) -> int:
    assert result.status is JobStatus.SUCCEEDED, result.error
    assert result.rows_changed is not None
    return result.rows_changed


def test_the_first_run_backfills_both_from_april_2026_in_30_session_windows(
    harness: JobHarness, caplog: pytest.LogCaptureFixture
) -> None:
    sessions = weekdays(HISTORY_START, FRIDAY)
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.fii_dii"):
        assert rows(harness.run(FRIDAY_EVENING)) == 2 * len(sessions)

    assert harness.current(FII) == harness.expected(FII)
    assert harness.current(DII) == harness.expected(DII)
    windows = -(-len(sessions) // 30)
    fii_asks = [through for who, through in harness.upstox.requests if who is FII]
    assert len(fii_asks) == windows
    assert fii_asks[0] is None
    assert fii_asks[1] == sessions[-30] - timedelta(days=1)
    assert min(through for through in fii_asks[1:] if through) > HISTORY_START
    (logged,) = [r for r in caplog.records if r.getMessage() == "FII and DII flows stored"]
    assert (vars(logged)["fii_through"], vars(logged)["requests"]) == (str(FRIDAY), 2 * windows)


def test_net_is_buy_less_sell_and_each_figure_points_at_its_response(
    harness: JobHarness,
) -> None:
    harness.run(FRIDAY_EVENING)
    with Session(harness.engine) as session:
        flow = session.get_one(MarketFlow, (FRIDAY, FII, CASH, FRIDAY_EVENING))
        artifact = session.get_one(RawArtifact, flow.raw_artifact_id)
    buy, sell = harness.upstox.figures[FII][FRIDAY]
    assert flow.net == Decimal(buy) - Decimal(sell)
    assert artifact.name == "GET /v2/market/fii?data_type=NSE_EQ%7CCASH&interval=1D"
    assert artifact.fetched_at == FRIDAY_EVENING


def test_a_rerun_with_the_session_stored_asks_nothing_and_writes_nothing(
    harness: JobHarness,
) -> None:
    harness.run(FRIDAY_EVENING)
    before = harness.stored_rows()
    for later in (FRIDAY_EVENING + timedelta(hours=1), datetime(2026, 11, 22, 19, 0, tzinfo=IST)):
        assert rows(harness.run(later)) == 0
        assert harness.upstox.requests == []
    assert harness.stored_rows() == before


def test_a_figure_not_out_at_19_00_is_caught_the_next_morning(harness: JobHarness) -> None:
    harness.run(FRIDAY_EVENING)
    monday = date(2026, 11, 23)
    assert rows(harness.run(datetime.combine(monday, time(19, 0), IST))) == 0
    assert harness.upstox.requests == [(FII, None), (DII, None)]

    harness.upstox.figures[FII][monday] = ("1500", "1600.5")
    harness.upstox.figures[DII][monday] = ("1700", "1200")
    assert rows(harness.run(datetime(2026, 11, 24, 8, 0, tzinfo=IST))) == 2
    assert harness.current(FII)[monday] == (Decimal(1500), Decimal("1600.5"))
    assert harness.upstox.requests == [(FII, None), (DII, None)]


def test_fii_dii_runs_at_19_00_and_08_00_ist_every_day_and_catches_up() -> None:
    job = JOBS["fii_dii"]
    slots: list[str] = []
    slot = job.trigger.get_next_fire_time(None, FRIDAY_EVENING - timedelta(minutes=1))
    while slot is not None and len(slots) < 4:
        slots.append(slot.astimezone(IST).strftime("%a %H:%M"))
        slot = job.trigger.get_next_fire_time(None, slot + timedelta(seconds=1))
    assert slots == ["Fri 19:00", "Sat 08:00", "Sat 19:00", "Sun 08:00"]
    # Saturday's 08:00 slot is the catch-up for Friday's figure.
    assert not job.trading_days_only
    assert job.catch_up == timedelta(hours=12)


def test_a_revised_figure_adds_a_row_and_keeps_the_one_known_before(
    harness: JobHarness,
) -> None:
    harness.run(FRIDAY_EVENING)
    thursday, monday = date(2026, 11, 19), date(2026, 11, 23)
    harness.upstox.figures[FII][thursday] = ("9999.5", "1")
    for participant in FlowParticipant:
        harness.upstox.figures[participant][monday] = ("1", "2")
    monday_evening = datetime.combine(monday, time(19, 0), IST)

    assert rows(harness.run(monday_evening)) == 3
    assert harness.current(FII)[thursday] == (Decimal("9999.5"), Decimal(1))
    with Session(harness.engine) as session:
        kept = session.scalars(
            select(MarketFlow)
            .where(MarketFlow.participant == FII, MarketFlow.day == thursday)
            .order_by(MarketFlow.known_from)
        ).all()
    assert [row.known_from for row in kept] == [FRIDAY_EVENING, monday_evening]
    assert kept[0].buy == Decimal(1000 + weekdays(HISTORY_START, FRIDAY).index(thursday)) + Decimal(
        "0.25"
    )
    assert kept[1].net == Decimal("9998.5")


def test_a_long_gap_is_filled_back_to_the_last_stored_session(harness: JobHarness) -> None:
    harness.run(FRIDAY_EVENING)
    later = weekdays(date(2026, 11, 23), date(2027, 1, 29))
    for participant in FlowParticipant:
        for n, day in enumerate(later):
            harness.upstox.figures[participant][day] = (str(n + 1), "1")

    assert rows(harness.run(datetime.combine(later[-1], time(19, 0), IST))) == 2 * len(later)
    assert [through for who, through in harness.upstox.requests if who is FII] == [
        None,
        later[-30] - timedelta(days=1),
    ]
    assert harness.current(DII) == harness.expected(DII)


def test_a_bad_answer_fails_the_run_and_stores_nothing(harness: JobHarness) -> None:
    harness.upstox.broken = True
    result = harness.run(FRIDAY_EVENING)
    assert result.status is JobStatus.FAILED
    assert result.error is not None and "time_stamp" in result.error
    assert harness.stored_rows() == 0
