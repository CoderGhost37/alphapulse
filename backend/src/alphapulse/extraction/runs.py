"""Extraction runs: queueing a document, the monthly cap, sending to OpenAI once, and recording
the answer as proposals. The only writer of `extraction_run`, and of `extraction_proposal`,
`extraction_quote` and `extraction_sector` until a proposal is reviewed.

A run moves queued -> sending -> done or failed. `sending` and its reservation are committed
before the request goes out, and the answer is committed before it is parsed. The worker runs
this job under its per-job lock, so a run still `sending` when the job starts was left by a
process that stopped: with an answer it is parsed again, without one it fails as `no_answer`
and its reservation keeps counting. Nothing is ever sent twice by itself.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

import httpx2
from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alphapulse.clock import IST, Clock
from alphapulse.documents import quote_check
from alphapulse.extraction import contract
from alphapulse.extraction.contract import Answer, DocumentIdentity, ProposedTheme
from alphapulse.extraction.openai_client import OpenAIError, Reply, count_input_tokens, generate
from alphapulse.logs import redact
from alphapulse.models import (
    AuditLog,
    DocumentPage,
    DocumentParse,
    ExtractionProposal,
    ExtractionQuote,
    ExtractionRun,
    ExtractionSector,
    SourceDocument,
    UserSettings,
)
from alphapulse.models.enums import (
    ExtractionOutcome,
    ExtractionStatus,
    ProposalStatus,
    ThemeDirection,
    ThemeDriver,
    ThemeGeography,
    ThemeHorizon,
    ThemeStage,
)

log = logging.getLogger(__name__)

DEFAULT_MONTHLY_CAP_USD = Decimal("10")
CAP_KEY = "extraction_cap"
_SPEND_LOCK = int.from_bytes(
    hashlib.blake2b(b"alphapulse.extraction.spend", digest_size=8).digest(), "big", signed=True
)


class RequestOutcome(StrEnum):
    QUEUED = "queued"
    # A run for this parse, prompt and model is already queued, sending or done.
    ALREADY = "already"


class NotSendableError(Exception):
    """The document is not marked as safe to send to OpenAI."""


@dataclass(frozen=True)
class Spend:
    month: date
    spent_usd: Decimal
    cap_usd: Decimal

    @property
    def remaining_usd(self) -> Decimal:
        return max(self.cap_usd - self.spent_usd, Decimal(0))


def _month_bounds(now: datetime) -> tuple[datetime, datetime, date]:
    first = now.astimezone(IST).date().replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    start = datetime(first.year, first.month, 1, tzinfo=IST)
    end = datetime(following.year, following.month, 1, tzinfo=IST)
    return start, end, first


def monthly_cap(session: Session) -> Decimal:
    found = session.get(UserSettings, CAP_KEY)
    if found is None:
        return DEFAULT_MONTHLY_CAP_USD
    return Decimal(found.value["monthly_usd"])


def set_monthly_cap(session: Session, cap_usd: Decimal, *, now: datetime) -> None:
    """Replace the cap in the caller's transaction. The same cap again changes nothing."""
    before = monthly_cap(session)
    if before == cap_usd:
        return
    value = {"monthly_usd": str(cap_usd)}
    statement = insert(UserSettings).values(key=CAP_KEY, value=value, updated_at=now)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[UserSettings.key], set_={"value": value, "updated_at": now}
        )
    )
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="set_extraction_cap",
            entity_type="user_settings",
            entity_id=CAP_KEY,
            before={"monthly_usd": str(before)},
            after=value,
        )
    )


def spend(session: Session, now: datetime) -> Spend:
    """What this IST month's sent runs cost or may have cost: each run's cost where usage came
    back, otherwise its reservation. A run counts in the month it was sent.
    """
    start, end, first = _month_bounds(now)
    spent = session.scalar(
        select(
            func.coalesce(
                func.sum(func.coalesce(ExtractionRun.cost_usd, ExtractionRun.reserved_usd)), 0
            )
        ).where(ExtractionRun.sent_at >= start, ExtractionRun.sent_at < end)
    )
    return Spend(first, Decimal(spent or 0), monthly_cap(session))


def request_extraction(
    session: Session, document_id: int, *, now: datetime
) -> tuple[RequestOutcome, int]:
    """Queue the document's first parse under the current prompt and model, in the caller's
    transaction. Raises LookupError for an unknown document, NotSendableError for one not marked.
    """
    document = session.get(SourceDocument, document_id)
    if document is None:
        raise LookupError(f"no document {document_id}")
    if not document.may_send:
        raise NotSendableError(
            f"“{document.title}” is not marked as safe to send to OpenAI. Mark it first."
        )
    parse_id = session.scalar(
        select(func.min(DocumentParse.id)).where(DocumentParse.document_id == document_id)
    )
    if parse_id is None:
        raise LookupError(f"document {document_id} has no parse")
    live = session.scalar(
        select(ExtractionRun.id).where(
            ExtractionRun.parse_id == parse_id,
            ExtractionRun.prompt_version == contract.PROMPT_VERSION,
            ExtractionRun.model == contract.MODEL,
            ExtractionRun.status != ExtractionStatus.FAILED,
        )
    )
    if live is not None:
        return RequestOutcome.ALREADY, live
    run = ExtractionRun(
        document_id=document_id,
        parse_id=parse_id,
        prompt_version=contract.PROMPT_VERSION,
        model=contract.MODEL,
        status=ExtractionStatus.QUEUED,
        requested_at=now,
    )
    try:
        with session.begin_nested():
            session.add(run)
    except IntegrityError:
        return request_extraction(session, document_id, now=now)
    return RequestOutcome.QUEUED, run.id


def fail_queued(engine: Engine, now: datetime, detail: str) -> int:
    """End every queued run unsent, so the screen shows why nothing was sent."""
    with Session(engine) as session:
        queued = session.scalars(
            select(ExtractionRun).where(ExtractionRun.status == ExtractionStatus.QUEUED)
        ).all()
        for run in queued:
            _finish(run, ExtractionStatus.FAILED, ExtractionOutcome.API_ERROR, now, detail)
        session.commit()
        return len(queued)


def has_work(session: Session) -> bool:
    waiting = session.scalar(
        select(func.count())
        .select_from(ExtractionRun)
        .where(ExtractionRun.status.in_((ExtractionStatus.QUEUED, ExtractionStatus.SENDING)))
    )
    return bool(waiting)


@dataclass(frozen=True)
class _Prepared:
    run_id: int
    document: DocumentIdentity
    pages: tuple[str, ...]


def process_queue(engine: Engine, http: httpx2.Client, clock: Clock) -> int:
    """Settle runs a stopped worker left, then send every queued run once, oldest first.
    Call it only under the job's lock. Returns how many runs ended.
    """
    ended = _recover(engine, clock)
    while (prepared := _next_queued(engine, clock)) is not None:
        _process(engine, http, clock, prepared)
        ended += 1
    return ended


def _recover(engine: Engine, clock: Clock) -> int:
    with Session(engine) as session:
        stranded = [
            (run.id, run.response_text is not None)
            for run in session.scalars(
                select(ExtractionRun).where(ExtractionRun.status == ExtractionStatus.SENDING)
            )
        ]
    for run_id, answered in stranded:
        if answered:
            _parse(engine, run_id, clock())
        else:
            _end(
                engine,
                run_id,
                ExtractionOutcome.NO_ANSWER,
                clock(),
                "No answer was recorded before the worker stopped. OpenAI may have billed the "
                "request, so its reservation counts.",
            )
    return len(stranded)


def _next_queued(engine: Engine, clock: Clock) -> _Prepared | None:
    """The oldest queued run that may be sent. Runs whose document was unmarked fail unsent."""
    while True:
        with Session(engine) as session:
            run = session.scalars(
                select(ExtractionRun)
                .where(ExtractionRun.status == ExtractionStatus.QUEUED)
                .order_by(ExtractionRun.requested_at, ExtractionRun.id)
                .limit(1)
            ).one_or_none()
            if run is None:
                return None
            prepared = _prepare(session, run)
            if prepared is not None:
                return prepared
            run_id = run.id
        _end(
            engine,
            run_id,
            ExtractionOutcome.NOT_SENDABLE,
            clock(),
            "The document was unmarked as safe to send before the run started. Nothing was sent.",
        )


def _prepare(session: Session, run: ExtractionRun) -> _Prepared | None:
    document = session.get_one(SourceDocument, run.document_id)
    if not document.may_send:
        return None
    return _Prepared(run.id, identity(document), _pages(session, run.parse_id))


def _pages(session: Session, parse_id: int) -> tuple[str, ...]:
    return tuple(
        session.scalars(
            select(DocumentPage.text)
            .where(DocumentPage.parse_id == parse_id)
            .order_by(DocumentPage.page_number)
        )
    )


def identity(document: SourceDocument) -> DocumentIdentity:
    """How the request names the document."""
    return DocumentIdentity(
        ref=f"document-{document.id}@{document.sha256[:12]}",
        publisher=document.publisher,
        title=document.title,
        published_on=document.published_on.isoformat() if document.published_on else None,
    )


def _process(engine: Engine, http: httpx2.Client, clock: Clock, prepared: _Prepared) -> None:
    """Count, reserve under the cap, send once, keep the answer, then parse it. Each step
    commits, so the record always shows whether the request may have gone out.
    """
    try:
        counted = count_input_tokens(http, contract.count_body(prepared.document, prepared.pages))
    except (OpenAIError, httpx2.TransportError) as error:
        _end(engine, prepared.run_id, ExtractionOutcome.API_ERROR, clock(), str(error))
        return
    if counted > contract.MAX_INPUT_TOKENS:
        _end(
            engine,
            prepared.run_id,
            ExtractionOutcome.TOO_LONG,
            clock(),
            f"The document counts {counted:,} input tokens, above the "
            f"{contract.MAX_INPUT_TOKENS:,} this extractor sends. Nothing was sent.",
        )
        return
    if not _reserve(engine, prepared.run_id, counted, clock()):
        return
    body = contract.request_body(prepared.document, prepared.pages)
    try:
        reply = generate(http, body)
    except httpx2.ConnectError as error:
        _release(engine, prepared.run_id, clock(), f"OpenAI could not be reached: {error}")
        return
    except httpx2.RequestError as error:
        log.warning("extraction run %s got no answer: %s", prepared.run_id, type(error).__name__)
        _end(
            engine,
            prepared.run_id,
            ExtractionOutcome.NO_ANSWER,
            clock(),
            "The request got no answer. OpenAI may have billed it, so its reservation counts.",
        )
        return
    _keep_answer(engine, prepared.run_id, reply)
    _parse(engine, prepared.run_id, clock())


def _reserve(engine: Engine, run_id: int, counted: int, now: datetime) -> bool:
    """Mark the run as sending with its reservation, or fail it when the cap has no room.
    Reservations wait for each other, so two runs can never both fit in the last dollar.
    The document's mark is read again here, under lock, just before the send.
    """
    reservation = contract.reservation_usd(counted)
    with Session(engine) as session:
        session.execute(select(func.pg_advisory_xact_lock(_SPEND_LOCK)))
        run = session.get_one(ExtractionRun, run_id, with_for_update=True)
        document = session.get_one(SourceDocument, run.document_id, with_for_update=True)
        run.input_tokens = counted
        month = spend(session, now)
        if not document.may_send:
            outcome = ExtractionOutcome.NOT_SENDABLE
            detail = "The document was unmarked as safe to send. Nothing was sent."
        elif month.spent_usd + reservation > month.cap_usd:
            outcome = ExtractionOutcome.OVER_CAP
            detail = (
                f"Sending could cost up to US${reservation}, and US${month.remaining_usd} of "
                f"this month's US${month.cap_usd} cap is left. Nothing was sent."
            )
        else:
            run.status = ExtractionStatus.SENDING
            run.sent_at = now
            run.reserved_usd = reservation
            session.commit()
            return True
        _finish(run, ExtractionStatus.FAILED, outcome, now, detail)
        session.commit()
        return False


def _release(engine: Engine, run_id: int, now: datetime, detail: str) -> None:
    """No byte reached OpenAI, so the run was not sent and holds no reservation."""
    with Session(engine) as session:
        run = session.get_one(ExtractionRun, run_id, with_for_update=True)
        run.sent_at = None
        run.reserved_usd = None
        _finish(run, ExtractionStatus.FAILED, ExtractionOutcome.API_ERROR, now, detail)
        session.commit()


def _end(
    engine: Engine, run_id: int, outcome: ExtractionOutcome, now: datetime, detail: str
) -> None:
    with Session(engine) as session:
        run = session.get_one(ExtractionRun, run_id, with_for_update=True)
        _finish(run, ExtractionStatus.FAILED, outcome, now, detail)
        session.commit()


def _keep_answer(engine: Engine, run_id: int, reply: Reply) -> None:
    """Commit the answer exactly as received, before anything reads it."""
    with Session(engine) as session:
        run = session.get_one(ExtractionRun, run_id, with_for_update=True)
        run.response_text = reply.text
        run.http_status = reply.status
        session.commit()


def _parse(engine: Engine, run_id: int, now: datetime) -> None:
    """Read the kept answer. An answer that cannot be stored, such as one holding a NUL, ends
    the run as malformed instead of leaving it `sending` to fail again on every pass.
    """
    try:
        _parse_once(engine, run_id, now)
    except Exception:
        log.exception("extraction run %s: the answer could not be stored", run_id)
        _end_unstorable(engine, run_id, now)


def _end_unstorable(engine: Engine, run_id: int, now: datetime) -> None:
    with Session(engine) as session:
        run = session.get_one(ExtractionRun, run_id, with_for_update=True)
        _settle(run, contract.answer_usage(Reply(0, run.response_text or "").json()))
        _finish(
            run,
            ExtractionStatus.FAILED,
            ExtractionOutcome.MALFORMED,
            now,
            "The answer could not be stored. It is kept on the run as received.",
        )
        session.commit()


def _settle(run: ExtractionRun, usage: contract.Usage | None) -> None:
    """Replace the reservation with the answer's cost where that is known. A 4xx answer with
    no usage was refused before any generation, so it cost nothing. Usage above the input limit
    may be priced at long-context rates, so the reservation keeps counting then.
    """
    if usage is not None:
        run.input_tokens = usage.input_tokens
        run.output_tokens = usage.output_tokens
        if usage.input_tokens <= contract.MAX_INPUT_TOKENS:
            run.cost_usd = usage.cost_usd
    elif run.http_status is not None and 400 <= run.http_status < 500:
        run.cost_usd = Decimal(0)


def _parse_once(engine: Engine, run_id: int, now: datetime) -> None:
    with Session(engine) as session:
        run = session.get_one(ExtractionRun, run_id, with_for_update=True)
        document = session.get_one(SourceDocument, run.document_id)
        prepared = _Prepared(run.id, identity(document), _pages(session, run.parse_id))
        answer = contract.read_answer(
            Reply(0, run.response_text or "").json(), prepared.document, len(prepared.pages)
        )
        _settle(run, answer.usage)
        done = answer.outcome in (ExtractionOutcome.PROPOSALS, ExtractionOutcome.EMPTY)
        status = ExtractionStatus.DONE if done else ExtractionStatus.FAILED
        _finish(run, status, answer.outcome, now, answer.detail)
        for ordinal, checked in enumerate(_checked(answer, prepared)):
            _store_proposal(session, run.id, ordinal, checked)
        session.commit()


@dataclass(frozen=True)
class _CheckedQuote:
    page_number: int
    quote: str
    result: str
    span: quote_check.Span | None


@dataclass(frozen=True)
class _CheckedTheme:
    theme: ProposedTheme
    quotes: tuple[_CheckedQuote, ...]
    reasons: tuple[str, ...]


def _checked(answer: Answer, prepared: _Prepared) -> list[_CheckedTheme]:
    checked = []
    seen_themes: dict[tuple[str, ...], int] = {}
    for index, theme in enumerate(answer.themes):
        quotes = []
        reasons = []
        seen_quotes: set[tuple[int, str]] = set()
        for number, evidence in enumerate(theme.evidence, start=1):
            page = prepared.pages[evidence.page - 1]
            key = (evidence.page, quote_check.normalize(evidence.quote).strip(" "))
            result = quote_check.check(page, evidence.quote)
            if key in seen_quotes:
                outcome, span = "duplicate_evidence", None
            elif isinstance(result, quote_check.Found):
                outcome, span = "found", result.span
            else:
                outcome, span = str(result.reason), None
            seen_quotes.add(key)
            if outcome != "found":
                reasons.append(f"Quote {number} on page {evidence.page}: {outcome}")
            quotes.append(_CheckedQuote(evidence.page, evidence.quote, outcome, span))
        if not theme.title.strip():
            reasons.append("The title is blank")
        codes = [sector.sector for sector in theme.affected_sectors]
        for code in sorted({code for code in codes if codes.count(code) > 1}):
            reasons.append(f"Sector {code} is listed twice")
        key_of_theme = (
            " ".join(theme.title.casefold().split()),
            theme.geography,
            theme.driver,
            theme.direction,
        )
        if key_of_theme in seen_themes:
            reasons.append(f"Repeats proposal {seen_themes[key_of_theme] + 1}")
        elif not reasons:
            seen_themes[key_of_theme] = index
        checked.append(_CheckedTheme(theme, tuple(quotes), tuple(reasons)))
    return checked


def _store_proposal(session: Session, run_id: int, ordinal: int, checked: _CheckedTheme) -> None:
    theme = checked.theme
    proposal = ExtractionProposal(
        run_id=run_id,
        ordinal=ordinal,
        title=theme.title.strip() or "(blank title)",
        geography=ThemeGeography(theme.geography),
        driver=ThemeDriver(theme.driver),
        direction=ThemeDirection(theme.direction),
        horizon=ThemeHorizon(theme.horizon),
        stage=ThemeStage(theme.stage_hint),
        status=ProposalStatus.AUTO_REJECTED if checked.reasons else ProposalStatus.AWAITING_REVIEW,
        reasons="\n".join(checked.reasons) or None,
    )
    session.add(proposal)
    session.flush()
    for number, quote in enumerate(checked.quotes):
        session.add(
            ExtractionQuote(
                proposal_id=proposal.id,
                ordinal=number,
                page_number=quote.page_number,
                quote=quote.quote,
                result=quote.result,
                match_start=quote.span.start if quote.span else None,
                match_end=quote.span.end if quote.span else None,
            )
        )
    for number, sector in enumerate(theme.affected_sectors):
        session.add(
            ExtractionSector(
                proposal_id=proposal.id,
                ordinal=number,
                sector_code=sector.sector,
                positive=sector.sign == "positive",
                reason=sector.reason.strip(),
            )
        )


def _finish(
    run: ExtractionRun,
    status: ExtractionStatus,
    outcome: ExtractionOutcome,
    now: datetime,
    detail: str | None,
) -> None:
    run.status = status
    run.outcome = outcome
    run.finished_at = now
    run.detail = redact(detail)[:500] if detail else None
