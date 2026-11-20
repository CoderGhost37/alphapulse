import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.models import (
    CapList,
    CapListCapture,
    CapListEntry,
    FundamentalSnapshot,
    IndexBar,
    Instrument,
    PriceBar,
    RawArtifact,
    SectorBacktest,
    SectorBacktestMonth,
)
from alphapulse.models.enums import (
    CapCategory,
    Factor,
    FundamentalLine,
    JobStatus,
    PeriodKind,
    Source,
    Statement,
    StatementBasis,
    Timeframe,
)
from alphapulse.raw_store import RawStore
from alphapulse.scoring.backtest import compute, month_ends, take_backtest, window
from alphapulse.scoring.runs import FactorWeights, TakeOutcome, set_factor_weights
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents

NOW = datetime(2026, 11, 19, 4, 30, tzinfo=UTC)
FIRST_BAR = date(2024, 7, 1)
LAST_BAR = date(2026, 11, 18)
# No session on Friday 31 Oct 2025, so October's last is Thursday the 30th.
HOLIDAY = date(2025, 10, 31)

INDUSTRIES = {
    "it": "Information Technology",
    "healthcare": "Healthcare",
    "capital_goods": "Capital Goods",
    "autos": "Automobile and Auto Components",
    "fmcg": "Fast Moving Consumer Goods",
    "power": "Power",
}
# Yearly growth of each sector's one member, highest first. Prices compound smoothly, so
# relative strength, breadth and earnings all rank the sectors in this order.
GROWTH = {
    "capital_goods": 0.40,
    "power": 0.25,
    "autos": 0.10,
    "fmcg": -0.05,
    "it": -0.15,
    "healthcare": -0.30,
}
RS_ONLY = {factor.value: "0" for factor in Factor} | {Factor.RELATIVE_STRENGTH.value: "1"}


@dataclass(frozen=True)
class Market:
    growth: Mapping[str, float]
    last_bar: date = LAST_BAR
    # From this day each member falls at three times the rate it rose before.
    reversal: date | None = None
    statements: bool = False


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def price(growth: float, day: date, reversal: date | None) -> Decimal:
    years = (day - FIRST_BAR).days / 365
    if reversal is not None and day > reversal:
        turned = (reversal - FIRST_BAR).days / 365
        years = turned - 3 * (years - turned)
    return Decimal(f"{100 * math.exp(growth * years):.4f}")


def sessions(last: date) -> list[date]:
    days = []
    day = FIRST_BAR
    while day <= last:
        if day.weekday() < 5 and day != HOLIDAY:
            days.append(day)
        day += timedelta(days=1)
    return days


def seed(session: Session, store: RawStore, market: Market) -> None:
    codes = list(market.growth)
    rows = "".join(
        f"Company {n},{INDUSTRIES[code]},S{n},EQ,{isin(n)}\n"
        for n, code in enumerate(codes, start=1)
    )
    import_constituents(
        session,
        store,
        index_code=NIFTY_500,
        as_of=date(2026, 9, 30),
        file_name="ind_nifty500list.csv",
        content=f"Company Name,Industry,Symbol,Series,ISIN Code\n{rows}".encode(),
        now=NOW,
    )
    artifact = RawArtifact(
        source=Source.UPSTOX,
        name="bars",
        sha256="0" * 64,
        content_type="application/json",
        size_bytes=0,
    )
    session.add(artifact)
    session.flush()
    cap_list = CapList(sha256="1" * 64, period_end=date(2026, 6, 30), entries=len(codes))
    session.add(cap_list)
    session.flush()
    session.add_all(
        CapListEntry(
            list_id=cap_list.id,
            isin=isin(n),
            rank=n,
            company_name=f"Company {n}",
            category=CapCategory.LARGE,
            average_crore=Decimal(1000),
        )
        for n in range(1, len(codes) + 1)
    )
    session.add(
        CapListCapture(
            list_id=cap_list.id,
            raw_artifact_id=artifact.id,
            captured_at=datetime(2026, 7, 15, tzinfo=UTC),
        )
    )
    ids = dict(session.execute(select(Instrument.isin, Instrument.id)).all())
    days = sessions(market.last_bar)
    session.add_all(
        PriceBar(
            instrument_id=ids[isin(n)],
            timeframe=Timeframe.DAY,
            starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
            open=close,
            high=close,
            low=close,
            close=close,
            volume=1,
        )
        for n, code in enumerate(codes, start=1)
        for day in days
        for close in [price(market.growth[code], day, market.reversal)]
    )
    session.add_all(
        IndexBar(
            index_code=NIFTY_500,
            day=day,
            open=Decimal(1000),
            high=Decimal(1000),
            low=Decimal(1000),
            close=Decimal(1000),
            volume=0,
            raw_artifact_id=artifact.id,
        )
        for day in days
    )
    if market.statements:
        # Years ending Sep 2025 and Sep 2024, stored long after both: public from Nov 2025.
        session.add_all(
            FundamentalSnapshot(
                statement=Statement.INCOME,
                instrument_id=ids[isin(n)],
                basis=StatementBasis.CONSOLIDATED,
                period_kind=PeriodKind.YEARLY,
                period_month=month,
                line=line,
                known_from=NOW - timedelta(days=1),
                value=value,
                raw_artifact_id=artifact.id,
            )
            for n, code in enumerate(codes, start=1)
            for month, value in (
                (date(2024, 9, 1), Decimal(100)),
                (date(2025, 9, 1), Decimal(f"{100 * (1 + market.growth[code]):.2f}")),
            )
            for line in (FundamentalLine.REVENUE, FundamentalLine.NET_PROFIT)
        )
    session.flush()


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def forward(growth: float, start: date, end: date) -> Decimal:
    found = (price(growth, end, None) / price(growth, start, None) - 1) * 100
    return found.quantize(Decimal("0.0001"))


def test_month_ends_are_each_complete_months_last_session(
    session: Session, store: RawStore
) -> None:
    seed(session, store, Market(GROWTH))

    found = [close.day for close in month_ends(session, NOW.date())]

    assert found[0] == date(2024, 7, 31)
    assert date(2025, 10, 30) in found
    assert date(2025, 10, 31) not in found
    # November's newest bar is not its last session, so October is the last month.
    assert found[-1] == date(2026, 10, 30)
    assert len(found) == 28


def test_the_top_third_beats_the_bottom_when_momentum_persists(
    session: Session, store: RawStore
) -> None:
    seed(session, store, Market(GROWTH, statements=True))

    found = compute(session, now=NOW)

    months = [month.month_end for month in found.months]
    # Relative strength needs a close a year before the month a month back: Jul 2025 is the
    # first. Jul 2026 is the last with 3 months of sessions after it, Apr 2026 with 6.
    assert (months[0], months[-1], len(months)) == (date(2025, 7, 31), date(2026, 7, 31), 13)
    assert [len(month.windows) for month in found.months] == [2] * 10 + [1] * 3
    for month in found.months:
        for tested in month.windows.values():
            assert tested.third == 2
            assert tested.top == ("capital_goods", "power")
            assert tested.bottom == ("it", "healthcare")
            assert tested.spread is not None and tested.spread > 0
    july = found.months[0].windows[3]
    july_end, oct_end = date(2025, 7, 31), date(2025, 10, 30)
    assert july.end == oct_end
    expected_top = (forward(0.40, july_end, oct_end) + forward(0.25, july_end, oct_end)) / 2
    expected_bottom = (forward(-0.15, july_end, oct_end) + forward(-0.30, july_end, oct_end)) / 2
    assert july.top_return == expected_top.quantize(Decimal("0.0001"))
    assert july.bottom_return == expected_bottom.quantize(Decimal("0.0001"))
    assert july.nifty_return == 0
    assert july.top_less_nifty == july.top_return


def test_the_top_third_loses_when_momentum_reverses(session: Session, store: RawStore) -> None:
    # Bars stop in Jan 2026, before the reversal turns the 6-month window of relative strength.
    seed(session, store, Market(GROWTH, last_bar=date(2026, 1, 15), reversal=date(2025, 7, 31)))
    set_factor_weights(session, FactorWeights.parse(RS_ONLY), now=NOW)

    result = take_backtest(session, now=NOW)

    run = session.get_one(SectorBacktest, result.run_id)
    assert run.settings["factors_read"] == ["relative_strength"]
    assert run.settings["factors_unweighed"] == ["earnings_momentum", "valuation", "breadth"]
    overall = run.summary["3"]["overall"]
    assert (overall["months"], overall["hits"], overall["hit_rate"]) == (3, 0, "0.00")
    assert Decimal(overall["mean_spread"]) < 0
    assert run.summary["3"]["by_year"].keys() == {"2025"}


def test_a_factor_without_history_is_left_out_until_it_has_one(
    session: Session, store: RawStore
) -> None:
    seed(session, store, Market(GROWTH, statements=True))

    found = compute(session, now=NOW)

    used = {month.month_end: month.factors for month in found.months}
    price_only = (Factor.RELATIVE_STRENGTH, Factor.BREADTH)
    every = (Factor.EARNINGS_MOMENTUM, Factor.RELATIVE_STRENGTH, Factor.BREADTH)
    assert [used[day] for day in sorted(used)][:4] == [price_only] * 4
    assert used[date(2025, 11, 28)] == every
    assert used[date(2026, 7, 31)] == every
    assert found.settings["factors_unweighed"] == ["valuation"]
    assert found.settings["reader_methods"] == ["annual/1"]


def test_sectors_without_a_composite_or_a_return_are_not_ranked_into_a_third() -> None:
    ranked = ["a", "b", "c", "d", "e", "f", "g"]
    returns: dict[str, Decimal | None] = {code: Decimal(n) for n, code in enumerate(ranked)}

    odd = window(3, date(2026, 1, 30), ranked, returns, Decimal(1))
    assert (odd.sectors, odd.third, odd.top, odd.bottom) == (7, 2, ("a", "b"), ("f", "g"))
    assert (odd.top_return, odd.bottom_return, odd.spread) == (
        Decimal("0.5"),
        Decimal("5.5"),
        Decimal("-5.0"),
    )
    assert odd.top_less_nifty == Decimal("-0.5")

    returns["g"] = None
    six = window(3, date(2026, 1, 30), ranked, returns, None)
    assert (six.third, six.bottom, six.top_less_nifty) == (2, ("e", "f"), None)

    returns["f"] = returns["e"] = None
    four = window(3, date(2026, 1, 30), ranked, returns, None)
    assert (four.sectors, four.third, four.spread) == (4, 0, None)


def test_tied_composites_rank_in_funnel_order(session: Session, store: RawStore) -> None:
    tied = dict(GROWTH) | {"healthcare": GROWTH["it"]}
    seed(session, store, Market(tied))

    found = compute(session, now=NOW)

    for month in found.months:
        by_code = {sector.sector_code: sector for sector in month.sectors}
        it, healthcare = by_code["it"], by_code["healthcare"]
        assert it.composite == healthcare.composite
        assert it.rank is not None and healthcare.rank == it.rank + 1


def test_an_unchanged_rerun_writes_nothing(session: Session, store: RawStore) -> None:
    seed(session, store, Market(GROWTH))

    first = take_backtest(session, now=NOW)
    again = take_backtest(session, now=NOW + timedelta(days=1))
    set_factor_weights(session, FactorWeights.parse(RS_ONLY), now=NOW)
    reweighed = take_backtest(session, now=NOW + timedelta(days=2))

    assert (first.outcome, first.rows_written) == (TakeOutcome.TAKEN, 1 + 13)
    assert (again.outcome, again.run_id, again.rows_written) == (
        TakeOutcome.UNCHANGED,
        first.run_id,
        0,
    )
    assert reweighed.outcome == TakeOutcome.TAKEN
    stored = session.scalars(
        select(SectorBacktestMonth.month_end).where(SectorBacktestMonth.run_id == first.run_id)
    ).all()
    assert len(stored) == 13


JOB = JOBS["backtest_sectors"]


def test_the_job_fires_on_weekend_mornings_after_the_research_run() -> None:
    friday = datetime(2026, 11, 27, 12, 0, tzinfo=IST)
    backtest = JOB.trigger.get_next_fire_time(None, friday)
    research = JOBS["score_sectors"].trigger.get_next_fire_time(None, friday)

    assert backtest == datetime(2026, 11, 28, 10, 30, tzinfo=IST)
    assert research is not None and research < backtest


def test_the_job_takes_one_backtest_a_month(clean_ops: Engine, tmp_path: Path) -> None:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"), Market(GROWTH))
        session.commit()

    def run_at(moment: datetime) -> int | None:
        result = Runner(clean_ops, clock=FakeClock(moment, step=timedelta(0))).run_now(JOB)
        assert result.status is JobStatus.SUCCEEDED
        return result.rows_changed

    assert run_at(NOW) == 14
    assert run_at(NOW + timedelta(days=2)) == 0
    with Session(clean_ops) as session:
        (run,) = session.scalars(select(SectorBacktest)).all()
    assert run.job_run_id is not None


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def test_the_api_sends_the_latest_backtest_with_running_spreads(
    client: TestClient, clean_ops: Engine, tmp_path: Path
) -> None:
    assert client.get("/api/sectors/backtest").json() == {"backtest": None}
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"), Market(GROWTH))
        take_backtest(session, now=NOW)
        session.commit()

    found = client.get("/api/sectors/backtest").json()["backtest"]

    assert (found["first_month"], found["last_month"]) == ("2025-07-31", "2026-07-31")
    assert [factor["factor"] for factor in found["factors"]] == [
        "earnings_momentum",
        "relative_strength",
        "breadth",
    ]
    assert [(f["factor"], f["weight"]) for f in found["unweighed"]] == [("valuation", "0.00")]
    assert found["cap_list_period_end"] == "2026-06-30"
    (three, six) = found["summary"]
    assert (three["months"], three["overall"]["months"], three["overall"]["hit_rate"]) == (
        3,
        13,
        "100.00",
    )
    assert six["overall"]["months"] == 10
    assert [year["year"] for year in three["by_year"]] == [2025, 2026]
    spreads = [Decimal(month["windows"][0]["spread"]) for month in found["months"]]
    running = [Decimal(month["windows"][0]["cumulative_spread"]) for month in found["months"]]
    assert running[-1] == sum(spreads, Decimal(0))
    july = found["months"][0]["windows"][0]
    assert [sector["name"] for sector in july["top"]] == ["Capital goods", "Power"]
    assert found["months"][0]["factors"] == ["relative_strength", "breadth"]
