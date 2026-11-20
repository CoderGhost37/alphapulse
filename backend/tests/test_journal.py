from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.candidates import decisions, journal
from alphapulse.candidates.decisions import ThesisText
from alphapulse.candidates.journal import Decision, Entry, Horizon, JournalBucket, ThesisSource
from alphapulse.clock import IST
from alphapulse.models import (
    AuditLog,
    CapList,
    CapListCapture,
    CapListEntry,
    IndexBar,
    Instrument,
    PriceBar,
    RawArtifact,
    ResearchRun,
    ResearchRunFactor,
    SectorScore,
)
from alphapulse.models.enums import (
    CandidateState,
    CapCategory,
    Factor,
    FactorRunStatus,
    ScaleRule,
    Source,
    Timeframe,
    ZKind,
)
from alphapulse.raw_store import RawStore
from alphapulse.scoring import forward
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents

State = CandidateState
# Read on a Friday morning, IST.
NOW = datetime(2026, 11, 20, 10, 0, tzinfo=IST)
TODAY = NOW.date()
FIRST_BAR = date(2024, 7, 1)
LAST_BAR = date(2026, 11, 19)
# Every close is 100 (the index 1000) until this day, then moves by a fixed step a day, so the
# AMFI list's six months give every member the same units.
PIVOT = date(2025, 1, 1)
# Nifty 500 membership starts here, so an entry before it has no members of its own day.
LISTED = date(2025, 3, 31)
# S3 stops trading after this day.
S3_LAST = date(2025, 12, 26)

MEMBERS = {
    1: ("Capital Goods", Decimal("1")),
    2: ("Capital Goods", Decimal("-0.5")),
    3: ("Capital Goods", Decimal("0.2")),
    4: ("Power", Decimal("0.3")),
    5: ("Information Technology", Decimal("0.1")),
    6: ("Healthcare", Decimal("-0.2")),
    7: ("Automobile and Auto Components", Decimal("-0.3")),
    8: ("Fast Moving Consumer Goods", Decimal("-0.4")),
}
NIFTY_STEP = Decimal("0.5")
THESIS_A = ThesisText(
    why_company="Order book covers three years of revenue.",
    why_now="Capital goods is starting and flagged early.",
    proves_wrong="Two quarters of order inflow below revenue.",
)
THESIS_B = ThesisText(
    why_company="Order book covers four years of revenue.",
    why_now="Capital goods is underway.",
    proves_wrong="Order inflow below revenue.",
)


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def close(n: int, day: date) -> Decimal:
    if day < PIVOT:
        return Decimal(100)
    return Decimal(100) + MEMBERS[n][1] * (day - PIVOT).days / 10


def nifty(day: date) -> Decimal:
    return Decimal(1000) + NIFTY_STEP * max((day - PIVOT).days, 0)


def sessions(last: date = LAST_BAR) -> list[date]:
    days, day = [], FIRST_BAR
    while day <= last:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def pct(end: Decimal, start: Decimal) -> Decimal:
    return ((end / start - 1) * 100).quantize(Decimal("0.0001"))


def sector_pct(members: tuple[int, ...], start: date, end: date) -> Decimal:
    return pct(
        sum((close(n, end) for n in members), Decimal(0)),
        sum((close(n, start) for n in members), Decimal(0)),
    )


def at(day: date, hour: int = 11) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=IST)


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def seed(session: Session, store: RawStore) -> None:
    rows = "".join(
        f"Company {n},{industry},S{n},EQ,{isin(n)}\n" for n, (industry, _) in MEMBERS.items()
    )
    import_constituents(
        session,
        store,
        index_code=NIFTY_500,
        as_of=LISTED,
        file_name="ind_nifty500list.csv",
        content=f"Company Name,Industry,Symbol,Series,ISIN Code\n{rows}".encode(),
        now=at(LISTED, 9),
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
    cap_list = CapList(sha256="1" * 64, period_end=date(2024, 12, 31), entries=len(MEMBERS))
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
        for n in MEMBERS
    )
    session.add(
        CapListCapture(list_id=cap_list.id, raw_artifact_id=artifact.id, captured_at=at(LISTED, 9))
    )
    ids = dict(session.execute(select(Instrument.isin, Instrument.id)).all())
    session.add_all(
        PriceBar(
            instrument_id=ids[isin(n)],
            timeframe=Timeframe.DAY,
            starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
            open=price,
            high=price,
            low=price,
            close=price,
            volume=1,
        )
        for n in MEMBERS
        for day in sessions(S3_LAST if n == 3 else LAST_BAR)
        for price in [close(n, day)]
    )
    session.add_all(
        IndexBar(
            index_code=NIFTY_500,
            day=day,
            open=nifty(day),
            high=nifty(day),
            low=nifty(day),
            close=nifty(day),
            volume=0,
            raw_artifact_id=artifact.id,
        )
        for day in sessions()
    )
    session.flush()


def company(session: Session, n: int) -> Instrument:
    return session.scalars(select(Instrument).where(Instrument.isin == isin(n))).one()


def decide(session: Session) -> None:
    """S1 picked, S2 rejected twice, S3 and S4 started and never decided."""
    s1, s2, s3, s4 = (company(session, n) for n in (1, 2, 3, 4))
    decisions.start_research(session, s1, None, now=at(date(2025, 5, 12)))
    decisions.write_thesis(session, s1, THESIS_A, now=at(date(2025, 5, 12), 12))
    # A Saturday, so the entry's close is Friday's.
    decisions.move(session, s1, State.CANDIDATE, None, now=at(date(2025, 5, 17)))
    decisions.write_thesis(session, s1, THESIS_B, now=at(date(2025, 8, 1)))
    decisions.move(session, s1, State.WATCHLIST, None, now=at(date(2026, 10, 1)))

    decisions.start_research(session, s2, None, now=at(date(2025, 6, 2)))
    decisions.move(session, s2, State.REJECTED, "Too expensive.", now=at(date(2025, 6, 3)))
    decisions.move(session, s2, State.RESEARCHING, None, now=at(date(2025, 6, 10)))
    decisions.move(session, s2, State.REJECTED, "Debt rising.", now=at(date(2025, 6, 11)))
    # Rejecting again with a new reason enters nothing.
    decisions.move(session, s2, State.REJECTED, "Debt still rising.", now=at(date(2025, 6, 12)))

    decisions.start_research(session, s3, None, now=at(date(2025, 7, 1)))
    # Before any Nifty 500 list was in use.
    decisions.start_research(session, s4, None, now=at(date(2025, 2, 3)))
    decisions.write_thesis(session, s4, THESIS_A, now=at(date(2025, 2, 3), 12))
    # The audit log no longer holds S4's thesis writes.
    session.execute(
        delete(AuditLog).where(AuditLog.action == "set_thesis", AuditLog.entity_id == isin(4))
    )
    session.flush()


@pytest.fixture
def decided(session: Session, store: RawStore) -> journal.Journal:
    seed(session, store)
    decide(session)
    return journal.journal(session, now=NOW)


def entries(found: journal.Journal, symbol: str) -> list[Entry]:
    return [entry for entry in found.entries if entry.company.symbol == symbol]


def by_months(entry: Entry) -> dict[int, Horizon]:
    return {horizon.months: horizon for horizon in entry.horizons}


def test_entries_come_from_each_start_and_each_move_into_a_decided_state(
    decided: journal.Journal,
) -> None:
    found = [(entry.company.symbol, entry.decision, entry.day) for entry in decided.entries]

    assert found == [
        ("S1", Decision.WATCHLIST, date(2026, 10, 1)),
        ("S3", Decision.STARTED, date(2025, 7, 1)),
        ("S2", Decision.REJECTED, date(2025, 6, 11)),
        ("S2", Decision.REJECTED, date(2025, 6, 3)),
        ("S2", Decision.STARTED, date(2025, 6, 2)),
        ("S1", Decision.CANDIDATE, date(2025, 5, 17)),
        ("S1", Decision.STARTED, date(2025, 5, 12)),
        ("S4", Decision.STARTED, date(2025, 2, 3)),
    ]
    assert [entry.reject_reason for entry in entries(decided, "S2")] == [
        "Debt rising.",
        "Too expensive.",
        None,
    ]
    assert [entry.bucket for entry in decided.entries] == [
        JournalBucket.PICKED,
        JournalBucket.UNDECIDED,
        JournalBucket.REJECTED,
        JournalBucket.REJECTED,
        None,
        JournalBucket.PICKED,
        None,
        JournalBucket.UNDECIDED,
    ]


def test_each_entry_carries_the_thesis_as_it_stood_then(decided: journal.Journal) -> None:
    watchlist, candidate, started = entries(decided, "S1")
    (s4,) = entries(decided, "S4")
    (s2_started,) = [e for e in entries(decided, "S2") if e.decision == Decision.STARTED]

    assert (candidate.thesis, candidate.thesis_source) == (THESIS_A, ThesisSource.HISTORY)
    assert (watchlist.thesis, watchlist.thesis_source) == (THESIS_B, ThesisSource.HISTORY)
    # Started before the first thesis was written.
    assert (started.thesis, started.thesis_source) == (None, ThesisSource.HISTORY)
    # The history holds none of S4's writes, so its thesis is the one stored now.
    assert (s4.thesis, s4.thesis_source) == (THESIS_A, ThesisSource.CURRENT)
    # S2 never had a thesis, which the history says as it is.
    assert (s2_started.thesis, s2_started.thesis_source) == (None, ThesisSource.HISTORY)


def test_returns_and_excess_run_from_the_entry_close_to_each_horizon(
    decided: journal.Journal,
) -> None:
    (candidate,) = [e for e in entries(decided, "S1") if e.decision == Decision.CANDIDATE]
    horizons = by_months(candidate)
    # The entry was on Saturday 17 May, so it starts at Friday's close.
    start = date(2025, 5, 16)
    ends = {3: date(2025, 8, 15), 6: date(2025, 11, 17), 12: date(2026, 5, 15)}

    assert candidate.start is not None
    assert (candidate.start.day, candidate.start.close) == (start, close(1, start))
    assert candidate.sector_basis is None
    for months, end in ends.items():
        found = horizons[months]
        name = pct(close(1, end), close(1, start))
        index = pct(nifty(end), nifty(start))
        # Capital goods at equal units: S1, S2 and S3 while S3 still has a close.
        members = (1, 2, 3) if end <= S3_LAST else (1, 2)
        sector = sector_pct(members, start, end)
        assert found.matured
        assert found.end is not None and found.end.day == end
        assert (found.name_return, found.nifty_return, found.sector_return) == (
            name,
            index,
            sector,
        )
        assert (found.over_nifty, found.over_sector) == (name - index, name - sector)
        assert found.notes == ()


def test_a_missing_close_says_why_and_the_seven_day_rule_finds_an_older_one(
    decided: journal.Journal,
) -> None:
    (s3,) = entries(decided, "S3")
    horizons = by_months(s3)

    # 1 Jan 2026 reads the close of 26 Dec 2025, six days before.
    assert horizons[6].end is not None and horizons[6].end.day == S3_LAST
    assert horizons[6].name_return == pct(close(3, S3_LAST), close(3, date(2025, 7, 1)))
    assert horizons[12].matured
    assert horizons[12].name_return is None
    assert horizons[12].over_nifty is None
    assert horizons[12].nifty_return is not None
    assert horizons[12].notes == ("No close for S3 on 1 Jul 2026 or the 7 days before.",)


def test_a_horizon_not_reached_is_due_on_its_day(decided: journal.Journal) -> None:
    (watchlist, *_) = entries(decided, "S1")

    assert [(h.months, h.day, h.matured) for h in watchlist.horizons] == [
        (3, date(2027, 1, 1), False),
        (6, date(2027, 4, 1), False),
        (12, date(2027, 10, 1), False),
    ]
    assert all(h.name_return is None and h.end is None for h in watchlist.horizons)


def test_an_entry_before_any_list_uses_todays_members_and_says_so(
    decided: journal.Journal,
) -> None:
    (s4,) = entries(decided, "S4")
    three = by_months(s4)[3]

    assert s4.sector_basis is not None and "today's members" in s4.sector_basis
    # Power has one member, so its index is S4.
    assert three.sector_return == three.name_return
    assert three.over_sector == 0


def test_the_summary_groups_matured_entries_and_warns_on_a_small_sample(
    decided: journal.Journal,
) -> None:
    rows = {(row.bucket, row.months): row for row in decided.summary}

    picked = rows[(JournalBucket.PICKED, 3)]
    (candidate,) = [e for e in entries(decided, "S1") if e.decision == Decision.CANDIDATE]
    excess = by_months(candidate)[3].over_nifty
    assert (picked.matured, picked.measured, picked.mean_over_nifty) == (1, 1, excess)
    assert picked.warning
    assert (
        rows[(JournalBucket.REJECTED, 6)].matured,
        rows[(JournalBucket.REJECTED, 6)].measured,
    ) == (2, 2)
    undecided = rows[(JournalBucket.UNDECIDED, 12)]
    # S3 has no close at 12 months, so it is matured but not measured.
    assert (undecided.matured, undecided.measured) == (2, 1)
    assert len(decided.summary) == 9


def _entry(over_nifty: Decimal | None, bucket: JournalBucket = JournalBucket.REJECTED) -> Entry:
    horizon = Horizon(3, date(2026, 1, 1), True, None, None, None, None, over_nifty, None, ())
    due = Horizon(6, date(2026, 4, 1), False, None, None, None, None, None, None, ())
    return Entry(
        0,
        journal.Company(1, isin(1), "S1", "Company 1", None, None),
        NOW,
        TODAY,
        Decision.REJECTED,
        bucket,
        None,
        ThesisSource.HISTORY,
        None,
        None,
        None,
        None,
        None,
        (horizon, due, due),
    )


def test_the_summary_gives_mean_median_and_share_beaten_and_drops_the_warning_at_20() -> None:
    values = [Decimal(n) for n in range(-5, 14)] + [None]
    rows = {(row.bucket, row.months): row for row in journal.summarise([_entry(v) for v in values])}
    twenty = journal.summarise(
        [_entry(v) for v in values] + [_entry(Decimal(1), JournalBucket.PICKED)] * 20
    )

    three = rows[(JournalBucket.REJECTED, 3)]
    assert (three.matured, three.measured, three.beat) == (20, 19, 13)
    assert three.beat_share == Decimal("68.42")
    assert (three.mean_over_nifty, three.median_over_nifty) == (Decimal(4), Decimal(4))
    assert not three.warning
    assert (
        rows[(JournalBucket.REJECTED, 6)].matured == 0 and rows[(JournalBucket.REJECTED, 6)].warning
    )
    assert rows[(JournalBucket.PICKED, 3)].warning
    assert not {(row.bucket, row.months): row for row in twenty}[(JournalBucket.PICKED, 3)].warning


def test_a_name_still_being_researched_after_a_reopen_stays_out_of_undecided(
    session: Session, store: RawStore
) -> None:
    seed(session, store)
    s5 = company(session, 5)
    decisions.start_research(session, s5, None, now=at(date(2025, 6, 2)))
    decisions.move(session, s5, State.REJECTED, "No moat.", now=at(date(2025, 6, 3)))
    decisions.move(session, s5, State.RESEARCHING, None, now=at(date(2025, 6, 4)))

    found = journal.journal(session, now=NOW)

    assert [(e.decision, e.bucket) for e in found.entries] == [
        (Decision.REJECTED, JournalBucket.REJECTED),
        (Decision.STARTED, None),
    ]


# Runs going forward.

COMPOSITES = {
    "capital_goods": Decimal(2),
    "power": Decimal("1.5"),
    "it": Decimal(1),
    "healthcare": Decimal(0),
    "autos": Decimal(-1),
    "fmcg": Decimal(-2),
}


def add_run(session: Session, taken_at: datetime, composites: Mapping[str, Decimal]) -> int:
    run = ResearchRun(taken_at=taken_at, method="sector-z/1", fingerprint="a" * 64)
    session.add(run)
    session.flush()
    rows = {
        Factor.MACRO_TAILWIND: (Decimal(1), FactorRunStatus.TOO_FEW),
        Factor.RELATIVE_STRENGTH: (Decimal(2), FactorRunStatus.SCORED),
        Factor.VALUATION: (Decimal(0), FactorRunStatus.SCORED),
    }
    for factor in Factor:
        weight, status = rows.get(factor, (Decimal(1), FactorRunStatus.NOT_BUILT))
        session.add(
            ResearchRunFactor(
                run_id=run.id,
                factor=factor,
                weight=weight,
                status=status,
                z_kind=ZKind.ACROSS_SECTORS,
                scale_rule=ScaleRule.MAD if status == FactorRunStatus.SCORED else None,
                values_count=6 if status == FactorRunStatus.SCORED else 0,
            )
        )
    session.flush()
    session.add_all(
        SectorScore(
            run_id=run.id,
            sector_code=code,
            composite=composite,
            weight_used=Decimal(2),
            factors_used=1,
            stage=None,
            stage_detail="Taken before the stage was built.",
        )
        for code, composite in composites.items()
    )
    session.flush()
    return run.id


def test_a_run_three_months_old_ranks_its_thirds_and_takes_the_spread(
    session: Session, store: RawStore
) -> None:
    seed(session, store)
    run_id = add_run(session, at(date(2026, 6, 15), 10), COMPOSITES)

    found = forward.runs_forward(session, now=NOW)

    (run,) = found.runs
    three, six = run.horizons
    start, end = date(2026, 6, 15), date(2026, 9, 15)
    # S3 stopped trading, so capital goods is S1 and S2.
    top = [sector_pct((1, 2), start, end), sector_pct((4,), start, end)]
    bottom = [sector_pct((7,), start, end), sector_pct((8,), start, end)]
    top_mean = (sum(top, Decimal(0)) / 2).quantize(Decimal("0.0001"))
    bottom_mean = (sum(bottom, Decimal(0)) / 2).quantize(Decimal("0.0001"))
    assert run.run_id == run_id
    assert [(f.factor, f.weight, f.scored) for f in run.factors] == [
        (Factor.MACRO_TAILWIND, Decimal(1), False),
        (Factor.RELATIVE_STRENGTH, Decimal(2), True),
    ]
    assert three.window is not None
    assert (three.window.top, three.window.bottom) == (
        ("capital_goods", "power"),
        ("autos", "fmcg"),
    )
    assert (three.window.top_return, three.window.bottom_return) == (top_mean, bottom_mean)
    assert three.window.spread == top_mean - bottom_mean > 0
    assert three.window.nifty_return == pct(nifty(end), nifty(start))
    assert three.returns["capital_goods"] == top[0]
    assert (six.day, six.window) == (date(2026, 12, 15), None)
    assert [(s.months, s.matured, s.stats) for s in found.summary] == [(3, 1, None), (6, 0, None)]
    assert found.first_due is None


def test_no_run_matured_names_the_first_due_day(session: Session, store: RawStore) -> None:
    seed(session, store)
    assert forward.runs_forward(session, now=NOW).first_due is None
    add_run(session, at(date(2026, 10, 1), 10), COMPOSITES)
    add_run(session, at(date(2026, 11, 2), 10), COMPOSITES)

    found = forward.runs_forward(session, now=NOW)

    assert found.first_due == date(2027, 1, 1)
    assert all(h.window is None for run in found.runs for h in run.horizons)
    assert [s.matured for s in found.summary] == [0, 0]


def test_twelve_matured_runs_are_summarised_like_the_backtest(
    session: Session, store: RawStore
) -> None:
    seed(session, store)
    for month in range(12):
        day = date(2025 + (7 + month) // 12, (7 + month) % 12 + 1, 10)
        add_run(session, at(day, 10), COMPOSITES)

    found = forward.runs_forward(session, now=NOW)

    three, six = found.summary
    assert three.matured == 12 and three.stats is not None
    assert (three.stats.months, three.stats.hits, three.stats.hit_rate) == (
        12,
        12,
        Decimal("100.00"),
    )
    # The runs of Jun and Jul 2026 have not had 6 months.
    assert (six.matured, six.stats) == (10, None)


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    clock = FakeClock(NOW.astimezone(UTC), step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def test_the_api_sends_decisions_made_today_as_due(
    client: TestClient, clean_ops: Engine, tmp_path: Path
) -> None:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"))
        session.commit()
    thesis = {
        "why_company": "Order book.",
        "why_now": "Capital goods is starting.",
        "proves_wrong": "Order inflow below revenue.",
    }
    assert client.post("/api/candidates", json={"isin": isin(1)}).status_code == 200
    assert client.put(f"/api/candidates/{isin(1)}/thesis", json=thesis).status_code == 200
    assert (
        client.put(f"/api/candidates/{isin(1)}/state", json={"state": "candidate"}).status_code
        == 200
    )

    found = client.get("/api/journal").json()
    runs = client.get("/api/journal/runs").json()

    assert (found["horizons"], found["min_matured"]) == ([3, 6, 12], 20)
    candidate, started = found["entries"]
    assert (candidate["decision"], candidate["bucket"], candidate["day"]) == (
        "candidate",
        "picked",
        "2026-11-20",
    )
    assert started["decision"] == "started" and started["bucket"] is None
    assert candidate["thesis"] == thesis | {"must_go_right": None, "exit_triggers": None}
    assert candidate["thesis_source"] == "history"
    assert candidate["start"] == {"day": "2026-11-19", "close": f"{close(1, LAST_BAR):.8f}"}
    assert [(h["months"], h["day"], h["matured"]) for h in candidate["horizons"]] == [
        (3, "2027-02-20", False),
        (6, "2027-05-20", False),
        (12, "2027-11-20", False),
    ]
    assert all(row["warning"] and row["matured"] == 0 for row in found["summary"])
    assert runs == {
        "min_runs": 12,
        "thirds": forward.THIRDS,
        "first_due": None,
        "summary": [
            {"months": 3, "matured": 0, "stats": None},
            {"months": 6, "matured": 0, "stats": None},
        ],
        "runs": [],
    }
