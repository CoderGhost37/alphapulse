from collections.abc import Iterator, Mapping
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
from alphapulse.models import FundamentalSnapshot, Instrument
from alphapulse.models.enums import (
    Factor,
    FactorRunStatus,
    FundamentalLine,
    PeriodKind,
    Source,
    Statement,
    StatementBasis,
    ValueStatus,
)
from alphapulse.raw_store import RawStore
from alphapulse.scoring import earnings
from alphapulse.scoring.factors import BY_FACTOR, EarningsInputs, Reading, YearEnd
from alphapulse.scoring.runs import TakeOutcome, run_view, take_run
from alphapulse.scoring.sector_index import Moment
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents

EARNINGS = Factor.EARNINGS_MOMENTUM
CONSOLIDATED = StatementBasis.CONSOLIDATED
STANDALONE = StatementBasis.STANDALONE
# 10:00 IST on Friday 20 Nov 2026, so a latest year ending May 2025 is the oldest that counts.
NOW = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)
EARLY = datetime(2026, 6, 1, tzinfo=UTC)
LATER = NOW + timedelta(seconds=1)
MAR_26, MAR_25, MAR_24 = date(2026, 3, 1), date(2025, 3, 1), date(2024, 3, 1)
DEC_25, DEC_24 = date(2025, 12, 1), date(2024, 12, 1)

INDUSTRIES = {
    "capital_goods": "Capital Goods",
    "power": "Power",
    "autos": "Automobile and Auto Components",
    "fmcg": "Fast Moving Consumer Goods",
    "it": "Information Technology",
    "healthcare": "Healthcare",
}

# Basis, period month, revenue and net profit in crore (None when not sent), known from.
YearSent = tuple[StatementBasis, date, str | None, str | None, datetime]
Company = tuple[str, tuple[YearSent, ...]]


def years(basis: StatementBasis, now: date, values: tuple[str, str, str, str]) -> list[YearSent]:
    """Revenue and net profit for `now`, then for the year before, known early."""
    revenue, net_profit, prior_revenue, prior_net_profit = values
    return [
        (basis, now, revenue, net_profit, EARLY),
        (basis, earnings.year_before(now), prior_revenue, prior_net_profit, EARLY),
    ]


# Capital goods: a big company growing 10% and a small one growing 200%, which ends its year
# in December. Summed, revenue grows 1130 / 1010 - 1 = 11.881188...% and net profit
# 116 / 102 - 1 = 13.725490...%, so raw is 12.8033; a mean of company growths would be 105.
# Power: A has both bases and is read consolidated (100%); B has no consolidated year before,
# so is read standalone (0%); C has revenue for both years only consolidated and the prior net
# profit only standalone, so is not counted. Revenue (200 + 300) / (100 + 300) and net profit
# (20 + 30) / (10 + 30) both grow 25%.
# Autos: D's latest net profit was restated to 24 at the run's moment, which counts, and its
# latest revenue to 999 a second later, which does not: revenue 20%, net profit 140%, raw 80.
# E has no year exactly 12 months before its latest, so is not counted.
# FMCG: F's year ending May 2025 is 18 months old and counts (10%); G's ending Apr 2025 is stale.
# IT: net profit for the year before sums to -10, so there is no profit growth.
# Healthcare: H is stale and I sent no yearly statement, so no member counts.
BASE: tuple[Company, ...] = (
    ("capital_goods", tuple(years(CONSOLIDATED, MAR_26, ("1100", "110", "1000", "100")))),
    ("capital_goods", tuple(years(CONSOLIDATED, DEC_25, ("30", "6", "10", "2")))),
    (
        "power",
        tuple(
            years(CONSOLIDATED, MAR_26, ("200", "20", "100", "10"))
            + years(STANDALONE, MAR_26, ("150", "15", "150", "15"))
        ),
    ),
    (
        "power",
        (
            (CONSOLIDATED, MAR_26, "999", "99", EARLY),
            *years(STANDALONE, MAR_26, ("300", "30", "300", "30")),
        ),
    ),
    (
        "power",
        (
            (CONSOLIDATED, MAR_26, "400", "40", EARLY),
            (CONSOLIDATED, MAR_25, "100", None, EARLY),
            (STANDALONE, MAR_25, None, "10", EARLY),
        ),
    ),
    (
        "autos",
        (
            *years(CONSOLIDATED, MAR_26, ("120", "12", "100", "10")),
            (CONSOLIDATED, MAR_26, None, "24", NOW),
            (CONSOLIDATED, MAR_26, "999", None, LATER),
        ),
    ),
    (
        "autos",
        (
            (CONSOLIDATED, MAR_26, "500", "50", EARLY),
            (CONSOLIDATED, MAR_24, "100", "10", EARLY),
        ),
    ),
    ("fmcg", tuple(years(CONSOLIDATED, date(2025, 5, 1), ("110", "11", "100", "10")))),
    ("fmcg", tuple(years(CONSOLIDATED, date(2025, 4, 1), ("900", "90", "100", "10")))),
    ("it", tuple(years(CONSOLIDATED, MAR_26, ("100", "10", "80", "-10")))),
    ("healthcare", tuple(years(CONSOLIDATED, date(2025, 3, 1), ("110", "11", "100", "10")))),
    ("healthcare", ()),
)


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def seed(session: Session, store: RawStore, companies: tuple[Company, ...]) -> None:
    rows = "".join(
        f"Company {n},{INDUSTRIES[sector]},S{n},EQ,{isin(n)}\n"
        for n, (sector, _) in enumerate(companies, start=1)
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
    artifact = store.put(
        session,
        source=Source.UPSTOX,
        name="GET /v2/fundamentals",
        content=b"{}",
        content_type="application/json",
        fetched_at=EARLY,
    )
    ids = dict(session.execute(select(Instrument.isin, Instrument.id)).all())
    session.add_all(
        FundamentalSnapshot(
            statement=Statement.INCOME,
            instrument_id=ids[isin(n)],
            basis=basis,
            period_kind=PeriodKind.YEARLY,
            period_month=month,
            line=line,
            known_from=known_from,
            value=Decimal(value),
            raw_artifact_id=artifact.id,
        )
        for n, (_, statements) in enumerate(companies, start=1)
        for basis, month, revenue, net_profit, known_from in statements
        for line, value in (
            (FundamentalLine.REVENUE, revenue),
            (FundamentalLine.NET_PROFIT, net_profit),
        )
        if value is not None
    )
    session.flush()


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def read(session: Session) -> Mapping[str, Reading]:
    reader = BY_FACTOR[EARNINGS].read
    assert reader is not None
    return reader(session, Moment.at(NOW))


def inputs(
    members: tuple[int, int, int, int],
    standalone: int,
    latest_years: tuple[tuple[date, int], ...],
    sums: tuple[str, str, str, str],
    growths: tuple[str | None, str | None],
) -> EarningsInputs:
    """Members, counted, stale and without statements; sums now and prior of revenue, then of
    net profit; revenue and profit growth.
    """
    revenue_growth, profit_growth = growths
    return EarningsInputs(
        method="annual/1",
        members=members[0],
        members_counted=members[1],
        members_stale=members[2],
        members_without_statements=members[3],
        standalone_used=standalone,
        latest_years=tuple(YearEnd(month, count) for month, count in latest_years),
        revenue_now=Decimal(sums[0]),
        revenue_prior=Decimal(sums[1]),
        net_profit_now=Decimal(sums[2]),
        net_profit_prior=Decimal(sums[3]),
        revenue_growth=None if revenue_growth is None else Decimal(revenue_growth),
        profit_growth=None if profit_growth is None else Decimal(profit_growth),
    )


def test_growth_is_of_summed_revenue_and_net_profit_so_a_big_company_weighs_more(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)["capital_goods"]

    assert (found.raw, found.scorable, found.detail) == (Decimal("12.8033"), True, None)
    assert found.inputs == inputs(
        (2, 2, 0, 0),
        0,
        ((MAR_26, 1), (DEC_25, 1)),
        ("1130", "1010", "116", "102"),
        ("11.8812", "13.7255"),
    )


def test_consolidated_comes_first_standalone_stands_in_and_bases_are_never_mixed(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)["power"]

    assert found.raw == Decimal("25.0000")
    assert found.inputs == inputs(
        (3, 2, 0, 1), 1, ((MAR_26, 2),), ("500", "400", "50", "40"), ("25.0000", "25.0000")
    )


def test_values_are_as_known_at_the_moment_and_a_year_needs_the_one_before(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)["autos"]

    assert found.raw == Decimal("80.0000")
    assert found.inputs == inputs(
        (2, 1, 0, 1), 0, ((MAR_26, 1),), ("120", "100", "24", "10"), ("20.0000", "140.0000")
    )


def test_a_latest_year_counts_until_it_ended_18_months_before_the_month_asked(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)["fmcg"]

    assert found.raw == Decimal("10.0000")
    assert found.inputs == inputs(
        (2, 1, 1, 0),
        0,
        ((date(2025, 5, 1), 1),),
        ("110", "100", "11", "10"),
        ("10.0000", "10.0000"),
    )


def test_a_sector_is_missing_without_a_counted_member_or_a_positive_prior_profit(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASE)

    found = read(session)

    it = found["it"]
    assert (it.raw, it.scorable) == (None, False)
    assert it.detail == (
        "The counted members' net profit for the year before sums to -10 crore, so it has no "
        "growth."
    )
    assert it.inputs == inputs(
        (1, 1, 0, 0), 0, ((MAR_26, 1),), ("100", "80", "10", "-10"), ("25.0000", None)
    )
    healthcare = found["healthcare"]
    assert (healthcare.raw, healthcare.scorable) == (None, False)
    assert healthcare.detail == (
        "No member had revenue and net profit on one basis for a year ending within 18 months "
        "and the year before it."
    )
    assert healthcare.inputs == inputs((2, 0, 1, 1), 0, (), ("0", "0", "0", "0"), (None, None))
    assert found["banks"].detail == "No Nifty 500 member is in this sector."


# Power: consolidated years stop in 2010 and standalone ones are current, so standalone counts.
# Autos: both bases end Mar 2026, so consolidated counts. FMCG: consolidated's newest pair ends
# Dec 2025 and standalone sent Mar 2026 alone, so consolidated's Dec 2025 counts, unmixed.
BASES: tuple[Company, ...] = (
    (
        "power",
        tuple(
            years(CONSOLIDATED, date(2010, 3, 1), ("40", "4", "20", "2"))
            + years(STANDALONE, MAR_26, ("300", "30", "200", "20"))
        ),
    ),
    (
        "autos",
        tuple(
            years(CONSOLIDATED, MAR_26, ("110", "11", "100", "10"))
            + years(STANDALONE, MAR_26, ("999", "99", "1", "1"))
        ),
    ),
    (
        "fmcg",
        (
            *years(CONSOLIDATED, DEC_25, ("120", "12", "100", "10")),
            (STANDALONE, MAR_26, "5000", "500", EARLY),
        ),
    ),
)


def test_a_company_whose_consolidated_years_stopped_is_read_standalone(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASES)

    found = read(session)["power"]

    assert found.inputs == inputs(
        (1, 1, 0, 0), 1, ((MAR_26, 1),), ("300", "200", "30", "20"), ("50.0000", "50.0000")
    )


def test_consolidated_wins_when_both_bases_end_in_the_same_year(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASES)

    found = read(session)["autos"]

    assert found.inputs == inputs(
        (1, 1, 0, 0), 0, ((MAR_26, 1),), ("110", "100", "11", "10"), ("10.0000", "10.0000")
    )


def test_a_newer_year_on_another_basis_without_its_year_before_is_not_mixed_in(
    session: Session, store: RawStore
) -> None:
    seed(session, store, BASES)

    found = read(session)["fmcg"]

    assert found.inputs == inputs(
        (1, 1, 0, 0), 0, ((DEC_25, 1),), ("120", "100", "12", "10"), ("20.0000", "20.0000")
    )


def five_sectors() -> tuple[Company, ...]:
    """Revenue and net profit both grow 40, 20, 10, 0 and -20%."""
    return tuple(
        (sector, tuple(years(CONSOLIDATED, MAR_26, (now, now, "100", "100"))))
        for sector, now in (
            ("capital_goods", "140"),
            ("power", "120"),
            ("autos", "110"),
            ("fmcg", "100"),
            ("it", "80"),
        )
    )


def test_a_run_scores_earnings_across_five_sectors_and_keeps_its_inputs(
    session: Session, store: RawStore
) -> None:
    seed(session, store, five_sectors())
    readings = read(session)

    taken = take_run(session, now=NOW)

    assert taken.outcome == TakeOutcome.TAKEN
    view = run_view(session, taken.run_id, against=None)
    factor = next(item for item in view.factors if item.factor == EARNINGS)
    assert (factor.status, factor.values_count) == (FactorRunStatus.SCORED, 5)
    by_sector = {
        item.sector_code: next(value for value in item.values if value.factor == EARNINGS)
        for item in view.sectors
    }
    # Median 10, MAD 10, scale 14.826: (40 - 10) / 14.826 = 2.0235.
    capital_goods = by_sector["capital_goods"]
    assert (capital_goods.status, capital_goods.raw, capital_goods.scale, capital_goods.z) == (
        ValueStatus.SCORED,
        Decimal(40),
        Decimal("14.826"),
        Decimal("2.0235"),
    )
    assert by_sector["it"].z == Decimal("-2.0235")
    assert by_sector["banks"].status == ValueStatus.MISSING
    for code, value in by_sector.items():
        assert value.inputs == readings[code].inputs


def test_a_new_method_label_is_a_new_run_even_with_the_same_values(
    session: Session, store: RawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(session, store, five_sectors())
    first = take_run(session, now=NOW)

    monkeypatch.setattr(earnings, "METHOD", "ttm/1")
    second = take_run(session, now=NOW + timedelta(minutes=1))

    assert (first.outcome, second.outcome) == (TakeOutcome.TAKEN, TakeOutcome.TAKEN)
    view = run_view(session, second.run_id, against=None)
    value = next(
        value
        for item in view.sectors
        if item.sector_code == "power"
        for value in item.values
        if value.factor == EARNINGS
    )
    assert isinstance(value.inputs, EarningsInputs)
    assert value.inputs.method == "ttm/1"


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"), BASE)
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def test_a_run_sends_the_statements_behind_each_value(client: TestClient) -> None:
    taken = client.post("/api/sectors/runs")

    assert taken.status_code == 201
    stored = client.get(f"/api/sectors/runs/{taken.json()['result']['run']['id']}").json()
    factor = next(f for f in stored["factors"] if f["factor"] == "earnings_momentum")
    assert (factor["built"], factor["raw_unit"]) == (True, "percent")
    (capital_goods,) = [s for s in stored["sectors"] if s["sector_code"] == "capital_goods"]
    (value,) = [v for v in capital_goods["values"] if v["factor"] == "earnings_momentum"]
    # Four sectors have a value, too few for a Z.
    assert (value["status"], Decimal(value["raw"])) == ("unscored", Decimal("12.8033"))
    sent = value["inputs"]
    sums = ("revenue_now", "revenue_prior", "net_profit_now", "net_profit_prior")
    assert [Decimal(sent[key]) for key in sums] == [Decimal(n) for n in (1130, 1010, 116, 102)]
    assert {key: sent[key] for key in sent if key not in sums} == {
        "kind": "earnings_momentum",
        "method": "annual/1",
        "members": 2,
        "members_counted": 2,
        "members_stale": 0,
        "members_without_statements": 0,
        "standalone_used": 0,
        "latest_years": [
            {"month": "2026-03-01", "companies": 1},
            {"month": "2025-12-01", "companies": 1},
        ],
        "revenue_growth": "11.8812",
        "profit_growth": "13.7255",
    }
