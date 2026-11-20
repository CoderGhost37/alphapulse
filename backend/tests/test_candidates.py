from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from company_seed import NOW, add_members
from conftest import FakeClock
from fastapi.testclient import TestClient
from screen_seed import add_run
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

# The universe screen's seed: capital goods S1 to S8 and S10, bank S9, one run whose
# shortlist under the default settings is S2, S3, S5, S6 and S7.
from test_screen_gates import instrument, metric_sets, seed  # noqa: F401

from alphapulse.api import create_app
from alphapulse.candidates import board, decisions
from alphapulse.candidates.board import BoardState
from alphapulse.candidates.decisions import (
    DecisionRefusedError,
    InvalidDecisionError,
    ThesisText,
)
from alphapulse.models import AuditLog, Candidate, Instrument
from alphapulse.models.enums import AssetClass, CandidateState
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

State = CandidateState
FULL = ThesisText(
    why_company="Order book covers three years of revenue.",
    why_now="Capital goods is starting and flagged early.",
    must_go_right="Margins hold as copper prices rise.",
    proves_wrong="Two quarters of order inflow below revenue.",
    exit_triggers="Operating margin under 10%.",
)


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


@pytest.fixture
def seeded(session: Session, store: RawStore) -> int:
    return seed(session, store)


def at(session: Session, symbol: str, state: State, *, thesis: ThesisText = FULL) -> Instrument:
    """A company being researched, moved to `state` through allowed moves."""
    company = instrument(session, symbol)
    decisions.start_research(session, company, None, now=NOW)
    decisions.write_thesis(session, company, thesis, now=NOW)
    path = {
        State.RESEARCHING: [],
        State.CANDIDATE: [State.CANDIDATE],
        State.WATCHLIST: [State.CANDIDATE, State.WATCHLIST],
        State.REJECTED: [State.REJECTED],
    }[state]
    for step in path:
        decisions.move(session, company, step, "Too expensive.", now=NOW)
    return company


def stored(session: Session, company: Instrument) -> Candidate:
    return session.scalars(select(Candidate).where(Candidate.instrument_id == company.id)).one()


ALLOWED = {
    (State.RESEARCHING, State.CANDIDATE),
    (State.RESEARCHING, State.REJECTED),
    (State.CANDIDATE, State.WATCHLIST),
    (State.CANDIDATE, State.RESEARCHING),
    (State.CANDIDATE, State.REJECTED),
    (State.WATCHLIST, State.CANDIDATE),
    (State.WATCHLIST, State.REJECTED),
    (State.REJECTED, State.RESEARCHING),
}
PAIRS = [(start, end) for start in State for end in State if start != end]


@pytest.mark.parametrize(("start", "end"), PAIRS)
def test_each_move_is_allowed_or_refused(
    session: Session, seeded: int, start: State, end: State
) -> None:
    company = at(session, "S2", start)

    if (start, end) in ALLOWED:
        assert decisions.move(session, company, end, "Too expensive.", now=NOW)
        assert stored(session, company).state == end
    else:
        with pytest.raises(DecisionRefusedError, match=f"cannot move from {start} to {end}"):
            decisions.move(session, company, end, "Too expensive.", now=NOW)
        assert stored(session, company).state == start


def test_a_refused_move_names_the_moves_allowed(session: Session, seeded: int) -> None:
    company = at(session, "S2", State.RESEARCHING)

    with pytest.raises(DecisionRefusedError) as refused:
        decisions.move(session, company, State.WATCHLIST, None, now=NOW)

    assert str(refused.value) == (
        "S2 cannot move from researching to watchlist. From researching it can move to "
        "candidate and rejected."
    )


def test_a_name_not_started_cannot_move_or_take_a_thesis(session: Session, seeded: int) -> None:
    company = instrument(session, "S3")

    with pytest.raises(DecisionRefusedError, match="S3 is not being researched"):
        decisions.move(session, company, State.REJECTED, "No.", now=NOW)
    with pytest.raises(DecisionRefusedError, match="Start research on it first"):
        decisions.write_thesis(session, company, FULL, now=NOW)


def test_a_candidate_needs_why_this_company_why_now_and_what_proves_it_wrong(
    session: Session, seeded: int
) -> None:
    partial = ThesisText(why_company="Order book.", must_go_right="Margins hold.")
    company = at(session, "S2", State.RESEARCHING, thesis=partial)

    with pytest.raises(DecisionRefusedError) as refused:
        decisions.move(session, company, State.CANDIDATE, None, now=NOW)
    decisions.write_thesis(session, company, FULL, now=NOW)
    moved = decisions.move(session, company, State.CANDIDATE, None, now=NOW)

    assert str(refused.value) == (
        "Write why now and what would prove the thesis wrong in the thesis before making S2 a "
        "candidate."
    )
    assert moved
    assert stored(session, company).state == State.CANDIDATE


def test_a_candidate_keeps_its_needed_thesis_fields(session: Session, seeded: int) -> None:
    company = at(session, "S2", State.WATCHLIST)

    with pytest.raises(DecisionRefusedError) as refused:
        decisions.write_thesis(session, company, ThesisText(why_company="Order book."), now=NOW)

    assert str(refused.value) == (
        "S2 is watchlist, so its thesis keeps why this company, why now and what would prove "
        "the thesis wrong. Missing: why now and what would prove the thesis wrong."
    )


@pytest.mark.parametrize("reason", [None, "", "   ", "x" * 501])
def test_rejecting_needs_a_reason(session: Session, seeded: int, reason: str | None) -> None:
    company = at(session, "S2", State.RESEARCHING)

    with pytest.raises(InvalidDecisionError, match="Give a reason of 1 to 500 characters"):
        decisions.move(session, company, State.REJECTED, reason, now=NOW)
    assert stored(session, company).state == State.RESEARCHING


def test_a_reject_reason_is_trimmed_and_reopening_clears_it(session: Session, seeded: int) -> None:
    company = at(session, "S2", State.RESEARCHING)

    decisions.move(session, company, State.REJECTED, "  Promoter sold 5%.  ", now=NOW)
    rejected = (stored(session, company).state, stored(session, company).reject_reason)
    decisions.move(session, company, State.RESEARCHING, None, now=NOW + timedelta(days=1))
    reopened = stored(session, company)

    assert rejected == (State.REJECTED, "Promoter sold 5%.")
    assert (reopened.state, reopened.reject_reason) == (State.RESEARCHING, None)
    assert reopened.changed_at == NOW + timedelta(days=1)


def test_a_thesis_field_is_trimmed_empty_when_blank_and_at_most_2000_characters() -> None:
    parsed = ThesisText.parse({"why_company": "  Order book.  ", "why_now": "   "})

    assert parsed == ThesisText(why_company="Order book.")
    with pytest.raises(InvalidDecisionError, match="Why now is 2,001 characters"):
        ThesisText.parse({"why_now": "x" * 2001})


def test_starting_needs_a_nifty_500_company_and_a_rejected_one_is_reopened_instead(
    session: Session, seeded: int
) -> None:
    outside = Instrument(
        isin="INE999999990", symbol="GOLDBEES", name="Gold ETF", asset_class=AssetClass.GOLD
    )
    session.add(outside)
    session.flush()
    company = at(session, "S2", State.REJECTED)

    with pytest.raises(InvalidDecisionError, match="GOLDBEES is not in the Nifty 500 list"):
        decisions.start_research(session, outside, None, now=NOW)
    with pytest.raises(DecisionRefusedError, match=r"already on the board as rejected\. Reopen"):
        decisions.start_research(session, company, None, now=NOW)


def test_the_board_screens_the_shortlist_less_the_names_started(
    session: Session, seeded: int
) -> None:
    at(session, "S3", State.RESEARCHING)
    at(session, "S1", State.REJECTED)

    found = board.board(session, None)
    rows = {(row.company.symbol, row.state, row.on_shortlist) for row in found.rows}

    assert found.run is not None
    assert found.run.id == seeded
    assert rows == {
        ("S2", BoardState.SCREENED, True),
        ("S5", BoardState.SCREENED, True),
        ("S6", BoardState.SCREENED, True),
        ("S7", BoardState.SCREENED, True),
        ("S3", BoardState.RESEARCHING, True),
        # S1 failed the cash flow gate, so it is not on the shortlist.
        ("S1", BoardState.REJECTED, False),
    }


def test_the_board_screens_the_run_it_is_given(session: Session, seeded: int) -> None:
    # A newer run that holds only banks shortlists no one: S9 has no company score.
    newer = add_run(session, NOW + timedelta(hours=1), {"banks": ("0.8", False)})
    at(session, "S2", State.RESEARCHING)

    newest = board.board(session, None)
    older = board.board(session, seeded)

    assert newest.run is not None and newest.run.id == newer
    assert [(row.company.symbol, row.on_shortlist) for row in newest.rows] == [("S2", False)]
    assert [row.company.symbol for row in older.rows if row.state == BoardState.SCREENED] == [
        "S3",
        "S5",
        "S6",
        "S7",
    ]


def test_the_board_without_a_run_lists_only_names_started(
    session: Session, store: RawStore
) -> None:

    add_members(session, store, ["it"])

    found = board.board(session, None)

    assert (found.run, found.rows) == (None, ())


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"))
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def trail(engine: Engine) -> list[tuple[str, str | None, Any, Any]]:
    with Session(engine) as session:
        return [
            (row.action, row.entity_id, row.before, row.after)
            for row in session.scalars(
                select(AuditLog).where(AuditLog.entity_type == "candidate").order_by(AuditLog.id)
            )
        ]


THESIS = {
    "why_company": " Order book covers three years of revenue. ",
    "why_now": "Capital goods is starting.",
    "must_go_right": "",
    "proves_wrong": "Order inflow below revenue for two quarters.",
    "exit_triggers": "",
}
STORED_THESIS = {
    "why_company": "Order book covers three years of revenue.",
    "why_now": "Capital goods is starting.",
    "must_go_right": None,
    "proves_wrong": "Order inflow below revenue for two quarters.",
    "exit_triggers": None,
}


def test_each_decision_through_the_api_is_audited_once_with_before_and_after(
    client: TestClient, clean_ops: Engine
) -> None:
    s2 = isin(2)
    started = client.post("/api/candidates", json={"isin": s2})
    again = client.post("/api/candidates", json={"isin": s2, "run_id": 1})
    thesis = client.put(f"/api/candidates/{s2}/thesis", json=THESIS)
    thesis_again = client.put(f"/api/candidates/{s2}/thesis", json=THESIS)
    candidate = client.put(f"/api/candidates/{s2}/state", json={"state": "candidate"})
    candidate_again = client.put(f"/api/candidates/{s2}/state", json={"state": "candidate"})
    rejected = client.put(
        f"/api/candidates/{s2}/state", json={"state": "rejected", "reason": " Too dear. "}
    )

    assert [
        r.status_code
        for r in (started, again, thesis, thesis_again, candidate, candidate_again, rejected)
    ] == [200] * 7
    assert started.json() == {
        "isin": s2,
        "state": "researching",
        "run_id": 1,
        "started_at": "2026-11-20T10:00:00+05:30",
        "changed_at": "2026-11-20T10:00:00+05:30",
        "reject_reason": None,
    }
    assert thesis.json() == STORED_THESIS
    assert rejected.json()["reject_reason"] == "Too dear."
    assert trail(clean_ops) == [
        ("start_research", s2, None, {"state": "researching", "reject_reason": None, "run_id": 1}),
        ("set_thesis", s2, None, STORED_THESIS),
        (
            "set_candidate_state",
            s2,
            {"state": "researching", "reject_reason": None},
            {"state": "candidate", "reject_reason": None},
        ),
        (
            "set_candidate_state",
            s2,
            {"state": "candidate", "reject_reason": None},
            {"state": "rejected", "reject_reason": "Too dear."},
        ),
    ]


def test_a_changed_thesis_is_audited_with_the_text_before(
    client: TestClient, clean_ops: Engine
) -> None:
    s2 = isin(2)
    client.post("/api/candidates", json={"isin": s2})
    client.put(f"/api/candidates/{s2}/thesis", json=THESIS)
    client.put(f"/api/candidates/{s2}/thesis", json=THESIS | {"exit_triggers": "Margin < 10%."})

    assert trail(clean_ops)[-1] == (
        "set_thesis",
        s2,
        STORED_THESIS,
        STORED_THESIS | {"exit_triggers": "Margin < 10%."},
    )


@pytest.mark.parametrize(
    ("method", "path", "body", "status", "detail"),
    [
        ("post", "/api/candidates", {"isin": "INE999999990"}, 404, "No instrument"),
        ("post", "/api/candidates", {"isin": isin(2), "run_id": 9}, 404, "no research run 9"),
        ("put", f"/api/candidates/{isin(2)}/state", {"state": "rejected"}, 409, "not being"),
        ("put", f"/api/candidates/{isin(2)}/thesis", THESIS, 409, "Start research"),
    ],
)
def test_refused_requests_change_nothing(
    client: TestClient,
    clean_ops: Engine,
    method: str,
    path: str,
    body: dict[str, Any],
    status: int,
    detail: str,
) -> None:
    response = client.request(method.upper(), path, json=body)

    assert response.status_code == status
    assert detail in response.json()["detail"]
    assert trail(clean_ops) == []


def test_refusals_through_the_api_say_why(client: TestClient, clean_ops: Engine) -> None:
    s2 = isin(2)
    client.post("/api/candidates", json={"isin": s2})

    no_reason = client.put(f"/api/candidates/{s2}/state", json={"state": "rejected"})
    no_thesis = client.put(f"/api/candidates/{s2}/state", json={"state": "candidate"})
    too_long = client.put(f"/api/candidates/{s2}/thesis", json={"why_now": "x" * 2001})

    assert (no_reason.status_code, no_reason.json()["detail"]) == (
        422,
        "Give a reason of 1 to 500 characters for rejecting it.",
    )
    assert (no_thesis.status_code, no_thesis.json()["detail"]) == (
        409,
        "Write why this company, why now and what would prove the thesis wrong in the thesis "
        "before making S2 a candidate.",
    )
    assert too_long.status_code == 422
    assert len(trail(clean_ops)) == 1


def test_the_board_groups_every_state_in_order(client: TestClient) -> None:
    client.post("/api/candidates", json={"isin": isin(3)})
    client.post("/api/candidates", json={"isin": isin(1)})
    client.put(f"/api/candidates/{isin(1)}/state", json={"state": "rejected", "reason": "Cash."})

    found = client.get("/api/candidates").json()
    rows = {g["state"]: [r["symbol"] for r in g["rows"]] for g in found["groups"]}

    assert found["run"] == {"id": 1, "taken_at": "2026-11-20T10:00:00+05:30"}
    assert rows == {
        "screened": ["S2", "S5", "S6", "S7"],
        "researching": ["S3"],
        "candidate": [],
        "watchlist": [],
        "rejected": ["S1"],
    }
    s1 = found["groups"][4]["rows"][0]
    assert (s1["on_shortlist"], s1["reject_reason"], s1["sector_name"]) == (
        False,
        "Cash.",
        "Capital goods",
    )
    assert client.get("/api/candidates", params={"run_id": 9}).status_code == 404


def test_the_screen_says_where_research_on_each_name_stands(client: TestClient) -> None:
    client.post("/api/candidates", json={"isin": isin(3)})

    names = client.get("/api/screen/runs/1").json()["names"]
    states = {name["symbol"]: name["candidate_state"] for name in names}

    assert (states["S3"], states["S2"]) == ("researching", None)


def test_a_candidates_page_shows_its_thesis_and_the_context_read_now(
    client: TestClient,
) -> None:
    client.post("/api/candidates", json={"isin": isin(1)})
    client.put(f"/api/candidates/{isin(1)}/thesis", json=THESIS)

    found = client.get(f"/api/candidates/{isin(1)}").json()
    screened = client.get(f"/api/candidates/{isin(2)}").json()
    bank = client.get(f"/api/candidates/{isin(9)}").json()

    assert (found["state"], found["candidate"]["run_id"], found["thesis"]) == (
        "researching",
        1,
        STORED_THESIS,
    )
    assert found["sector_newest"] == found["sector_started"]
    assert found["sector_newest"] == {
        "run": {"id": 1, "taken_at": "2026-11-20T10:00:00+05:30"},
        "composite": "1.0000",
        "stage": None,
        "stage_detail": "Not staged in this test.",
        "early": False,
    }
    assert found["screen"] == {
        "run": {"id": 1, "taken_at": "2026-11-20T10:00:00+05:30"},
        "passes": False,
        "dropped_at": "quality",
        "step_name": "Quality gates",
        "reason": "Operating cash flow was negative in 3 of its last 5 stored years (Mar 2024, "
        "Mar 2025, Mar 2026); the gate drops 3 or more.",
    }
    assert (found["score"]["rank"], found["score"]["ranked"], found["score"]["member"]) == (
        1,
        7,
        True,
    )
    assert (screened["state"], screened["candidate"], screened["screen"]["passes"]) == (
        "screened",
        None,
        True,
    )
    assert (bank["state"], bank["score"]["composite"]) == (None, None)
