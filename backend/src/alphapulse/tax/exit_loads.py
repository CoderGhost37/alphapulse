"""Exit loads per scheme, typed in by Kushagra from the scheme document, and the load a
redemption would pay. Nothing here is seeded or guessed: AMFI's files carry no exit load, so a
scheme without a schedule has none entered, which is not the same as having none.

Tiers. A schedule is a list of tiers in one unit, days or calendar months, as the document
states them. Units redeemed within a tier's period of their allotment pay its percent of their
redemption value, unless an earlier tier covers them; after the last tier there is no load.
"Within N" includes the boundary day: units allotted on 15 Jan 2026 redeemed on 15 Jan 2027
are within 12 months, and from 16 Jan 2027 they are past it. A month is a calendar month, so
the period ends on the same day N months on, or on that month's last day when it is shorter.
Documents word the boundary differently, so the note can record the scheme's own wording.

A free-units rule, such as "10% of units free each year", is kept in the note and shown, never
computed: whether it counts per purchase or per year, and how earlier redemptions used it,
differ by scheme, so the load shown is what applies without it.

Gain. SEBI sets the repurchase price at the NAV less the exit load, so the consideration
received on a redemption is already net of it, and the Income-tax Act computes a capital gain
from the consideration received less transfer expenses and cost. The load therefore comes off
the gain once (`SOURCES`, read on 21 Nov 2026). The load here is the lot's share of the
redemption value times the percent, rounded half to even to 4 places, where a fund applies
the percent to the NAV per unit, so the two can differ by a few paise.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.ledger.audit import audit
from alphapulse.ledger.errors import InvalidEntryError, NotFoundError
from alphapulse.ledger.rebuild import day_text
from alphapulse.lots.periods import add_months
from alphapulse.models import ExitLoadSchedule, ExitLoadTier, Scheme
from alphapulse.models.enums import ExitLoadUnit

MAX_TIERS = 12
LOAD_PLACES = 4
URL_LENGTH = 1000
NOTE_LENGTH = 500
# Longer than any scheme document states: ten years in either unit.
LONGEST = {ExitLoadUnit.DAYS: 3660, ExitLoadUnit.MONTHS: 120}
MONEY = Decimal("0.0001")
HUNDRED = Decimal(100)
SOURCES_READ_ON = date(2026, 11, 21)
# Verbatim from the official pages, read on SOURCES_READ_ON.
SOURCES: tuple[dict[str, str], ...] = (
    {
        "url": "https://www.sebi.gov.in/sebi_data/attachdocs/mar-2026/1774024028162.pdf",
        "title": "SEBI Master Circular for Mutual Funds, 20 Mar 2026, para 9.2",
        "passage": "(b) Repurchase Price = Applicable NAV \u00d7 (1 \u2013 Exit Load, if any) "
        "9.2.2. Exit loads shall be charged as a percentage of the NAV. Specifically, the "
        "repurchase price shall be determined by subtracting the applicable exit load, "
        "calculated as a percentage of the NAV, from the prevailing NAV.",
    },
    {
        "url": "https://egazette.gov.in/WriteReadData/2025/265620.pdf",
        "title": "Income-tax Act, 2025, section 72(1) (section 48 of the 1961 Act)",
        "passage": '72. (1) Income chargeable under the head "Capital gains" shall be computed, '
        "by deducting from the full value of the consideration received or accruing as a "
        "result of the transfer of the capital asset, the following amounts:— (a) expenditure "
        "incurred wholly and exclusively in connection with such transfer; and (b) the cost of "
        "acquisition of the asset and the cost of any improvement thereto.",
    },
)


@dataclass(frozen=True)
class Tier:
    within: int
    load_percent: Decimal


@dataclass(frozen=True)
class Schedule:
    unit: ExitLoadUnit
    tiers: tuple[Tier, ...]
    document_url: str
    checked_on: date
    note: str | None
    updated_at: datetime | None = None

    def describe(self) -> str:
        """The schedule in words, as a scheme document would put it."""
        parts = [
            f"{tier.load_percent.normalize():f}% within {_period(tier.within, self.unit)}"
            for tier in self.tiers
        ]
        last = self.tiers[-1]
        return f"{'; '.join(parts)}; nil after {_period(last.within, self.unit)}."


def _period(count: int, unit: ExitLoadUnit) -> str:
    word = "day" if unit is ExitLoadUnit.DAYS else "month"
    return f"{count} {word}{'' if count == 1 else 's'}"


def period_end(acquired_on: date, within: int, unit: ExitLoadUnit) -> date:
    """The last redemption date inside a tier of `within` days or months."""
    if unit is ExitLoadUnit.DAYS:
        return acquired_on + timedelta(days=within)
    return add_months(acquired_on, within)


@dataclass(frozen=True)
class Applied:
    """The tier a lot's units fall in on a redemption date, and when it changes."""

    # Null once past the last tier: no load.
    tier: Tier | None
    percent: Decimal
    # The last redemption date in this tier, and the load from the day after.
    ends_on: date | None
    next_percent: Decimal | None

    @property
    def changes_on(self) -> date | None:
        return None if self.ends_on is None else self.ends_on + timedelta(days=1)


def applied(schedule: Schedule, acquired_on: date, redeemed_on: date) -> Applied:
    tiers = schedule.tiers
    for index, tier in enumerate(tiers):
        ends_on = period_end(acquired_on, tier.within, schedule.unit)
        if redeemed_on <= ends_on:
            following = tiers[index + 1].load_percent if index + 1 < len(tiers) else Decimal(0)
            return Applied(tier, tier.load_percent, ends_on, following)
    return Applied(None, Decimal(0), None, None)


def load_amount(redemption_value: Decimal, percent: Decimal) -> Decimal:
    """The load in rupees, half to even to 4 places."""
    with localcontext() as context:
        context.prec = 60
        return (redemption_value * percent / HUNDRED).quantize(MONEY, ROUND_HALF_EVEN)


def _places(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _validate(schedule: Schedule, today: date) -> Schedule:
    tiers = schedule.tiers
    if not tiers:
        raise InvalidEntryError("Enter at least one tier, as the scheme document states it.")
    if len(tiers) > MAX_TIERS:
        raise InvalidEntryError(f"A schedule takes at most {MAX_TIERS} tiers.")
    longest = LONGEST[schedule.unit]
    for index, tier in enumerate(tiers):
        number = index + 1
        if tier.within <= 0 or tier.within > longest:
            raise InvalidEntryError(
                f"Tier {number}'s period must be from 1 to {_period(longest, schedule.unit)}, "
                f"not {tier.within}."
            )
        percent = tier.load_percent
        if not percent.is_finite() or percent <= 0 or percent >= HUNDRED:
            raise InvalidEntryError(
                f"Tier {number}'s load must be above 0% and below 100%. A nil load is the "
                "period after the last tier, so leave it out."
            )
        if _places(percent) > LOAD_PLACES:
            raise InvalidEntryError(
                f"Tier {number}'s load {percent:f}% has more than {LOAD_PLACES} decimal places."
            )
        if index > 0:
            before = tiers[index - 1]
            if tier.within <= before.within:
                raise InvalidEntryError(
                    f"Tier {number}'s period, {_period(tier.within, schedule.unit)}, must be "
                    f"longer than tier {index}'s, {_period(before.within, schedule.unit)}."
                )
            if percent >= before.load_percent:
                raise InvalidEntryError(
                    f"Tier {number}'s load, {percent.normalize():f}%, must be below tier "
                    f"{index}'s, {before.load_percent.normalize():f}%: a load falls the longer "
                    "units are held."
                )
    url = schedule.document_url.strip()
    if not (url.startswith("https://") or url.startswith("http://")) or " " in url:
        raise InvalidEntryError("The scheme document's link must be a web address (https://...).")
    if len(url) > URL_LENGTH:
        raise InvalidEntryError(f"The link is longer than {URL_LENGTH} characters.")
    if schedule.checked_on > today:
        raise InvalidEntryError(
            f"The checked date {day_text(schedule.checked_on)} is after today, {day_text(today)}."
        )
    note = (schedule.note or "").strip()
    if len(note) > NOTE_LENGTH:
        raise InvalidEntryError(f"The note is {len(note):,} characters. Keep it to {NOTE_LENGTH}.")
    return Schedule(
        unit=schedule.unit,
        tiers=tuple(Tier(t.within, t.load_percent) for t in tiers),
        document_url=url,
        checked_on=schedule.checked_on,
        note=note or None,
    )


def _scheme(session: Session, amfi_code: int) -> Scheme:
    found = session.scalars(select(Scheme).where(Scheme.amfi_code == amfi_code)).one_or_none()
    if found is None:
        raise NotFoundError(f"No scheme has the AMFI code {amfi_code}.")
    return found


def _read(session: Session, row: ExitLoadSchedule) -> Schedule:
    tiers = session.scalars(
        select(ExitLoadTier)
        .where(ExitLoadTier.scheme_id == row.scheme_id)
        .order_by(ExitLoadTier.within)
    )
    return Schedule(
        unit=row.unit,
        tiers=tuple(Tier(t.within, t.load_percent) for t in tiers),
        document_url=row.document_url,
        checked_on=row.checked_on,
        note=row.note,
        updated_at=row.updated_at,
    )


def schedule_of(session: Session, scheme_id: int) -> Schedule | None:
    row = session.get(ExitLoadSchedule, scheme_id)
    return None if row is None else _read(session, row)


def schedules(session: Session) -> list[tuple[Scheme, Schedule]]:
    """Every scheme with a schedule entered, by name."""
    rows = session.execute(
        select(Scheme, ExitLoadSchedule)
        .join(ExitLoadSchedule, ExitLoadSchedule.scheme_id == Scheme.id)
        .order_by(Scheme.name, Scheme.amfi_code)
    ).all()
    return [(scheme, _read(session, row)) for scheme, row in rows]


def _state(scheme: Scheme, schedule: Schedule) -> dict[str, Any]:
    return {
        "amfi_code": scheme.amfi_code,
        "unit": schedule.unit.value,
        "tiers": [
            {"within": t.within, "load_percent": f"{t.load_percent.normalize():f}"}
            for t in schedule.tiers
        ],
        "document_url": schedule.document_url,
        "checked_on": schedule.checked_on.isoformat(),
        "note": schedule.note,
    }


def set_schedule(
    session: Session, amfi_code: int, entered: Schedule, *, now: datetime
) -> tuple[Scheme, Schedule]:
    """Enter or replace a scheme's schedule. The same values again change nothing."""
    scheme = _scheme(session, amfi_code)
    schedule = _validate(entered, now.astimezone(IST).date())
    row = session.get(ExitLoadSchedule, scheme.id)
    before = None if row is None else _state(scheme, _read(session, row))
    after = _state(scheme, schedule)
    if row is not None and before == after:
        return scheme, _read(session, row)
    if row is None:
        row = ExitLoadSchedule(scheme_id=scheme.id)
        session.add(row)
    row.unit = schedule.unit
    row.document_url = schedule.document_url
    row.checked_on = schedule.checked_on
    row.note = schedule.note
    row.updated_at = now
    session.flush()
    session.execute(delete(ExitLoadTier).where(ExitLoadTier.scheme_id == scheme.id))
    session.add_all(
        ExitLoadTier(scheme_id=scheme.id, within=t.within, load_percent=t.load_percent)
        for t in schedule.tiers
    )
    session.flush()
    audit(
        session,
        action="exit_load_set",
        entity_type="exit_load_schedule",
        entity_id=scheme.id,
        before=before,
        after=after,
        now=now,
    )
    return scheme, _read(session, row)


def clear_schedule(session: Session, amfi_code: int, *, now: datetime) -> None:
    scheme = _scheme(session, amfi_code)
    row = session.get(ExitLoadSchedule, scheme.id)
    if row is None:
        raise NotFoundError(f"No exit load is entered for AMFI code {amfi_code}.")
    before = _state(scheme, _read(session, row))
    session.delete(row)
    session.flush()
    audit(
        session,
        action="exit_load_clear",
        entity_type="exit_load_schedule",
        entity_id=scheme.id,
        before=before,
        after=None,
        now=now,
    )
