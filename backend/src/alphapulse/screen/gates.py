"""The universe screen's quality gates (plan L5, step 5) and the auditor concerns Kushagra sets
by hand.

Each gate judges one company and says why in words. A gate that lacks the data to judge lets
the company pass with a note, so a gap in what Upstox sends never drops a name by itself.
"""

import decimal
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.companies.metrics import (
    EQUITY,
    METRICS,
    OPERATING_CASH_FLOW,
    Company,
    Missing,
    month_text,
)
from alphapulse.models import AuditLog, AuditorConcern, Instrument

# Operating cash flow is counted over at most this many of the newest stored years.
OCF_YEARS = 5
REASON_LENGTH = 500
_LEVERAGE = METRICS["liabilities_to_equity"]


class Gate(StrEnum):
    NEGATIVE_OCF = "negative_ocf"
    LEVERAGE = "leverage"
    PLEDGE = "pledge"
    AUDITOR_CONCERN = "auditor_concern"


class GateOutcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    # The data to judge is missing, so the company passes with a note.
    NOT_JUDGED = "not_judged"
    # The gate does not apply to the company's sector.
    EXEMPT = "exempt"
    OFF = "off"


@dataclass(frozen=True)
class GateCheck:
    gate: Gate
    outcome: GateOutcome
    detail: str


class InvalidConcernError(ValueError):
    pass


@dataclass(frozen=True)
class Concern:
    instrument_id: int
    isin: str
    symbol: str | None
    name: str
    reason: str
    set_at: datetime


def negative_ocf(company: Company, *, at_least: int) -> GateCheck:
    """Fails a company whose operating cash flow was negative in at least `at_least` of its
    newest `OCF_YEARS` stored years, on the basis and up to the year its metrics use.
    """
    if isinstance(company.statements, Missing):
        return GateCheck(
            Gate.NEGATIVE_OCF,
            GateOutcome.NOT_JUDGED,
            f"Operating cash flow not judged: {company.statements.reason}.",
        )
    books = company.statements
    statement, line = OPERATING_CASH_FLOW
    years = sorted(
        (
            month
            for (stored, month, stored_line) in books.lines
            if stored == statement and stored_line == line and month <= books.year
        ),
        reverse=True,
    )[:OCF_YEARS]
    negative = [month for month in years if books.lines[statement, month, line] < 0]
    if len(years) < at_least:
        return GateCheck(
            Gate.NEGATIVE_OCF,
            GateOutcome.NOT_JUDGED,
            f"Operating cash flow not judged: fewer than {at_least} years stored ({len(years)}).",
        )
    counted = f"{len(negative)} of its last {len(years)} stored years"
    if len(negative) >= at_least:
        months = ", ".join(month_text(month) for month in sorted(negative))
        return GateCheck(
            Gate.NEGATIVE_OCF,
            GateOutcome.FAILED,
            f"Operating cash flow was negative in {counted} ({months}); the gate drops "
            f"{at_least} or more.",
        )
    return GateCheck(
        Gate.NEGATIVE_OCF, GateOutcome.PASSED, f"Operating cash flow negative in {counted}."
    )


def _ratio_text(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'), rounding=decimal.ROUND_HALF_UP):f}"


def leverage(company: Company, *, limit: Decimal, sector_name: str) -> GateCheck:
    """Fails a company whose total liabilities to equity is above `limit`, or whose equity is
    not positive, which no limit can pass.
    """
    if not isinstance(company.statements, Missing):
        books = company.statements
        equity = books.lines.get((EQUITY[0], books.year, EQUITY[1]))
        if equity is not None and equity <= 0:
            return GateCheck(
                Gate.LEVERAGE,
                GateOutcome.FAILED,
                f"Total equity is ₹{equity.quantize(Decimal('0.01')):,f} crore at "
                f"{month_text(books.year)}, not positive, so its liabilities exceed its assets.",
            )
    reading = _LEVERAGE.read(company, _LEVERAGE.min_years)
    if isinstance(reading, Missing):
        return GateCheck(
            Gate.LEVERAGE,
            GateOutcome.NOT_JUDGED,
            f"Total liabilities to equity not judged: {reading.reason}.",
        )
    text = f"Total liabilities to equity {_ratio_text(reading)}"
    if reading > limit:
        return GateCheck(
            Gate.LEVERAGE,
            GateOutcome.FAILED,
            f"{text} is above the {sector_name} limit of {limit:f}.",
        )
    return GateCheck(
        Gate.LEVERAGE, GateOutcome.PASSED, f"{text}, within the {sector_name} limit of {limit:f}."
    )


def concern_check(concern: Concern | None) -> GateCheck:
    if concern is None:
        return GateCheck(Gate.AUDITOR_CONCERN, GateOutcome.PASSED, "No auditor concern set.")
    return GateCheck(
        Gate.AUDITOR_CONCERN,
        GateOutcome.FAILED,
        f"Auditor concern set by hand on {concern.set_at.astimezone(IST):%d %b %Y}: "
        f"{concern.reason}",
    )


def concerns(session: Session) -> dict[int, Concern]:
    """Every auditor concern set now, by instrument id."""
    return {
        instrument_id: Concern(instrument_id, isin, symbol, name, reason, set_at)
        for instrument_id, isin, symbol, name, reason, set_at in session.execute(
            select(
                AuditorConcern.instrument_id,
                Instrument.isin,
                Instrument.symbol,
                Instrument.name,
                AuditorConcern.reason,
                AuditorConcern.set_at,
            )
            .join(Instrument, Instrument.id == AuditorConcern.instrument_id)
            .order_by(Instrument.symbol, Instrument.name)
        )
    }


def _audit(
    session: Session,
    instrument: Instrument,
    action: str,
    before: AuditorConcern | None,
    after: str | None,
    now: datetime,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="auditor_concern",
            entity_id=instrument.isin,
            before=None if before is None else {"reason": before.reason},
            after=None if after is None else {"reason": after},
        )
    )


def set_concern(session: Session, instrument: Instrument, reason: str, *, now: datetime) -> bool:
    """Set or replace the concern in the caller's transaction. The same reason again changes
    nothing. Returns whether anything changed.
    """
    text = reason.strip()
    if not text or len(text) > REASON_LENGTH:
        raise InvalidConcernError(
            f"Give a reason of 1 to {REASON_LENGTH} characters for the auditor concern."
        )
    before = session.get(AuditorConcern, instrument.id)
    if before is not None and before.reason == text:
        return False
    _audit(session, instrument, "set_auditor_concern", before, text, now)
    if before is None:
        session.add(AuditorConcern(instrument_id=instrument.id, reason=text, set_at=now))
    else:
        before.reason, before.set_at = text, now
    session.flush()
    return True


def clear_concern(session: Session, instrument: Instrument, *, now: datetime) -> bool:
    """Clear the concern in the caller's transaction. Returns whether one was set."""
    before = session.get(AuditorConcern, instrument.id)
    if before is None:
        return False
    _audit(session, instrument, "clear_auditor_concern", before, None, now)
    session.delete(before)
    session.flush()
    return True


@dataclass(frozen=True)
class GateRule:
    gate: Gate
    name: str
    applied: bool
    detail: str


def gate_rules(
    *, ocf_on: bool, ocf_at_least: int, leverage_on: bool, concerns_set: int
) -> tuple[GateRule, ...]:
    """Each gate under the settings in force, and what it does in words."""
    off = "Off in the screen settings."
    return (
        GateRule(
            Gate.NEGATIVE_OCF,
            "Negative operating cash flow",
            ocf_on,
            f"Drops a company whose operating cash flow was negative in {ocf_at_least} or more "
            f"of its last {OCF_YEARS} stored years. With fewer years stored than that it passes "
            "with a note. Not for financials, whose operating cash flow swings with lending."
            if ocf_on
            else off,
        ),
        GateRule(
            Gate.LEVERAGE,
            "Total liabilities to equity",
            leverage_on,
            "Drops a company whose total liabilities to equity is above its sector's limit, or "
            "whose equity is not positive. It stands in for debt to equity: Upstox sends no "
            "borrowings, so every liability counts. A company without the value passes with a "
            "note. Not for financials."
            if leverage_on
            else off,
        ),
        GateRule(
            Gate.PLEDGE,
            "Promoter pledge",
            False,
            "No data source: Upstox sends no pledge figure.",
        ),
        GateRule(
            Gate.AUDITOR_CONCERN,
            "Auditor concern",
            True,
            f"Drops a company with an auditor concern set by hand. {concerns_set} set now.",
        ),
    )
