import json
import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast

import httpx2
import pytest
from candle_fakes import FakeHistory, Row, flat, weekdays
from conftest import FakeClock
from picks_seed import ingest, month, standard_rows
from sqlalchemy import Engine, func, insert, select, update
from sqlalchemy.orm import Session
from test_upstox_client import fake_jwt

from alphapulse.clock import IST
from alphapulse.instruments import tracking
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.ledger import accounts
from alphapulse.ledger import transactions as ledger
from alphapulse.market_calendar import Holiday
from alphapulse.market_calendar_store import import_holiday_list
from alphapulse.models import (
    Account,
    HoldingSnapshot,
    IndexBar,
    Instrument,
    PriceBar,
    ProviderStatus,
    RawArtifact,
    UpstoxInstrument,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    JobStatus,
    LoginStatus,
    Provider,
    Source,
    Timeframe,
    TransactionType,
    UpstoxSegment,
    WatchlistBook,
)
from alphapulse.raw_store import RawStore
from alphapulse.scoring import backtest, sector_index
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents
from alphapulse.upstox import open_client
from alphapulse.upstox.bars import refresh_all
from alphapulse.upstox.limiter import UPSTOX_WINDOWS, RateLimiter
from alphapulse.upstox.market_indices import MARKET_INDICES
from alphapulse.watchlist import entries

RELIANCE = "INE002A01018"
HYUNDAI = "INE0V6F01027"
NOT_ON_UPSTOX = "INE118H01025"
# Outside the Nifty 500 list: a watched share and two ETFs, all on Upstox.
WATCHED = "INE00WATCH01"
GOLD = "INF204KB17I5"
SILVER = "INF204KC1402"
INDEX = "NSE_INDEX|Nifty 500"
MARKET = {index.key.wire(): index for index in MARKET_INDICES}
CONSTITUENTS = (
    b"Company Name,Industry,Symbol,Series,ISIN Code\n"
    + f"Reliance Industries Ltd.,Oil Gas & Consumable Fuels,RELIANCE,EQ,{RELIANCE}\n".encode()
    + f"Hyundai Motor India Ltd.,Automobile and Auto Components,HYUNDAI,EQ,{HYUNDAI}\n".encode()
    + f"BSE Ltd.,Financial Services,BSE,EQ,{NOT_ON_UPSTOX}\n".encode()
)
THURSDAY = date(2026, 11, 19)
AFTER_CLOSE = datetime.combine(THURSDAY, time(16, 0), IST)


def eq(isin: str) -> str:
    return f"NSE_EQ|{isin}"


def history(first: date, last: date, close: float = 100.0) -> dict[date, Row]:
    return {day: flat(close + n % 7) for n, day in enumerate(weekdays(first, last))}


def index_history(first: date, close: float = 100.0) -> dict[date, Row]:
    return {day: (*row[:4], None) for day, row in history(first, THURSDAY, close).items()}


def histories() -> dict[str, dict[date, Row]]:
    reliance = history(date(2000, 1, 3), date(2000, 1, 14), 50.0)
    reliance |= history(date(2016, 11, 14), date(2016, 11, 25), 500.0)
    reliance |= history(date(2026, 11, 2), THURSDAY, 1300.0)
    found = {
        eq(RELIANCE): reliance,
        eq(HYUNDAI): history(date(2024, 10, 22), date(2024, 10, 25))
        | history(date(2026, 11, 16), THURSDAY, 2000.0),
        INDEX: index_history(date(2000, 1, 3)),
    }
    for n, wire in enumerate(MARKET):
        found[wire] = index_history(date(2026, 10, 1), 1000.0 + 100 * n)
    return found


class Harness:
    def __init__(self, engine: Engine, tmp_path: Path) -> None:
        self.engine = engine
        self.store = RawStore(tmp_path / "raw")
        self.upstox = FakeHistory(histories())
        self.login = tmp_path / "upstox_analytics_token"
        self.login.write_text(fake_jwt(AFTER_CLOSE + timedelta(days=300)))
        with Session(engine) as session, session.begin():
            import_constituents(
                session,
                self.store,
                index_code=NIFTY_500,
                as_of=date(2026, 9, 30),
                file_name="ind_nifty500list.csv",
                content=CONSTITUENTS,
                now=AFTER_CLOSE,
            )
            artifact = self.store.put(
                session,
                source=Source.UPSTOX,
                name="catalogue",
                content=b"{}",
                content_type="application/x-ndjson",
                fetched_at=AFTER_CLOSE,
            )
            session.execute(
                insert(UpstoxInstrument),
                [
                    listing(eq(isin), UpstoxSegment.NSE_EQ, isin, isin, artifact.id)
                    for isin in (RELIANCE, HYUNDAI, WATCHED, GOLD, SILVER)
                ]
                + [listing(INDEX, UpstoxSegment.NSE_INDEX, None, NIFTY_500, artifact.id)]
                + [
                    listing(wire, UpstoxSegment.NSE_INDEX, None, index.code, artifact.id)
                    for wire, index in MARKET.items()
                    if index.key.segment == UpstoxSegment.NSE_INDEX
                ],
            )

    def watch(self, isin: str) -> None:
        with Session(self.engine) as session, session.begin():
            instrument = entries.instrument_to_watch(session, isin)
            entries.add_manual(session, instrument, WatchlistBook.LONG_TERM, None, now=AFTER_CLOSE)

    def unwatch(self, isin: str) -> None:
        with Session(self.engine) as session, session.begin():
            instrument = entries.instrument_to_watch(session, isin)
            entries.remove(session, instrument, now=AFTER_CLOSE)

    def track(self, isin: str, asset_class: AssetClass) -> None:
        with Session(self.engine) as session, session.begin():
            tracking.track(session, isin, asset_class, now=AFTER_CLOSE)

    def untrack(self, isin: str) -> None:
        with Session(self.engine) as session, session.begin():
            tracking.untrack(session, isin, now=AFTER_CLOSE)

    def hold(self, isin: str, quantity: str, *, sell: bool = False) -> None:
        with Session(self.engine) as session, session.begin():
            account = session.scalar(select(Account)) or accounts.create_account(
                session, AccountKind.DEMAT, "Groww", "Main", now=AFTER_CLOSE
            )
            for type in [TransactionType.BUY] + ([TransactionType.SELL] if sell else []):
                ledger.add_transaction(
                    session,
                    account.id,
                    ledger.InstrumentRef(isin),
                    ledger.Entry(
                        type, THURSDAY, Decimal(quantity), Decimal(100), Decimal(0), True, None
                    ),
                    now=AFTER_CLOSE,
                )

    def in_groww(self, isin: str, synced_on: date) -> None:
        """Groww's sync on `synced_on` lists the ISIN, with no lots in it."""
        with Session(self.engine) as session, session.begin():
            account = session.scalar(select(Account)) or accounts.create_account(
                session, AccountKind.DEMAT, "Groww", "Main", now=AFTER_CLOSE
            )
            instrument = ledger.resolve_instrument(session, isin)
            synced_at = datetime.combine(synced_on, time(8, 50), IST)
            session.add(
                ProviderStatus(
                    provider=Provider.GROWW,
                    status=LoginStatus.OK,
                    checked_at=synced_at,
                    expires_at=synced_at + timedelta(hours=21),
                    http_status=200,
                    synced_at=synced_at,
                    holdings=1,
                )
            )
            session.add(
                HoldingSnapshot(
                    source=Source.GROWW,
                    account_id=account.id,
                    instrument_id=instrument.id,
                    as_of=synced_on,
                    quantity=Decimal(4),
                    average_price=Decimal(390),
                )
            )

    def run(self, at: datetime) -> RunResult:
        def body(context: JobContext) -> int:
            settings = Settings(upstox_analytics_token_file=self.login)
            limiter = RateLimiter(UPSTOX_WINDOWS, clock=lambda: at, sleep=lambda _: None)
            with open_client(
                settings,
                transport=httpx2.MockTransport(self.upstox),
                limiter=limiter,
                clock=lambda: at,
            ) as client:
                return refresh_all(context, client, self.store)

        self.upstox.requests.clear()
        job = JOBS["daily_bars"]
        clock = FakeClock(at, step=timedelta(0))
        return Runner(self.engine, clock=clock).run_now(Job(job.name, "test", job.schedule, body))

    def equity_bars(self, isin: str) -> dict[datetime, tuple[Decimal, int | None]]:
        with Session(self.engine) as session:
            rows = session.execute(
                select(PriceBar.starts_at, PriceBar.close, PriceBar.raw_artifact_id)
                .join(Instrument, Instrument.id == PriceBar.instrument_id)
                .where(Instrument.isin == isin)
            ).all()
        return {starts_at: (close, artifact) for starts_at, close, artifact in rows}

    def index_days(self) -> dict[date, Decimal]:
        with Session(self.engine) as session:
            rows = session.execute(
                select(IndexBar.day, IndexBar.close, IndexBar.volume).where(
                    IndexBar.index_code == NIFTY_500
                )
            ).all()
        assert {volume for _, _, volume in rows} <= {0}
        return {day: close for day, close, _ in rows}

    def closes(self, isin: str) -> dict[date, Decimal]:
        return {
            starts_at.astimezone(IST).date(): close
            for starts_at, (close, _) in self.equity_bars(isin).items()
        }


def listing(
    key: str, segment: UpstoxSegment, isin: str | None, symbol: str, artifact_id: int
) -> dict[str, object]:
    return {
        "instrument_key": key,
        "segment": segment,
        "isin": isin,
        "trading_symbol": symbol,
        "name": symbol,
        "series": "EQ" if isin else "INDEX",
        "security_type": None,
        "first_seen_on": date(2026, 11, 19),
        "raw_artifact_id": artifact_id,
    }


def expected(key: str, through: date = THURSDAY) -> dict[date, Decimal]:
    return {day: Decimal(str(row[3])) for day, row in histories()[key].items() if day <= through}


def summary(caplog: pytest.LogCaptureFixture) -> dict[str, object]:
    (record,) = [r for r in caplog.records if r.getMessage() == "daily bars stored"]
    return vars(record)


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def test_the_first_run_backfills_each_member_on_upstox_and_the_index_from_2000(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.bars"):
        result = harness.run(AFTER_CLOSE)
    assert result.status is JobStatus.SUCCEEDED
    assert harness.closes(RELIANCE) == expected(eq(RELIANCE))
    assert harness.closes(HYUNDAI) == expected(eq(HYUNDAI))
    assert harness.closes(NOT_ON_UPSTOX) == {}
    assert harness.index_days() == expected(INDEX)
    assert {s.astimezone(IST).time() for s in harness.equity_bars(RELIANCE)} == {time(0)}
    assert result.rows_changed == sum(len(expected(key)) for key in histories())
    # 2000 to 2026 is three windows; a 2024 listing stops at the first empty one.
    assert len(harness.upstox.windows(eq(RELIANCE))) == 3
    assert len(harness.upstox.windows(eq(HYUNDAI))) == 2
    assert {start for _, start, _ in harness.upstox.windows()} >= {date(2000, 1, 1)}
    logged = summary(caplog)
    assert (logged["targets"], logged["backfilled"], logged["not_on_upstox"]) == (4, 4, 1)
    assert logged["requests"] == len(harness.upstox.requests)


def test_each_bar_points_at_the_stored_response_it_came_from(harness: Harness) -> None:
    harness.run(AFTER_CLOSE)
    with Session(harness.engine) as session:
        artifacts = {a.id: a for a in session.scalars(select(RawArtifact))}
    for starts_at, (close, artifact_id) in harness.equity_bars(RELIANCE).items():
        assert artifact_id is not None
        artifact = artifacts[artifact_id]
        assert artifact.name.startswith(f"GET /v3/historical-candle/{eq(RELIANCE)}/days/1/")
        candles = json.loads(harness.store.read(artifact.sha256))["data"]["candles"]
        sent = [[row[0], row[4]] for row in candles]
        assert [starts_at.astimezone(IST).isoformat(), float(close)] in sent


def test_a_second_run_after_the_same_close_makes_no_call(harness: Harness) -> None:
    harness.run(AFTER_CLOSE)
    result = harness.run(AFTER_CLOSE + timedelta(hours=1))
    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert harness.upstox.requests == []


def test_no_call_before_the_next_session_closes_even_across_a_holiday(harness: Harness) -> None:
    harness.run(AFTER_CLOSE)
    with Session(harness.engine) as session, session.begin():
        friday = Holiday(date(2026, 11, 20), "Holiday")
        import_holiday_list(session, 2026, [friday], Source.MANUAL, AFTER_CLOSE)
    monday_morning = datetime(2026, 11, 23, 10, 0, tzinfo=IST)
    assert harness.run(monday_morning).rows_changed == 0
    assert harness.upstox.requests == []


def test_a_loaded_holiday_is_not_asked_for_and_ends_the_missing_list_warning(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    missing = "no holiday list for 2026, so every weekday counts as a session"
    with caplog.at_level(logging.WARNING, logger="alphapulse.upstox.bars"):
        harness.run(AFTER_CLOSE)
    assert missing in caplog.messages
    friday = date(2026, 11, 20)
    with Session(harness.engine) as session, session.begin():
        import_holiday_list(session, 2026, [Holiday(friday, "Holiday")], Source.UPSTOX, AFTER_CLOSE)
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="alphapulse.upstox.bars"):
        result = harness.run(datetime.combine(friday, time(17, 0), IST))
    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert harness.upstox.requests == []
    assert missing not in caplog.messages


def test_while_upstox_lacks_the_session_on_the_index_only_the_index_asks_for_it(
    harness: Harness,
) -> None:
    harness.run(AFTER_CLOSE)
    friday = date(2026, 11, 20)
    harness.upstox.histories[eq(RELIANCE)][friday] = flat(3000)
    result = harness.run(datetime.combine(friday, time(17, 0), IST))
    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert harness.upstox.windows() == [(INDEX, THURSDAY, friday)]


def test_the_next_session_tops_up_from_the_overlap_day(harness: Harness) -> None:
    harness.run(AFTER_CLOSE)
    friday = date(2026, 11, 20)
    for key in histories():
        harness.upstox.histories[key][friday] = flat(3000, 0)
    result = harness.run(datetime.combine(friday, time(16, 0), IST))
    assert result.rows_changed == len(histories())
    assert sorted(harness.upstox.windows()) == sorted(
        (key, THURSDAY, friday) for key in histories()
    )
    assert harness.closes(RELIANCE) == expected(eq(RELIANCE)) | {friday: Decimal(3000)}
    assert harness.index_days()[friday] == Decimal(3000)


def test_a_changed_close_on_the_overlap_day_replaces_the_whole_history(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.run(AFTER_CLOSE)
    friday = date(2026, 11, 20)
    # A 1:1 bonus halves every earlier price in Upstox's adjusted series.
    adjusted = {
        day: (o / 2, h / 2, low / 2, c / 2, v)
        for day, (o, h, low, c, v) in histories()[eq(RELIANCE)].items()
    }
    harness.upstox.histories[eq(RELIANCE)] = adjusted | {friday: flat(700)}
    harness.upstox.histories[eq(HYUNDAI)][friday] = flat(2100)
    harness.upstox.histories[INDEX][friday] = flat(3000, 0)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.bars"):
        result = harness.run(datetime.combine(friday, time(16, 0), IST))
    assert result.status is JobStatus.SUCCEEDED
    assert harness.closes(RELIANCE) == {
        day: Decimal(str(row[3])) for day, row in adjusted.items()
    } | {friday: Decimal(700)}
    assert harness.closes(HYUNDAI) == expected(eq(HYUNDAI)) | {friday: Decimal(2100)}
    assert [start for _, start, _ in harness.upstox.windows(eq(RELIANCE))] == [
        THURSDAY,
        date(2016, 11, 21),
        date(2006, 11, 21),
        date(2000, 1, 1),
    ]
    logged = summary(caplog)
    # The market indices ask for Friday too, and Upstox has none for them yet.
    assert (logged["readjusted"], logged["topped_up"], result.rows_changed) == (
        1,
        2 + len(MARKET),
        len(adjusted) + 3,
    )


def test_a_run_stopped_part_way_keeps_what_it_stored_and_the_next_run_resumes(
    harness: Harness,
) -> None:
    harness.upstox.fail_on = eq(HYUNDAI)
    failed = harness.run(AFTER_CLOSE)
    assert failed.status is JobStatus.FAILED
    assert harness.index_days() == expected(INDEX)
    assert harness.closes(RELIANCE) == expected(eq(RELIANCE))
    assert harness.closes(HYUNDAI) == {}

    harness.upstox.fail_on = None
    resumed = harness.run(AFTER_CLOSE + timedelta(minutes=5))
    assert resumed.status is JobStatus.SUCCEEDED
    assert {key for key, _, _ in harness.upstox.windows()} == {eq(HYUNDAI)}
    assert harness.closes(HYUNDAI) == expected(eq(HYUNDAI))


def test_candles_that_cannot_be_bars_are_dropped_and_counted(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    broken = {
        date(2016, 11, 15): (0.0, 0.5, 0.0, 0.1, 62397800),
        date(2026, 11, 16): (3197.95, 3291.5, 3197.95, 3293.35, 0),
        date(2026, 11, 17): (16.44, 16.44, 15.39, 15.64, -81259413),
    }
    harness.upstox.histories[eq(RELIANCE)] |= broken
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.bars"):
        result = harness.run(AFTER_CLOSE)
    assert result.status is JobStatus.SUCCEEDED
    kept = {day: c for day, c in expected(eq(RELIANCE)).items() if day not in broken}
    assert harness.closes(RELIANCE) == kept
    assert summary(caplog)["dropped_candles"] == 3
    (warning,) = [r for r in caplog.records if r.getMessage() == "daily bars dropped candles"]
    assert (vars(warning)["target"], vars(warning)["dropped"]) == (RELIANCE, 3)


def test_a_candle_upstox_sends_in_another_shape_fails_its_target_only(harness: Harness) -> None:
    harness.upstox.histories[eq(RELIANCE)][date(2026, 11, 18)] = cast(Row, ("10", 11, 9, 10, 0))
    result = harness.run(AFTER_CLOSE)
    assert result.status is JobStatus.FAILED
    assert result.error is not None and RELIANCE in result.error
    assert harness.closes(RELIANCE) == {}
    assert harness.closes(HYUNDAI) == expected(eq(HYUNDAI))
    assert harness.index_days() == expected(INDEX)


def test_daily_bars_runs_after_the_close_on_trading_days_and_catches_up_a_long_weekend() -> None:
    job = JOBS["daily_bars"]
    tuesday = datetime(2026, 11, 17, 16, 30, tzinfo=IST)
    slots: list[datetime] = []
    slot = job.trigger.get_next_fire_time(None, tuesday)
    while slot is not None and len(slots) < 4:
        slots.append(slot.astimezone(IST))
        slot = job.trigger.get_next_fire_time(None, slot + timedelta(seconds=1))
    assert [s.strftime("%a %H:%M") for s in slots] == [
        "Tue 17:00",
        "Wed 16:00",
        "Wed 17:00",
        "Thu 16:00",
    ]
    assert job.trading_days_only
    assert job.catch_up is not None and job.catch_up >= timedelta(days=3, hours=18)


OUTSIDE = {
    eq(WATCHED): history(date(2025, 3, 3), THURSDAY, 400.0),
    eq(GOLD): history(date(2007, 3, 8), THURSDAY, 10.0),
    eq(SILVER): history(date(2022, 2, 8), THURSDAY, 70.0),
}


@pytest.fixture
def outside(harness: Harness) -> Harness:
    harness.upstox.histories |= {key: dict(days) for key, days in OUTSIDE.items()}
    return harness


def outside_closes(key: str, through: date = THURSDAY) -> dict[date, Decimal]:
    return {day: Decimal(str(row[3])) for day, row in OUTSIDE[key].items() if day <= through}


def test_targets_come_from_each_source_once(
    outside: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    outside.track(GOLD, AssetClass.GOLD)
    outside.track(SILVER, AssetClass.SILVER)
    for isin in (RELIANCE, WATCHED, GOLD):
        outside.watch(isin)

    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.bars"):
        result = outside.run(AFTER_CLOSE)

    assert result.status is JobStatus.SUCCEEDED
    logged = summary(caplog)
    assert {key: logged[key] for key in logged if key.startswith("from_")} == {
        "from_index": 1,
        "from_market": 1,
        "from_nifty_500": 2,
        "from_watchlist": 2,
        "from_tracked": 1,
        "from_held": 0,
        "from_picks": 0,
    }
    assert (logged["targets"], logged["backfilled"], logged["not_on_upstox"]) == (7, 7, 1)
    # Each target's backfill asks for the newest window once.
    fetched = [key for key, _, last in outside.upstox.windows() if last == THURSDAY]
    assert sorted(fetched) == sorted(
        [INDEX, *MARKET, eq(RELIANCE), eq(HYUNDAI), eq(WATCHED), eq(GOLD), eq(SILVER)]
    )
    assert outside.closes(GOLD) == outside_closes(eq(GOLD))
    assert outside.closes(SILVER) == outside_closes(eq(SILVER))


def test_a_name_held_in_an_open_lot_is_a_target_and_a_sold_out_one_is_not(
    outside: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    outside.hold(WATCHED, "10")
    outside.hold(RELIANCE, "5")
    outside.track(GOLD, AssetClass.GOLD)
    outside.hold(GOLD, "3", sell=True)

    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.bars"):
        result = outside.run(AFTER_CLOSE)

    assert result.status is JobStatus.SUCCEEDED
    logged = summary(caplog)
    assert (logged["from_nifty_500"], logged["from_tracked"], logged["from_held"]) == (2, 1, 1)
    assert outside.closes(WATCHED) == outside_closes(eq(WATCHED))
    assert outside.closes(SILVER) == {}


def test_a_name_in_groww_latest_holdings_is_a_target_without_lots(
    outside: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    outside.in_groww(WATCHED, THURSDAY)

    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.bars"):
        result = outside.run(AFTER_CLOSE)

    assert result.status is JobStatus.SUCCEEDED
    assert summary(caplog)["from_held"] == 1
    assert outside.closes(WATCHED) == outside_closes(eq(WATCHED))


def test_a_fund_pick_outside_the_index_gets_an_instrument_and_is_a_target(
    outside: Harness, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rows = standard_rows()
    rows[34] = {**rows[34], "isin": WATCHED}
    ingest(outside.engine, tmp_path / "funds", month("2026-10", rows), AFTER_CLOSE)

    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.bars"):
        result = outside.run(AFTER_CLOSE)

    assert result.status is JobStatus.SUCCEEDED
    assert summary(caplog)["from_picks"] == 1
    assert outside.closes(WATCHED) == outside_closes(eq(WATCHED))


def test_a_watched_name_outside_the_index_is_backfilled_and_kept_fresh(outside: Harness) -> None:
    outside.watch(WATCHED)
    outside.run(AFTER_CLOSE)
    assert outside.closes(WATCHED) == outside_closes(eq(WATCHED))
    # A 2025 listing: the newest window has bars, the one before it none.
    assert len(outside.upstox.windows(eq(WATCHED))) == 2

    friday = date(2026, 11, 20)
    for key in [*histories(), eq(WATCHED)]:
        outside.upstox.histories[key][friday] = flat(450)
    result = outside.run(datetime.combine(friday, time(16, 0), IST))

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, len(histories()) + 1)
    assert outside.upstox.windows(eq(WATCHED)) == [(eq(WATCHED), THURSDAY, friday)]
    assert outside.closes(WATCHED)[friday] == Decimal(450)


def test_a_name_no_longer_watched_or_tracked_is_not_fetched_and_keeps_its_bars(
    outside: Harness,
) -> None:
    outside.watch(WATCHED)
    outside.track(GOLD, AssetClass.GOLD)
    outside.run(AFTER_CLOSE)
    outside.unwatch(WATCHED)
    outside.untrack(GOLD)

    friday = date(2026, 11, 20)
    for key in [*histories(), *OUTSIDE]:
        outside.upstox.histories[key][friday] = flat(450)
    result = outside.run(datetime.combine(friday, time(16, 0), IST))

    assert result.status is JobStatus.SUCCEEDED
    assert {key for key, _, _ in outside.upstox.windows()} == set(histories())
    assert outside.closes(WATCHED) == outside_closes(eq(WATCHED))
    assert outside.closes(GOLD) == outside_closes(eq(GOLD))


def test_a_new_target_with_bars_stored_resumes_from_its_stored_end(outside: Harness) -> None:
    # A name watched after it left the index keeps the bars stored while it was a member.
    stored_to = date(2026, 11, 13)
    with Session(outside.engine) as session, session.begin():
        instrument = entries.instrument_to_watch(session, WATCHED)
        session.add_all(
            PriceBar(
                instrument_id=instrument.id,
                timeframe=Timeframe.DAY,
                starts_at=datetime.combine(day, time(0), IST),
                open=Decimal(str(o)),
                high=Decimal(str(h)),
                low=Decimal(str(low)),
                close=Decimal(str(c)),
                volume=v,
            )
            for day, (o, h, low, c, v) in OUTSIDE[eq(WATCHED)].items()
            if day <= stored_to
        )
    outside.watch(WATCHED)

    result = outside.run(AFTER_CLOSE)

    assert result.status is JobStatus.SUCCEEDED
    assert outside.upstox.windows(eq(WATCHED)) == [(eq(WATCHED), stored_to, THURSDAY)]
    assert outside.closes(WATCHED) == outside_closes(eq(WATCHED))


def test_only_nifty_50_is_tracked_alongside_the_nifty_500_benchmark(
    harness: Harness,
) -> None:
    harness.run(AFTER_CLOSE)
    with Session(harness.engine) as session:
        stored = dict(
            session.execute(
                select(IndexBar.index_code, func.count()).group_by(IndexBar.index_code)
            ).all()
        )
    assert stored == {NIFTY_500: len(expected(INDEX))} | {
        index.code: len(histories()[wire]) for wire, index in MARKET.items()
    }
    assert set(stored) == {"NIFTY 500", "NIFTY 50"}
    assert not harness.upstox.windows("BSE_INDEX|SENSEX")
    assert not harness.upstox.windows("NSE_INDEX|India VIX")


def test_a_market_index_upstox_no_longer_lists_is_skipped_and_named(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    with Session(harness.engine) as session, session.begin():
        session.execute(
            update(UpstoxInstrument)
            .where(UpstoxInstrument.instrument_key == "NSE_INDEX|Nifty 50")
            .values(removed_on=THURSDAY)
        )
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.bars"):
        assert harness.run(AFTER_CLOSE).status is JobStatus.SUCCEEDED
    assert harness.upstox.windows("NSE_INDEX|Nifty 50") == []
    (warning,) = [r for r in caplog.records if r.getMessage().startswith("market indices not")]
    assert vars(warning)["indices"] == ["NIFTY 50"]
    assert summary(caplog)["from_market"] == len(MARKET) - 1


def test_no_market_index_enters_sector_scoring(harness: Harness) -> None:
    harness.run(AFTER_CLOSE)
    with Session(harness.engine) as session:
        instruments = set(session.scalars(select(Instrument.id)))
    friday = date(2026, 11, 20)
    # Far from the Nifty 500's level, so a reading that mixed them in would show.
    for wire in MARKET:
        harness.upstox.histories[wire][friday] = flat(99_999, 0)

    # While the Nifty 500 lacks the session, no market index asks for it either.
    harness.run(datetime.combine(friday, time(17, 0), IST))
    assert harness.upstox.windows() == [(INDEX, THURSDAY, friday)]

    harness.upstox.histories[INDEX][friday] = flat(3000, 0)
    harness.run(datetime.combine(friday, time(18, 0), IST))
    with Session(harness.engine) as session:
        on_friday = set(session.scalars(select(IndexBar.index_code).where(IndexBar.day == friday)))
        assert on_friday == {NIFTY_500, *(index.code for index in MARKET.values())}
        assert sector_index.index_close(session, friday) == sector_index.Close(
            friday, Decimal(3000)
        )
        month_ends: dict[tuple[int, int], tuple[date, Decimal]] = {}
        for day, close in sorted(expected(INDEX).items()):
            if day < date(2026, 11, 1):
                month_ends[day.year, day.month] = day, close
        ends = backtest.month_ends(session, date(2026, 12, 1))
        assert [(end.day, end.close) for end in ends] == list(month_ends.values())
        basket = sector_index.basket(session, at=datetime.combine(friday, time(18), IST))
        assert {member.instrument_id for member in basket.members} <= instruments
        assert set(session.scalars(select(Instrument.id))) == instruments
