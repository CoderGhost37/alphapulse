from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import (
    CapList,
    CapListCapture,
    CapListEntry,
    FundamentalSnapshot,
    Instrument,
    PriceBar,
    RawArtifact,
)
from alphapulse.models.enums import (
    CapCategory,
    Factor,
    FactorRunStatus,
    FundamentalLine,
    PeriodKind,
    ScaleRule,
    Source,
    Statement,
    StatementBasis,
    Timeframe,
    ValueStatus,
    ZKind,
)
from alphapulse.raw_store import RawStore
from alphapulse.scoring import valuation
from alphapulse.scoring.factors import BY_FACTOR, MonthlyYield, Reading, ValuationInputs
from alphapulse.scoring.runs import TakeOutcome, run_view, take_run
from alphapulse.scoring.sector_index import Moment
from alphapulse.universe.importer import NIFTY_500, import_constituents

VALUATION = Factor.VALUATION
CONSOLIDATED = StatementBasis.CONSOLIDATED
STANDALONE = StatementBasis.STANDALONE
# 10:00 IST on 20 Nov 2026, so the newest month end is 31 Oct 2026.
NOW = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)
EARLY = datetime(2026, 6, 1, tzinfo=UTC)
ENDS = valuation.month_ends(date(2026, 11, 20))

INDUSTRIES = {
    "capital_goods": "Capital Goods",
    "power": "Power",
    "autos": "Automobile and Auto Components",
    "it": "Information Technology",
}


def march(year: int) -> date:
    return date(year, 3, 1)


# Net profit for the years ending Mar 2023 to Mar 2026. Each year is known from May, so the
# yield of a company worth 100 crore steps at each May month end.
LADDER = {march(2023): "4", march(2024): "5", march(2025): "6", march(2026): "8"}


@dataclass(frozen=True)
class Stock:
    sector: str
    # Column J of the list in use, in crore. None: not on the list.
    average_crore: int | None = 100
    # Closes of 10 at the month ends from this one to the newest.
    trades_from: date = ENDS[-1]
    profits: Mapping[date, str] = field(default_factory=lambda: LADDER)
    basis: StatementBasis = CONSOLIDATED


# Capital goods: four members trade throughout and one only from Jan 2024, so 4 of 5 with
# units reach back to May 2023, when the oldest stored year became known: 42 month ends. The
# sixth is not on the AMFI list. The yield is 4% for 12 months, then 5% and 6%, and 8% for the
# last 6, so its history of 41 months has median 5 and MAD 1: (8 - 5) / 1.4826 = 2.0235.
# Power: two of five trade only from Jan 2024, so the window shrinks to 34 month ends, where
# all five count. History: 4 at 4%, 12 at 5%, 12 at 6% and 5 at 8%, median 6 and MAD 1:
# (8 - 6) / 1.4826 = 1.3490.
# Autos: both members trade only from Jan 2025, 22 month ends, so there is not enough history.
# IT: losses of 1 crore a year, then 3: the yield is -1% for 36 months, so the MAD is 0 and the
# scale 1.253314 x 10 / 41; the yield now, -3%, clips at -3.
BASE: tuple[Stock, ...] = (
    *(Stock("capital_goods") for _ in range(4)),
    Stock("capital_goods", trades_from=date(2024, 1, 31)),
    Stock("capital_goods", average_crore=None),
    *(Stock("power") for _ in range(3)),
    *(Stock("power", trades_from=date(2024, 1, 31)) for _ in range(2)),
    *(Stock("autos", trades_from=date(2025, 1, 31)) for _ in range(2)),
    Stock(
        "it",
        profits={march(2023): "-1", march(2024): "-1", march(2025): "-1", march(2026): "-3"},
    ),
)


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def seed(session: Session, store: RawStore, stocks: tuple[Stock, ...]) -> None:
    rows = "".join(
        f"Company {n},{INDUSTRIES[stock.sector]},S{n},EQ,{isin(n)}\n"
        for n, stock in enumerate(stocks, start=1)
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
        name="held",
        sha256="0" * 64,
        content_type="application/json",
        size_bytes=0,
    )
    session.add(artifact)
    session.flush()
    listed = [(n, stock) for n, stock in enumerate(stocks, start=1) if stock.average_crore]
    # Averages for 1 Jan to 30 Jun 2026, whose month ends all close at 10.
    cap_list = CapList(sha256="1" * 64, period_end=date(2026, 6, 30), entries=len(listed))
    session.add(cap_list)
    session.flush()
    session.add_all(
        CapListEntry(
            list_id=cap_list.id,
            isin=isin(n),
            rank=rank,
            company_name=f"Company {n}",
            category=CapCategory.LARGE,
            average_crore=Decimal(stock.average_crore or 0),
        )
        for rank, (n, stock) in enumerate(listed, start=1)
    )
    session.add(
        CapListCapture(
            list_id=cap_list.id,
            raw_artifact_id=artifact.id,
            captured_at=datetime(2026, 7, 15, tzinfo=UTC),
        )
    )
    ids = dict(session.execute(select(Instrument.isin, Instrument.id)).all())
    session.add_all(
        PriceBar(
            instrument_id=ids[isin(n)],
            timeframe=Timeframe.DAY,
            starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
            open=Decimal(10),
            high=Decimal(10),
            low=Decimal(10),
            close=Decimal(10),
            volume=1,
        )
        for n, stock in enumerate(stocks, start=1)
        for day in ENDS
        if day >= stock.trades_from
    )
    session.add_all(
        FundamentalSnapshot(
            statement=Statement.INCOME,
            instrument_id=ids[isin(n)],
            basis=stock.basis,
            period_kind=PeriodKind.YEARLY,
            period_month=month,
            line=FundamentalLine.NET_PROFIT,
            known_from=EARLY,
            value=Decimal(value),
            raw_artifact_id=artifact.id,
        )
        for n, stock in enumerate(stocks, start=1)
        for month, value in stock.profits.items()
    )
    session.flush()


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def read(session: Session) -> Mapping[str, Reading]:
    reader = BY_FACTOR[VALUATION].read
    assert reader is not None
    return reader(session, Moment.at(NOW))


def inputs(reading: Reading) -> ValuationInputs:
    assert isinstance(reading.inputs, ValuationInputs)
    return reading.inputs


def by_month(reading: Reading) -> dict[date, Decimal]:
    return {month.month_end: month.earnings_yield for month in inputs(reading).series}


def test_a_years_profit_counts_from_two_months_after_it_ends_until_it_is_stale() -> None:
    years = {CONSOLIDATED: {march(2026): Decimal(8), march(2025): Decimal(6)}}

    assert valuation.known_profit(years, date(2026, 4, 30)) == valuation.Profit(
        CONSOLIDATED, march(2025), Decimal(6)
    )
    assert valuation.known_profit(years, date(2026, 5, 31)) == valuation.Profit(
        CONSOLIDATED, march(2026), Decimal(8)
    )
    # Mar 2026 plus 18 months is Sep 2027; a month later it is stale.
    assert valuation.known_profit(years, date(2027, 9, 30)) is not None
    assert valuation.known_profit(years, date(2027, 10, 31)) is None
    assert valuation.known_profit(years, date(2023, 4, 30)) is None


def test_the_newer_basis_wins_and_consolidated_wins_a_tie() -> None:
    tie = {
        CONSOLIDATED: {march(2026): Decimal(8)},
        STANDALONE: {march(2026): Decimal(7)},
    }
    newer = {
        CONSOLIDATED: {date(2010, 3, 1): Decimal(1)},
        STANDALONE: {march(2026): Decimal(7)},
    }

    assert valuation.known_profit(tie, date(2026, 10, 31)) == valuation.Profit(
        CONSOLIDATED, march(2026), Decimal(8)
    )
    assert valuation.known_profit(newer, date(2026, 10, 31)) == valuation.Profit(
        STANDALONE, march(2026), Decimal(7)
    )


def test_the_yield_steps_when_a_year_becomes_known_and_scores_against_its_own_history(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)["capital_goods"]

    yields = by_month(found)
    assert (yields[date(2026, 4, 30)], yields[date(2026, 5, 31)]) == (Decimal(6), Decimal(8))
    assert (found.raw, found.scorable, found.detail) == (Decimal(8), True, None)
    assert found.inputs == ValuationInputs(
        method="ey-own-history/1",
        members=6,
        members_with_units=5,
        members_excluded=1,
        set_size=4,
        months=42,
        first_month=date(2023, 5, 31),
        last_month=date(2026, 10, 31),
        net_profit_now=Decimal(32),
        market_cap_now=Decimal(400),
        earnings_yield_now=Decimal(8),
        center=Decimal(5),
        scale=Decimal("1.4826"),
        scale_rule=ScaleRule.MAD,
        series=inputs(found).series,
    )
    assert inputs(found).series[0] == MonthlyYield(date(2026, 10, 31), Decimal(8))
    assert inputs(found).series[-1] == MonthlyYield(date(2023, 5, 31), Decimal(4))


def test_the_window_shrinks_until_80_percent_of_members_with_units_count_throughout(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = inputs(read(session)["power"])

    assert (found.set_size, found.members_excluded, found.months) == (5, 0, 34)
    assert (found.first_month, found.center, found.scale) == (
        date(2024, 1, 31),
        Decimal(6),
        Decimal("1.4826"),
    )


def test_fewer_than_25_month_ends_is_not_enough_history(session: Session, store: RawStore) -> None:
    seed(session, store, BASE)

    found = read(session)

    autos = found["autos"]
    assert (autos.raw, autos.scorable) == (None, False)
    assert autos.detail == (
        "Not enough history: 0 of the 2 members with a weight had a close and a known net "
        "profit at each of the last 25 month ends, and 80% must."
    )
    assert (inputs(autos).months, inputs(autos).set_size, inputs(autos).series) == (0, 0, ())
    assert found["banks"].detail == "No Nifty 500 member is in this sector."


def test_a_negative_profit_sum_is_kept_and_a_flat_history_scales_by_the_mean_deviation(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)["it"]

    assert found.raw == Decimal(-3)
    assert (inputs(found).net_profit_now, inputs(found).scale_rule) == (
        Decimal(-3),
        ScaleRule.MEAN_AD,
    )
    assert (inputs(found).center, inputs(found).scale) == (
        Decimal(-1),
        Decimal("0.305686341463"),
    )


def test_a_run_scores_each_sector_against_its_own_history_and_keeps_its_inputs(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)
    readings = read(session)

    taken = take_run(session, now=NOW)

    view = run_view(session, taken.run_id, against=None)
    factor = next(item for item in view.factors if item.factor == VALUATION)
    # Three sectors have a value, too few for a Z across sectors, but each has its own.
    assert (factor.status, factor.z_kind, factor.scale_rule, factor.values_count) == (
        FactorRunStatus.SCORED,
        ZKind.OWN_HISTORY,
        ScaleRule.PER_SECTOR,
        3,
    )
    by_sector = {
        item.sector_code: next(value for value in item.values if value.factor == VALUATION)
        for item in view.sectors
    }
    capital_goods = by_sector["capital_goods"]
    assert (capital_goods.status, capital_goods.center, capital_goods.scale) == (
        ValueStatus.SCORED,
        Decimal(5),
        Decimal("1.4826"),
    )
    assert (capital_goods.z, by_sector["power"].z) == (Decimal("2.0235"), Decimal("1.3490"))
    it = by_sector["it"]
    assert (it.z, it.clipped_from) == (Decimal(-3), Decimal("-6.5427"))
    assert by_sector["autos"].status == ValueStatus.MISSING
    for code, value in by_sector.items():
        assert value.inputs == readings[code].inputs


def test_a_changed_history_is_a_new_run_though_the_yield_now_is_the_same(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)
    first = take_run(session, now=NOW)
    instrument_id = session.scalars(select(Instrument.id).where(Instrument.isin == isin(1)))
    restated = NOW + timedelta(seconds=30)
    session.add(
        FundamentalSnapshot(
            statement=Statement.INCOME,
            instrument_id=instrument_id.one(),
            basis=CONSOLIDATED,
            period_kind=PeriodKind.YEARLY,
            period_month=march(2024),
            line=FundamentalLine.NET_PROFIT,
            known_from=restated,
            value=Decimal(40),
            raw_artifact_id=session.scalars(
                select(RawArtifact.id).where(RawArtifact.name == "held")
            ).one(),
        )
    )
    session.flush()

    second = take_run(session, now=NOW + timedelta(minutes=1))

    assert (first.outcome, second.outcome) == (TakeOutcome.TAKEN, TakeOutcome.TAKEN)
    view = run_view(session, second.run_id, against=first.run_id)
    capital_goods = next(item for item in view.sectors if item.sector_code == "capital_goods")
    value = next(value for value in capital_goods.values if value.factor == VALUATION)
    assert (value.raw, value.previous_raw) == (Decimal(8), Decimal(8))
    # Member 1 earned 40 in the year to Mar 2024, so May 2024 to Apr 2025 yield 13.75%.
    assert (value.center, value.scale, value.z) == (
        Decimal(6),
        Decimal("2.9652"),
        Decimal("0.6745"),
    )


def test_a_new_method_label_is_a_new_run_even_with_the_same_values(
    session: Session, store: RawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(session, store, BASE)
    first = take_run(session, now=NOW)

    monkeypatch.setattr(valuation, "METHOD", "ey-own-history/2")
    second = take_run(session, now=NOW + timedelta(minutes=1))

    assert (first.outcome, second.outcome) == (TakeOutcome.TAKEN, TakeOutcome.TAKEN)
    view = run_view(session, second.run_id, against=None)
    value = next(
        value
        for item in view.sectors
        if item.sector_code == "power"
        for value in item.values
        if value.factor == VALUATION
    )
    assert isinstance(value.inputs, ValuationInputs)
    assert value.inputs.method == "ey-own-history/2"
