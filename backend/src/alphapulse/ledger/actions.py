"""Splits, bonuses and demergers Kushagra confirms by hand, and the splits and bonuses Upstox
lists or an uploaded NSE file states that he has not.

An action is entered already confirmed, since entering it is the confirmation the plan asks
for before lots change. It applies to every account's holding of the instrument, so each one
is rebuilt. When the entry matches a listed split or bonus by kind, ex-date and ratio, it keeps
the Upstox response or the uploaded file that stated it, Upstox's when both do.

A bonus lot is dated on the ex-date, since the ledger has no allotment date. An action whose
ex-date is still to come is refused: until then the shares held do not change.

Demerger. No source lists a demerger's terms, so every one is his: the company that demerged,
the ex-date, the company that left, the shares allotted for every so many held, and the percent
of the cost of acquisition the company's notice says moves to the new shares. In each account
every lot held at the start of the ex-date keeps its quantity and date and loses that percent
of its unsold cost and fees, and the holding of the company that left gets a lot for it with
the same acquisition date and exactly the cost that moved, available from the ex-date. A
demerger that would close a loop of demergers is refused, and so is any action of a company
on the day a demerger allots its own shares, since nothing says which comes first.
"""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.corporate_actions import share_actions
from alphapulse.ledger.audit import audit
from alphapulse.ledger.errors import InvalidEntryError, LedgerRefusedError, NotFoundError
from alphapulse.ledger.rebuild import day_text, guarded, instrument_holdings
from alphapulse.lots.engine import PERCENT_PLACES
from alphapulse.lots.store import Holding, InstrumentHolding, clear_lots, held_at_start_of
from alphapulse.models import CorporateAction, Instrument
from alphapulse.models.enums import CorporateActionType, Source
from alphapulse.suggestions import store as suggestions

RATIO_LIMIT = 1_000_000


@dataclass(frozen=True)
class ListedSplitOrBonus:
    """A split or bonus as Upstox's feed last stated it or an uploaded NSE file states it."""

    type: CorporateActionType
    ex_date: date
    ratio_from: int
    ratio_to: int
    source: Source
    # Upstox's announcement date; a file states none.
    announced_on: date | None
    record_date: date | None
    details: str
    known_from: datetime
    raw_artifact_id: int
    # The ledger's action of the same kind and ex-date, when there is one.
    entered_id: int | None
    # How the sources disagree on it, when they do.
    dispute: str | None


def listed(session: Session, instrument_id: int) -> list[ListedSplitOrBonus]:
    """Every split and bonus Upstox has listed or an uploaded file states for the instrument,
    newest ex-date first, each as last known, with the ledger action that matches it, if any.
    A file's statement that Upstox makes too, with the same ratio, is left out.
    """
    company = share_actions.read(session, [instrument_id]).get(instrument_id)
    if company is None:
        return []
    disputes = {s: dispute.text() for dispute in company.disputes for s in dispute.statements}
    upstox = {
        (s.action.kind, s.action.ex_date, s.action.ratio_from, s.action.ratio_to)
        for s in company.statements
        if s.source is Source.UPSTOX
    }
    entered = {
        (row.type, row.ex_date): row.id
        for row in session.scalars(
            select(CorporateAction).where(CorporateAction.instrument_id == instrument_id)
        )
    }
    found = []
    for statement in company.statements:
        action = statement.action
        terms = (action.kind, action.ex_date, action.ratio_from, action.ratio_to)
        if statement.source is not Source.UPSTOX and terms in upstox:
            continue
        kind = CorporateActionType(action.kind)
        found.append(
            ListedSplitOrBonus(
                type=kind,
                ex_date=action.ex_date,
                ratio_from=action.ratio_from,
                ratio_to=action.ratio_to,
                source=statement.source,
                announced_on=statement.announced_on,
                record_date=statement.record_date,
                details=statement.details,
                known_from=statement.known_from,
                raw_artifact_id=statement.raw_artifact_id,
                entered_id=entered.get((kind, action.ex_date)),
                dispute=disputes.get(statement),
            )
        )
    return sorted(found, key=lambda item: (item.ex_date, item.known_from), reverse=True)


def pending(
    session: Session, instrument_id: int, *, accounts: Collection[int], today: date
) -> list[ListedSplitOrBonus]:
    """One listed split or bonus per type and ex-date up to today that is not entered, or is
    entered with another ratio, and that found a share of the instrument held at the start of
    its ex-date in one of the accounts. One that found none changes no lot.
    """
    grouped: dict[tuple[CorporateActionType, date], list[ListedSplitOrBonus]] = defaultdict(list)
    for item in listed(session, instrument_id):
        if item.ex_date <= today:
            grouped[item.type, item.ex_date].append(item)
    found = []
    for (_, ex_date), candidates in grouped.items():
        item = candidates[0]
        entered = (
            None if item.entered_id is None else session.get_one(CorporateAction, item.entered_id)
        )
        if entered is not None:
            if any(_same_ratio(entered.ratio_from, entered.ratio_to, c) for c in candidates):
                continue
            mismatch = (
                f"The entered {entered.ratio_from}:{entered.ratio_to} ratio differs from the source"
            )
            item = replace(
                item, dispute=f"{item.dispute}. {mismatch}" if item.dispute else mismatch
            )
        if any(
            held_at_start_of(session, InstrumentHolding(account, instrument_id), ex_date)
            for account in accounts
        ):
            found.append(item)
    return sorted(found, key=lambda item: item.ex_date)


def _same_ratio(ratio_from: int, ratio_to: int, item: ListedSplitOrBonus) -> bool:
    return ratio_from * item.ratio_to == ratio_to * item.ratio_from


def _state(session: Session, row: CorporateAction) -> dict[str, Any]:
    state: dict[str, Any] = {
        "isin": session.get_one(Instrument, row.instrument_id).isin,
        "type": row.type.value,
        "ex_date": row.ex_date.isoformat(),
        "ratio_from": row.ratio_from,
        "ratio_to": row.ratio_to,
        "raw_artifact_id": row.raw_artifact_id,
    }
    if row.child_instrument_id is not None and row.cost_share_percent is not None:
        state["child_isin"] = session.get_one(Instrument, row.child_instrument_id).isin
        state["cost_share_percent"] = f"{row.cost_share_percent.normalize():f}"
    return state


def _ratio(value: int, name: str) -> int:
    if not 0 < value <= RATIO_LIMIT:
        raise InvalidEntryError(f"The {name} must be a whole number from 1 to {RATIO_LIMIT:,}.")
    return value


def _name(instrument: Instrument) -> str:
    return instrument.symbol or instrument.name


def _cost_share(value: Decimal | None) -> Decimal:
    if value is None:
        raise InvalidEntryError(
            "A demerger needs the percent of the cost that moves to the new shares, as the "
            "company's notice on the cost of acquisition states it."
        )
    if not value.is_finite() or not 0 < value < 100:
        raise InvalidEntryError("The cost share must be above 0% and below 100%.")
    if value != round(value, PERCENT_PLACES):
        raise InvalidEntryError(f"The cost share takes at most {PERCENT_PLACES} decimal places.")
    return value


def _demerges_into(session: Session, start: int, target: int) -> bool:
    """Whether shares of `target` descend from `start` through the demergers entered."""
    children: dict[int, list[int]] = {}
    for parent, child in session.execute(
        select(CorporateAction.instrument_id, CorporateAction.child_instrument_id).where(
            CorporateAction.child_instrument_id.is_not(None)
        )
    ):
        if child is not None:
            children.setdefault(parent, []).append(child)
    seen: set[int] = set()
    queue = [start]
    while queue:
        at = queue.pop()
        if at == target:
            return True
        if at not in seen:
            seen.add(at)
            queue += children.get(at, [])
    return False


def _refuse_same_day(
    session: Session, instrument: Instrument, child: Instrument | None, ex_date: date
) -> None:
    """A company's own action on the day a demerger allots its shares has no stated order."""
    allotted = session.scalars(
        select(CorporateAction).where(
            CorporateAction.child_instrument_id == instrument.id, CorporateAction.ex_date == ex_date
        )
    ).first()
    if allotted is not None:
        raise LedgerRefusedError(
            f"{_name(instrument)} is allotted shares in a demerger with the same ex-date, "
            f"{day_text(ex_date)} (corporate action {allotted.id}), and nothing says whether "
            "this action counts those shares. It is not entered."
        )
    if child is None:
        return
    own = session.scalars(
        select(CorporateAction).where(
            CorporateAction.instrument_id == child.id, CorporateAction.ex_date == ex_date
        )
    ).first()
    if own is not None:
        raise LedgerRefusedError(
            f"{_name(child)} has a {own.type.value} of its own with the same ex-date, "
            f"{day_text(ex_date)} (corporate action {own.id}), and nothing says whether it "
            "counts the shares this demerger allots. It is not entered."
        )


def add_action(
    session: Session,
    instrument: Instrument,
    type: CorporateActionType,
    ex_date: date,
    ratio_from: int,
    ratio_to: int,
    *,
    now: datetime,
    child: Instrument | None = None,
    cost_share_percent: Decimal | None = None,
) -> CorporateAction:
    """Confirm an action. `child`, the company that left, and `cost_share_percent`, the percent
    of each lot's cost that moves to its shares, are a demerger's and only a demerger's.
    """
    _ratio(ratio_from, "first number of the ratio")
    _ratio(ratio_to, "second number of the ratio")
    if type is CorporateActionType.SPLIT and ratio_from == ratio_to:
        raise InvalidEntryError(f"A {ratio_from}:{ratio_to} split leaves every holding as it was.")
    if type is CorporateActionType.DEMERGER:
        if child is None:
            raise InvalidEntryError("A demerger needs the share of the company that left.")
        if child.id == instrument.id:
            raise InvalidEntryError(
                f"{_name(instrument)} cannot be demerged from itself: name the share of the "
                "company that left."
            )
        cost_share_percent = _cost_share(cost_share_percent)
        if _demerges_into(session, child.id, instrument.id):
            raise LedgerRefusedError(
                f"{_name(instrument)} already comes from {_name(child)} through the demergers "
                "entered, so this one would make each the source of the other."
            )
    elif child is not None or cost_share_percent is not None:
        raise InvalidEntryError(
            f"Only a demerger names another share and a cost share, not a {type.value}."
        )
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
    _refuse_same_day(session, instrument, child, ex_date)
    match = min(
        (
            item
            for item in listed(session, instrument.id)
            if (item.type, item.ex_date) == (type, ex_date)
            and _same_ratio(ratio_from, ratio_to, item)
        ),
        key=lambda item: item.source is not Source.UPSTOX,
        default=None,
    )
    row = CorporateAction(
        instrument_id=instrument.id,
        type=type,
        ex_date=ex_date,
        ratio_from=ratio_from,
        ratio_to=ratio_to,
        child_instrument_id=None if child is None else child.id,
        cost_share_percent=cost_share_percent,
        confirmed_at=now,
        source=Source.MANUAL,
        raw_artifact_id=None if match is None else match.raw_artifact_id,
    )
    held = instrument_holdings(session, instrument.id)
    allotted: list[Holding] = (
        [] if child is None else [InstrumentHolding(h.account_id, child.id) for h in held]
    )
    guarded(session, [*held, *allotted], lambda: session.add(row))
    audit(
        session,
        action="corporate_action_add",
        entity_type="corporate_action",
        entity_id=row.id,
        before=None,
        after=_state(session, row),
        now=now,
    )
    if match is not None:
        suggestions.resolve(
            session,
            suggestions.action_key(instrument.id, type, ex_date),
            "The action was confirmed.",
            now,
        )
    return row


def confirm_pending(
    session: Session,
    instrument: Instrument,
    type: CorporateActionType,
    ex_date: date,
    ratio_from: int,
    ratio_to: int,
    *,
    now: datetime,
) -> CorporateAction:
    """Confirm a split or bonus on the terms a reminder stored when it was built. Refused
    unless `pending` still finds it now, for every account that holds the instrument, on the
    same terms and with no dispute: trades or sources may have changed since.
    """
    accounts = [holding.account_id for holding in instrument_holdings(session, instrument.id)]
    found = next(
        (
            item
            for item in pending(
                session, instrument.id, accounts=accounts, today=now.astimezone(IST).date()
            )
            if (item.type, item.ex_date) == (type, ex_date)
        ),
        None,
    )
    stored = f"{ratio_from}:{ratio_to} {type.value} with ex-date {day_text(ex_date)}"
    if found is None:
        raise LedgerRefusedError(
            f"The {stored} is no longer pending for {_name(instrument)}: no account held a "
            "share at the start of its ex-date, or it is entered. It is not entered."
        )
    if found.dispute is not None:
        raise LedgerRefusedError(
            f"The sources disagree on this {type.value}: {found.dispute}. Its terms cannot be "
            "confirmed from the inbox."
        )
    if (found.ratio_from, found.ratio_to) != (ratio_from, ratio_to):
        raise LedgerRefusedError(
            f"The sources now state {found.ratio_from}:{found.ratio_to}, not the {stored} this "
            "reminder holds. It is not entered."
        )
    return add_action(session, instrument, type, ex_date, ratio_from, ratio_to, now=now)


def delete_action(session: Session, action_id: int, *, now: datetime) -> None:
    """Remove an action entered by hand and rebuild the lots without it, on both sides of a
    demerger. Refused when a later sell needed the units it added.
    """
    row = session.get(CorporateAction, action_id)
    if row is None:
        raise NotFoundError(f"No corporate action has the id {action_id}.")
    if row.source is not Source.MANUAL:
        raise LedgerRefusedError(
            f"Corporate action {action_id} came from {row.source.value}, not from an entry by hand."
        )
    before = _state(session, row)

    held = instrument_holdings(session, row.instrument_id)

    def remove() -> None:
        # Lots made by the action, and every lot that descends from one, point at it, in the
        # company that left too. The rebuild that follows makes them again from what is left.
        clear_lots(session, held)
        session.delete(row)

    guarded(session, held, remove)
    audit(
        session,
        action="corporate_action_delete",
        entity_type="corporate_action",
        entity_id=action_id,
        before=before,
        after=None,
        now=now,
    )
