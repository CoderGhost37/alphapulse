"""Splits and bonuses Kushagra confirms by hand, and the ones Upstox lists that he has not.

An action is entered already confirmed, since entering it is the confirmation the plan asks
for before lots change. It applies to every account's holding of the instrument, so each one
is rebuilt. When the entry matches a split or bonus in `listed_action_snapshot` by kind,
ex-date and ratio, it keeps the Upstox response that listed it.

A bonus lot is dated on the ex-date, since the ledger has no allotment date. An action whose
ex-date is still to come is refused: until then the shares held do not change.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.ledger.audit import audit
from alphapulse.ledger.errors import InvalidEntryError, LedgerRefusedError, NotFoundError
from alphapulse.ledger.rebuild import day_text, guarded, instrument_holdings
from alphapulse.models import CorporateAction, Instrument, ListedActionSnapshot, Lot, LotMatch
from alphapulse.models.enums import CorporateActionType, ListedAction, Source

RATIO_LIMIT = 1_000_000
_LISTED = {
    CorporateActionType.SPLIT: ListedAction.SPLIT,
    CorporateActionType.BONUS: ListedAction.BONUS,
}


@dataclass(frozen=True)
class ListedSplitOrBonus:
    """A split or bonus as Upstox's feed last stated it."""

    type: CorporateActionType
    ex_date: date
    ratio_from: int
    ratio_to: int
    announced_on: date
    record_date: date
    details: str
    known_from: datetime
    raw_artifact_id: int
    # The ledger's action of the same kind and ex-date, when there is one.
    entered_id: int | None


def listed(session: Session, instrument_id: int) -> list[ListedSplitOrBonus]:
    """Every split and bonus Upstox has listed for the instrument, newest ex-date first, each
    as last known, with the ledger action that matches it, if any.
    """
    latest = (
        select(
            ListedActionSnapshot,
            func.row_number()
            .over(
                partition_by=(
                    ListedActionSnapshot.kind,
                    ListedActionSnapshot.ex_date,
                    ListedActionSnapshot.announced_on,
                ),
                order_by=ListedActionSnapshot.known_from.desc(),
            )
            .label("rank"),
        )
        .where(
            ListedActionSnapshot.instrument_id == instrument_id,
            ListedActionSnapshot.kind.in_(list(_LISTED.values())),
        )
        .subquery()
    )
    rows = session.execute(select(latest).where(latest.c.rank == 1)).all()
    entered = {
        (row.type, row.ex_date): row.id
        for row in session.scalars(
            select(CorporateAction).where(CorporateAction.instrument_id == instrument_id)
        )
    }
    found = []
    for row in rows:
        kind = CorporateActionType(row.kind)
        if row.ratio_from is None or row.ratio_to is None:
            continue
        found.append(
            ListedSplitOrBonus(
                type=kind,
                ex_date=row.ex_date,
                ratio_from=row.ratio_from,
                ratio_to=row.ratio_to,
                announced_on=row.announced_on,
                record_date=row.record_date,
                details=row.details,
                known_from=row.known_from,
                raw_artifact_id=row.raw_artifact_id,
                entered_id=entered.get((kind, row.ex_date)),
            )
        )
    return sorted(found, key=lambda item: (item.ex_date, item.announced_on), reverse=True)


def _state(session: Session, row: CorporateAction) -> dict[str, Any]:
    return {
        "isin": session.get_one(Instrument, row.instrument_id).isin,
        "type": row.type.value,
        "ex_date": row.ex_date.isoformat(),
        "ratio_from": row.ratio_from,
        "ratio_to": row.ratio_to,
        "raw_artifact_id": row.raw_artifact_id,
    }


def _ratio(value: int, name: str) -> int:
    if not 0 < value <= RATIO_LIMIT:
        raise InvalidEntryError(f"The {name} must be a whole number from 1 to {RATIO_LIMIT:,}.")
    return value


def add_action(
    session: Session,
    instrument: Instrument,
    type: CorporateActionType,
    ex_date: date,
    ratio_from: int,
    ratio_to: int,
    *,
    now: datetime,
) -> CorporateAction:
    _ratio(ratio_from, "first number of the ratio")
    _ratio(ratio_to, "second number of the ratio")
    if type is CorporateActionType.SPLIT and ratio_from == ratio_to:
        raise InvalidEntryError(f"A {ratio_from}:{ratio_to} split leaves every holding as it was.")
    today = now.astimezone(IST).date()
    if ex_date > today:
        raise InvalidEntryError(
            f"The ex-date {day_text(ex_date)} is after today. Enter the action on or after it, "
            "when the shares held change."
        )
    clash = session.scalar(
        select(CorporateAction.id).where(
            CorporateAction.instrument_id == instrument.id,
            CorporateAction.type == type,
            CorporateAction.ex_date == ex_date,
        )
    )
    if clash is not None:
        raise LedgerRefusedError(
            f"{instrument.symbol or instrument.name} already has a {type.value} with ex-date "
            f"{day_text(ex_date)} (corporate action {clash}). Delete it to enter it again."
        )
    match = next(
        (
            item
            for item in listed(session, instrument.id)
            if (item.type, item.ex_date, item.ratio_from, item.ratio_to)
            == (type, ex_date, ratio_from, ratio_to)
        ),
        None,
    )
    row = CorporateAction(
        instrument_id=instrument.id,
        type=type,
        ex_date=ex_date,
        ratio_from=ratio_from,
        ratio_to=ratio_to,
        confirmed_at=now,
        source=Source.MANUAL,
        raw_artifact_id=None if match is None else match.raw_artifact_id,
    )
    guarded(session, instrument_holdings(session, instrument.id), lambda: session.add(row))
    audit(
        session,
        action="corporate_action_add",
        entity_type="corporate_action",
        entity_id=row.id,
        before=None,
        after=_state(session, row),
        now=now,
    )
    return row


def delete_action(session: Session, action_id: int, *, now: datetime) -> None:
    """Remove an action entered by hand and rebuild the lots without it. Refused when a later
    sell needed the units it added.
    """
    row = session.get(CorporateAction, action_id)
    if row is None:
        raise NotFoundError(f"No corporate action has the id {action_id}.")
    if row.source is not Source.MANUAL:
        raise LedgerRefusedError(
            f"Corporate action {action_id} came from {row.source.value}, not from an entry by hand."
        )
    before = _state(session, row)

    def remove() -> None:
        # Lots made by the action, and every lot that descends from one, point at it. The
        # rebuild that follows makes them again from what is left.
        lots = select(Lot.id).where(Lot.instrument_id == row.instrument_id)
        session.execute(delete(LotMatch).where(LotMatch.lot_id.in_(lots)))
        session.execute(delete(Lot).where(Lot.instrument_id == row.instrument_id))
        session.delete(row)

    guarded(session, instrument_holdings(session, row.instrument_id), remove)
    audit(
        session,
        action="corporate_action_delete",
        entity_type="corporate_action",
        entity_id=action_id,
        before=before,
        after=None,
        now=now,
    )
