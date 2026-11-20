"""The candidate journal: every Start research and every move into candidate, watchlist or
rejected, read from the audit log, with the name's price 3, 6 and 12 months later against the
Nifty 500 and its sector's own index. Computed when read, never stored, so the funnel's own
picks can be measured as they age.

Returns run from the close on the entry's IST day (the session on or before it) to the close
on each horizon's day, by the 7-day rule of `sector_index`, on closes adjusted for splits and
bonuses, with no dividends. The sector index uses the Nifty 500 members and the AMFI list in
use at the entry's moment; before any list was in use, today's, as the backtest does.
"""

import decimal
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.candidates.decisions import ThesisText
from alphapulse.clock import IST
from alphapulse.models import AuditLog, Instrument, InstrumentSector, ResearchRun, Sector, Thesis
from alphapulse.models.enums import CandidateState
from alphapulse.scoring import activity, sector_index
from alphapulse.scoring.forward import Baskets, closes, matured, percent
from alphapulse.scoring.sector_index import STALE_DAYS, Close

HORIZONS = (3, 6, 12)
# The plan's honesty rule: fewer matured entries than this at a horizon carry a warning.
MIN_MATURED = 20
_ACTIONS = ("start_research", "set_candidate_state", "set_thesis")
_DECIDED = (CandidateState.CANDIDATE, CandidateState.WATCHLIST, CandidateState.REJECTED)


class Decision(StrEnum):
    STARTED = "started"
    CANDIDATE = CandidateState.CANDIDATE.value
    WATCHLIST = CandidateState.WATCHLIST.value
    REJECTED = CandidateState.REJECTED.value


class JournalBucket(StrEnum):
    PICKED = "picked"
    REJECTED = "rejected"
    # Started and never moved to candidate, watchlist or rejected.
    UNDECIDED = "undecided"


class ThesisSource(StrEnum):
    # Replayed from the audit rows as it stood when the entry was made, or none written.
    HISTORY = "history"
    # The audit log holds no thesis write for a name that has one, so the thesis stored now.
    CURRENT = "current"


@dataclass(frozen=True)
class Company:
    instrument_id: int
    isin: str
    symbol: str | None
    name: str
    sector_code: str | None
    sector_name: str | None

    @property
    def label(self) -> str:
        return self.symbol or self.name


@dataclass(frozen=True)
class Horizon:
    months: int
    day: date
    matured: bool
    end: Close | None
    # Percent or percentage points, 4 places. None while due or without a close at both ends.
    name_return: Decimal | None
    nifty_return: Decimal | None
    sector_return: Decimal | None
    over_nifty: Decimal | None
    over_sector: Decimal | None
    # Why a value is missing, in words.
    notes: tuple[str, ...]


@dataclass(frozen=True)
class Entry:
    audit_id: int
    company: Company
    decided_at: datetime
    day: date
    decision: Decision
    # None for a Start research entry the name has moved on from.
    bucket: JournalBucket | None
    thesis: ThesisText | None
    thesis_source: ThesisSource
    reject_reason: str | None
    run_id: int | None
    run_taken_at: datetime | None
    start: Close | None
    # Set when the sector index uses today's members because no list was in use then.
    sector_basis: str | None
    horizons: tuple[Horizon, ...]


@dataclass(frozen=True)
class Summary:
    bucket: JournalBucket
    months: int
    matured: int
    # Matured with a close at both ends for the name and the Nifty 500.
    measured: int
    beat: int
    # Percent, 2 places. None with nothing measured.
    beat_share: Decimal | None
    mean_over_nifty: Decimal | None
    median_over_nifty: Decimal | None
    warning: bool


@dataclass(frozen=True)
class Journal:
    entries: tuple[Entry, ...]
    summary: tuple[Summary, ...]


@dataclass(frozen=True)
class _ThesisWrite:
    key: tuple[datetime, int]
    before: Mapping[str, Any] | None
    after: Mapping[str, Any] | None


@dataclass(frozen=True)
class _Raw:
    row: AuditLog
    decision: Decision
    run_id: int | None


def _thesis(raw: Mapping[str, Any] | None) -> ThesisText | None:
    if raw is None:
        return None
    text = ThesisText.parse(raw)
    return None if text == ThesisText() else text


def thesis_at(
    writes: Sequence[_ThesisWrite], key: tuple[datetime, int], current: ThesisText | None
) -> tuple[ThesisText | None, ThesisSource]:
    """The thesis as it stood just after the audit row at `key`."""
    if not writes:
        return current, ThesisSource.HISTORY if current is None else ThesisSource.CURRENT
    earlier = [write for write in writes if write.key <= key]
    if earlier:
        return _thesis(earlier[-1].after), ThesisSource.HISTORY
    return _thesis(writes[0].before), ThesisSource.HISTORY


def _companies(session: Session, isins: Sequence[str]) -> dict[str, Company]:
    rows = session.execute(
        select(
            Instrument.id,
            Instrument.isin,
            Instrument.symbol,
            Instrument.name,
            Sector.code,
            Sector.name,
        )
        .outerjoin(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .outerjoin(Sector, Sector.code == InstrumentSector.sector_code)
        .where(Instrument.isin.in_(isins))
    ).all()
    return {row[1]: Company(*row) for row in rows}


def _entries(rows: Sequence[AuditLog]) -> tuple[list[_Raw], dict[str, list[_ThesisWrite]]]:
    found: list[_Raw] = []
    writes: dict[str, list[_ThesisWrite]] = {}
    run_ids: dict[str, int | None] = {}
    for row in rows:
        isin = row.entity_id or ""
        after = row.after or {}
        if row.action == "set_thesis":
            writes.setdefault(isin, []).append(
                _ThesisWrite((row.occurred_at, row.id), row.before, row.after)
            )
        elif row.action == "start_research":
            run_ids[isin] = after.get("run_id")
            found.append(_Raw(row, Decision.STARTED, run_ids[isin]))
        else:
            state = after.get("state")
            if state in _DECIDED and state != (row.before or {}).get("state"):
                found.append(_Raw(row, Decision(state), run_ids.get(isin)))
    return found, writes


def _bucket(raw: _Raw, decided: set[str]) -> JournalBucket | None:
    if raw.decision == Decision.REJECTED:
        return JournalBucket.REJECTED
    if raw.decision != Decision.STARTED:
        return JournalBucket.PICKED
    return None if raw.row.entity_id in decided else JournalBucket.UNDECIDED


def _no_close(what: str, day: date) -> str:
    return f"No close for {what} on {day.day} {day:%b %Y} or the {STALE_DAYS} days before."


def journal(session: Session, *, now: datetime) -> Journal:
    """Every entry, newest first, with what has matured by `now`, and the summary."""
    today = now.astimezone(IST).date()
    rows = session.scalars(
        select(AuditLog)
        .where(AuditLog.entity_type == "candidate", AuditLog.action.in_(_ACTIONS))
        .order_by(AuditLog.occurred_at, AuditLog.id)
    ).all()
    raws, writes = _entries(rows)
    isins = sorted({raw.row.entity_id or "" for raw in raws})
    companies = _companies(session, isins)
    raws = [raw for raw in raws if (raw.row.entity_id or "") in companies]
    current = {
        isin: _thesis(ThesisText.stored(row).as_json())
        for isin, row in session.execute(
            select(Instrument.isin, Thesis)
            .join(Thesis, Thesis.instrument_id == Instrument.id)
            .where(Instrument.isin.in_(isins))
        ).all()
    }
    run_ids = {raw.run_id for raw in raws if raw.run_id is not None}
    run_times = dict(
        session.execute(
            select(ResearchRun.id, ResearchRun.taken_at).where(ResearchRun.id.in_(run_ids))
        ).all()
    )
    decided = {raw.row.entity_id or "" for raw in raws if raw.decision != Decision.STARTED}

    baskets = Baskets(session)
    fallback_note = (
        "No Nifty 500 list was in use then, so the sector index uses today's members, as the "
        "backtest does."
    )
    sector_members: dict[int, tuple[list[sector_index.Member], str | None]] = {}
    for raw in raws:
        company = companies[raw.row.entity_id or ""]
        basket = baskets.at(raw.row.occurred_at)
        note = None
        if all(member.units is None for member in basket.members):
            basket, note = baskets.at(now), fallback_note
        in_sector = [] if company.sector_code is None else basket.in_sector(company.sector_code)
        sector_members[raw.row.id] = (in_sector, note)

    days = {raw.row.id: raw.row.occurred_at.astimezone(IST).date() for raw in raws}
    ends = {
        raw.row.id: {h: sector_index.months_after(days[raw.row.id], h) for h in HORIZONS}
        for raw in raws
    }
    wanted = {companies[raw.row.entity_id or ""].instrument_id for raw in raws} | {
        member.instrument_id
        for members, _ in sector_members.values()
        for member in members
        if member.units is not None
    }
    asked = set(days.values()) | {
        end for by_horizon in ends.values() for end in by_horizon.values() if matured(end, today)
    }
    member_closes, nifty = closes(session, wanted, asked)

    entries = []
    for raw in raws:
        row, company = raw.row, companies[raw.row.entity_id or ""]
        day = days[row.id]
        start = member_closes[day].get(company.instrument_id)
        in_sector, note = sector_members[row.id]
        horizons = []
        for months in HORIZONS:
            end_day = ends[row.id][months]
            if not matured(end_day, today):
                horizons.append(
                    Horizon(months, end_day, False, None, None, None, None, None, None, ())
                )
                continue
            horizons.append(
                _horizon(
                    months,
                    end_day,
                    company,
                    day,
                    start,
                    member_closes,
                    nifty,
                    in_sector,
                )
            )
        thesis, source = thesis_at(
            writes.get(company.isin, []), (row.occurred_at, row.id), current.get(company.isin)
        )
        entries.append(
            Entry(
                row.id,
                company,
                row.occurred_at,
                day,
                raw.decision,
                _bucket(raw, decided),
                thesis,
                source,
                (row.after or {}).get("reject_reason")
                if raw.decision == Decision.REJECTED
                else None,
                raw.run_id,
                run_times.get(raw.run_id) if raw.run_id is not None else None,
                start,
                note,
                tuple(horizons),
            )
        )
    entries.sort(key=lambda entry: (entry.decided_at, entry.audit_id), reverse=True)
    return Journal(tuple(entries), summarise(entries))


def _horizon(
    months: int,
    end_day: date,
    company: Company,
    start_day: date,
    start: Close | None,
    member_closes: Mapping[date, Mapping[int, Close]],
    nifty: Mapping[date, Close | None],
    in_sector: list[sector_index.Member],
) -> Horizon:
    notes = []
    end = member_closes[end_day].get(company.instrument_id)
    if start is None:
        notes.append(_no_close(company.label, start_day))
    if end is None:
        notes.append(_no_close(company.label, end_day))
    name_return = (
        None if start is None or end is None else percent(sector_index.index_return(start, end))
    )
    nifty_return = percent(sector_index.index_return(nifty[start_day], nifty[end_day]))
    for day in (start_day, end_day):
        if nifty[day] is None:
            notes.append(_no_close("the Nifty 500", day))
    sector_return = None
    if company.sector_code is None:
        notes.append(f"{company.label} has no sector.")
    else:
        found = sector_index.sector_return(
            in_sector, member_closes[start_day], member_closes[end_day]
        )
        if found is None:
            notes.append(f"No member of {company.sector_name} had units and a close on both days.")
        else:
            sector_return = percent(found.percent)
    return Horizon(
        months,
        end_day,
        True,
        end,
        name_return,
        nifty_return,
        sector_return,
        None if name_return is None or nifty_return is None else name_return - nifty_return,
        None if name_return is None or sector_return is None else name_return - sector_return,
        tuple(notes),
    )


def summarise(entries: Sequence[Entry]) -> tuple[Summary, ...]:
    found = []
    for bucket in JournalBucket:
        for index, months in enumerate(HORIZONS):
            ripe = [
                entry.horizons[index]
                for entry in entries
                if entry.bucket == bucket and entry.horizons[index].matured
            ]
            excess = [h.over_nifty for h in ripe if h.over_nifty is not None]
            beat = sum(1 for value in excess if value > 0)
            with decimal.localcontext(prec=sector_index.PRECISION):
                found.append(
                    Summary(
                        bucket,
                        months,
                        len(ripe),
                        len(excess),
                        beat,
                        (Decimal(100 * beat) / len(excess)).quantize(Decimal("0.01"))
                        if excess
                        else None,
                        activity.rounded(sum(excess, Decimal(0)) / len(excess)) if excess else None,
                        activity.rounded(statistics.median(excess)) if excess else None,
                        len(ripe) < MIN_MATURED,
                    )
                )
    return tuple(found)
