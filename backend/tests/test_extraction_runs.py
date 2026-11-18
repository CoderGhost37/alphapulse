"""Extraction runs end to end against a fake OpenAI: what is sent, what is stored, what it
costs, the cap, and what happens when a send fails or the worker stops part way.
"""

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest
from conftest import FakeClock
from extraction_fakes import NOW, OIL, PAGES, TABLE, FakeOpenAI, add_document, response, theme
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.documents import library
from alphapulse.extraction import contract, runs
from alphapulse.extraction.job import send_queued
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.models import ExtractionProposal, ExtractionQuote, ExtractionRun, SourceDocument
from alphapulse.models.enums import ExtractionOutcome, ExtractionStatus, ProposalStatus


@pytest.fixture
def document_id(clean_ops: Engine, tmp_path: Path) -> int:
    return add_document(clean_ops, tmp_path)


@pytest.fixture
def ref(clean_ops: Engine, document_id: int) -> str:
    with Session(clean_ops) as session:
        return runs.identity(session.get_one(SourceDocument, document_id)).ref


def queue(engine: Engine, document_id: int) -> tuple[runs.RequestOutcome, int]:
    with Session(engine) as session:
        queued = runs.request_extraction(session, document_id, now=NOW)
        session.commit()
    return queued


def process(engine: Engine, openai: FakeOpenAI, clock: FakeClock | None = None) -> int:
    with openai.client() as http:
        return runs.process_queue(engine, http, clock or FakeClock(NOW))


def run_row(engine: Engine, run_id: int) -> ExtractionRun:
    with Session(engine) as session:
        found = session.get_one(ExtractionRun, run_id)
        session.expunge(found)
        return found


def spent(engine: Engine) -> Decimal:
    with Session(engine) as session:
        return runs.spend(session, NOW).spent_usd


def test_a_queued_document_is_sent_once_and_its_proposals_checked(
    clean_ops: Engine, document_id: int, ref: str
) -> None:
    openai = FakeOpenAI(
        counted=1_200,
        answer=response(
            [
                theme(ref=ref),
                theme("Fiscal deficit falling", [(2, TABLE)], ref=ref),
                theme("Crude oil prices falling", [(1, OIL)], ref=ref),
            ],
            input_tokens=1_200,
            output_tokens=800,
        ),
    )
    _, run_id = queue(clean_ops, document_id)

    assert process(clean_ops, openai) == 1
    assert process(clean_ops, openai) == 0

    assert len(openai.generations) == 1
    sent = json.loads(openai.generations[0].content)
    assert (sent["model"], sent["store"], sent["instructions"]) == (
        "gpt-6.2-sol",
        False,
        contract.instructions(),
    )
    pages = [part["text"] for part in sent["input"][0]["content"][1:]]
    assert pages == [
        f"[document {ref}, physical page {number} of 2]\n{text}"
        for number, text in enumerate(PAGES, start=1)
    ]
    run = run_row(clean_ops, run_id)
    assert (run.status, run.outcome, run.input_tokens, run.output_tokens) == (
        ExtractionStatus.DONE,
        ExtractionOutcome.PROPOSALS,
        1_200,
        800,
    )
    # 1,200 x $2 + 800 x $10 per 1M tokens, plus 10%.
    assert run.cost_usd == Decimal("0.011440")
    assert spent(clean_ops) == Decimal("0.011440")
    with Session(clean_ops) as session:
        proposals = session.scalars(
            select(ExtractionProposal).order_by(ExtractionProposal.ordinal)
        ).all()
        assert [(p.status, p.reasons) for p in proposals] == [
            (ProposalStatus.AWAITING_REVIEW, None),
            (ProposalStatus.AUTO_REJECTED, "Quote 1 on page 2: partial"),
            (ProposalStatus.AUTO_REJECTED, "Repeats proposal 1"),
        ]
        found = session.scalars(
            select(ExtractionQuote).where(ExtractionQuote.proposal_id == proposals[0].id)
        ).one()
        assert (found.result, found.match_start, found.match_end) == ("found", 0, 47)


def test_a_second_request_finds_the_live_run_and_a_failed_one_can_be_retried(
    clean_ops: Engine, document_id: int
) -> None:
    outcome, first = queue(clean_ops, document_id)
    assert queue(clean_ops, document_id) == (runs.RequestOutcome.ALREADY, first)

    process(clean_ops, FakeOpenAI(answer=lambda _: httpx2.Response(500, json={"error": {}})))

    assert run_row(clean_ops, first).status is ExtractionStatus.FAILED
    retried, second = queue(clean_ops, document_id)
    assert (outcome, retried) == (runs.RequestOutcome.QUEUED, runs.RequestOutcome.QUEUED)
    assert second != first


def test_an_unmarked_document_is_refused_and_unmarking_stops_a_queued_run(
    clean_ops: Engine, tmp_path: Path, document_id: int
) -> None:
    other = add_document(clean_ops, tmp_path, may_send=False, content=b"%PDF-1.7 broker")
    with Session(clean_ops) as session, pytest.raises(runs.NotSendableError):
        runs.request_extraction(session, other, now=NOW)

    _, run_id = queue(clean_ops, document_id)
    with Session(clean_ops) as session:
        library.set_may_send(session, document_id, False, now=NOW)
        session.commit()
    openai = FakeOpenAI()
    process(clean_ops, openai)

    assert openai.requests == []
    assert run_row(clean_ops, run_id).outcome is ExtractionOutcome.NOT_SENDABLE


def test_a_run_whose_reservation_would_pass_the_cap_is_not_sent(
    clean_ops: Engine, document_id: int
) -> None:
    with Session(clean_ops) as session:
        runs.set_monthly_cap(session, Decimal("0.10"), now=NOW)
        session.commit()
    _, run_id = queue(clean_ops, document_id)
    openai = FakeOpenAI(counted=60_448)

    process(clean_ops, openai)

    assert openai.generations == []
    run = run_row(clean_ops, run_id)
    assert (run.outcome, run.sent_at, run.reserved_usd) == (ExtractionOutcome.OVER_CAP, None, None)
    assert f"up to US${contract.reservation_usd(60_448)}" in (run.detail or "")
    assert spent(clean_ops) == 0


def test_a_document_above_the_input_limit_is_not_sent(clean_ops: Engine, document_id: int) -> None:
    _, run_id = queue(clean_ops, document_id)
    openai = FakeOpenAI(counted=contract.MAX_INPUT_TOKENS + 1)

    process(clean_ops, openai)

    assert openai.generations == []
    assert run_row(clean_ops, run_id).outcome is ExtractionOutcome.TOO_LONG


def test_a_send_with_no_answer_keeps_its_reservation_and_a_refused_connection_does_not(
    clean_ops: Engine, tmp_path: Path, document_id: int
) -> None:
    def timeout(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    _, lost = queue(clean_ops, document_id)
    process(clean_ops, FakeOpenAI(answer=timeout))
    reserved = contract.reservation_usd(1_000)
    assert run_row(clean_ops, lost).outcome is ExtractionOutcome.NO_ANSWER
    assert spent(clean_ops) == reserved

    def refused(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    _, unsent = queue(clean_ops, document_id)
    process(clean_ops, FakeOpenAI(answer=refused))
    run = run_row(clean_ops, unsent)
    assert (run.outcome, run.sent_at) == (ExtractionOutcome.API_ERROR, None)
    assert spent(clean_ops) == reserved


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (
            {"error": {"type": "invalid_request_error", "message": "bad"}},
            ExtractionOutcome.API_ERROR,
        ),
        (response(status="incomplete"), ExtractionOutcome.INCOMPLETE),
        (response(), ExtractionOutcome.EMPTY),
    ],
    ids=["api-error", "incomplete", "empty"],
)
def test_each_answer_ends_the_run_with_its_outcome(
    clean_ops: Engine, document_id: int, answer: dict[str, Any], outcome: ExtractionOutcome
) -> None:
    _, run_id = queue(clean_ops, document_id)
    process(clean_ops, FakeOpenAI(answer=answer))
    run = run_row(clean_ops, run_id)
    assert run.outcome is outcome
    assert run.response_text is not None
    assert run.status is (
        ExtractionStatus.DONE if outcome is ExtractionOutcome.EMPTY else ExtractionStatus.FAILED
    )


def test_a_schema_breaking_answer_is_kept_and_stores_no_proposal(
    clean_ops: Engine, document_id: int, ref: str
) -> None:
    bad = theme(ref=ref) | {"confidence": "high"}
    _, run_id = queue(clean_ops, document_id)
    process(clean_ops, FakeOpenAI(answer=response([bad])))

    assert run_row(clean_ops, run_id).outcome is ExtractionOutcome.SCHEMA_INVALID
    with Session(clean_ops) as session:
        assert session.scalars(select(ExtractionProposal)).all() == []


def test_a_worker_that_stopped_mid_send_never_sends_again(
    clean_ops: Engine, document_id: int, ref: str
) -> None:
    _, lost = queue(clean_ops, document_id)
    with Session(clean_ops) as session:
        run = session.get_one(ExtractionRun, lost)
        run.status, run.sent_at, run.reserved_usd = ExtractionStatus.SENDING, NOW, Decimal("0.5")
        session.commit()
    openai = FakeOpenAI()

    process(clean_ops, openai, FakeClock(NOW + timedelta(hours=1)))

    assert openai.requests == []
    assert run_row(clean_ops, lost).outcome is ExtractionOutcome.NO_ANSWER
    assert spent(clean_ops) == Decimal("0.5")


def test_an_answer_kept_before_the_worker_stopped_is_read_on_the_next_pass(
    clean_ops: Engine, document_id: int, ref: str
) -> None:
    _, run_id = queue(clean_ops, document_id)
    with Session(clean_ops) as session:
        run = session.get_one(ExtractionRun, run_id)
        run.status, run.sent_at, run.reserved_usd = ExtractionStatus.SENDING, NOW, Decimal("0.5")
        run.response_text = json.dumps(response([theme(ref=ref)]))
        session.commit()

    process(clean_ops, FakeOpenAI())

    run = run_row(clean_ops, run_id)
    assert (run.outcome, run.cost_usd) == (ExtractionOutcome.PROPOSALS, Decimal("0.007700"))
    assert spent(clean_ops) == Decimal("0.007700")


def test_the_worker_job_sends_queued_runs_under_its_lock(
    clean_ops: Engine, document_id: int, ref: str
) -> None:
    queue(clean_ops, document_id)
    openai = FakeOpenAI(answer=response([theme(ref=ref)]))

    def body(context: JobContext) -> int:
        with openai.client() as http:
            return send_queued(context, http, FakeClock(NOW))

    job = JOBS["extract_documents"]
    result = Runner(clean_ops, clock=FakeClock(NOW)).run_now(
        Job(job.name, "test", job.schedule, body)
    )

    assert (result.error, result.rows_changed) == (None, 1)
    assert len(openai.generations) == 1


def test_the_worker_job_does_nothing_and_needs_no_key_when_nothing_is_queued(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY_FILE", raising=False)
    result = Runner(clean_ops, clock=FakeClock(NOW)).run_now(JOBS["extract_documents"])
    assert (result.error, result.rows_changed) == (None, 0)


def test_an_answer_that_cannot_be_stored_ends_its_run_and_the_queue_moves_on(
    clean_ops: Engine, tmp_path: Path, document_id: int, ref: str
) -> None:
    _, broken = queue(clean_ops, document_id)
    other = add_document(clean_ops, tmp_path, content=b"%PDF-1.7 other")
    _, waiting = queue(clean_ops, other)
    nul = theme("Crude\u0000oil", ref=ref)

    process(clean_ops, FakeOpenAI(answer=response([nul])))

    run = run_row(clean_ops, broken)
    assert (run.status, run.outcome, run.cost_usd) == (
        ExtractionStatus.FAILED,
        ExtractionOutcome.MALFORMED,
        Decimal("0.007700"),
    )
    assert run_row(clean_ops, waiting).status is not ExtractionStatus.QUEUED


def test_an_error_answer_refused_before_generation_costs_nothing(
    clean_ops: Engine, document_id: int
) -> None:
    _, run_id = queue(clean_ops, document_id)
    limited = {"error": {"type": "rate_limit_error", "message": "slow down"}}

    process(clean_ops, FakeOpenAI(answer=lambda _: httpx2.Response(429, json=limited)))

    run = run_row(clean_ops, run_id)
    assert (run.outcome, run.http_status, run.cost_usd) == (
        ExtractionOutcome.API_ERROR,
        429,
        Decimal(0),
    )
    assert spent(clean_ops) == 0


def test_a_proposal_is_not_rejected_for_repeating_one_that_was_rejected(
    clean_ops: Engine, document_id: int, ref: str
) -> None:
    queue(clean_ops, document_id)
    process(
        clean_ops,
        FakeOpenAI(
            answer=response([theme(quotes=[(1, "Oil prices will rise")], ref=ref), theme(ref=ref)])
        ),
    )

    with Session(clean_ops) as session:
        statuses = session.scalars(
            select(ExtractionProposal.status).order_by(ExtractionProposal.ordinal)
        ).all()
    assert statuses == [ProposalStatus.AUTO_REJECTED, ProposalStatus.AWAITING_REVIEW]


def test_a_worker_without_a_key_ends_queued_runs_with_the_reason(
    clean_ops: Engine, document_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY_FILE", raising=False)
    _, run_id = queue(clean_ops, document_id)

    result = Runner(clean_ops, clock=FakeClock(NOW)).run_now(JOBS["extract_documents"])

    assert result.error is not None and "OPENAI_API_KEY_FILE is not set" in result.error
    run = run_row(clean_ops, run_id)
    assert (run.status, run.sent_at) == (ExtractionStatus.FAILED, None)
    assert "OPENAI_API_KEY_FILE is not set" in (run.detail or "")
