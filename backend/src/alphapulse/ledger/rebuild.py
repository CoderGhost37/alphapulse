"""Rebuilding a holding's lots after a change, and refusing the change when its ledger would no
longer add up.

A change is refused when the rebuild finds an issue the holding did not have before: a sell
beyond what the lots hold on its date, an invalid or duplicate event. A corporate action on a
holding with nothing held on its ex-date, such as a split after every unit was sold, is not a
reason to refuse: it is instrument-wide, and another account may hold the instrument.

A demerger ties holdings together: the shares it allots are worked out from the lots of the
holding that demerged. So a change to a holding also rebuilds, after it, every holding allotted
shares from it, and is refused for an issue it adds to any of them.
"""

from collections.abc import Callable, Iterable
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.ledger.errors import LedgerRefusedError
from alphapulse.lots.engine import (
    NOT_BLOCKING,
    Acquisition,
    Allotment,
    Bonus,
    Demerger,
    Disposal,
    Event,
    Issue,
    IssueKind,
    LotBook,
    Reversal,
    Split,
)
from alphapulse.lots.store import (
    Holding,
    InstrumentHolding,
    SchemeHolding,
    holdings,
    read_book,
    rebuild_lots,
    with_dependents,
)
from alphapulse.models import SchemeTaxClassification, Transaction

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def day_text(day: date) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]} {day.year}"


def lock_months(session: Session, holding: Holding) -> int | None:
    """The scheme's lock-in, such as ELSS's 36 months, from its tax class. Shares have none."""
    if isinstance(holding, InstrumentHolding):
        return None
    return session.scalar(
        select(SchemeTaxClassification.lock_in_months).where(
            SchemeTaxClassification.scheme_id == holding.scheme_id
        )
    )


def holding_of(row: Transaction) -> Holding:
    if row.instrument_id is not None:
        return InstrumentHolding(row.account_id, row.instrument_id)
    if row.scheme_id is not None:
        return SchemeHolding(row.account_id, row.scheme_id)
    raise ValueError(f"transaction {row.id} names no instrument or scheme")


def book_of(session: Session, holding: Holding, extra: Iterable[Event] = ()) -> LotBook:
    return read_book(session, holding, lock_months=lock_months(session, holding), extra=extra)


def instrument_holdings(session: Session, instrument_id: int) -> list[Holding]:
    """Every account's holding of the instrument: the accounts with a transaction in it or
    with shares of it allotted in a demerger.
    """
    return [
        holding
        for holding in holdings(session)
        if isinstance(holding, InstrumentHolding) and holding.instrument_id == instrument_id
    ]


def rebuild_with_dependents(session: Session, holding: Holding) -> LotBook:
    """Rebuild the holding's lots, then those of every holding allotted shares from it."""
    books = {
        each: rebuild_lots(session, each, lock_months=lock_months(session, each))
        for each in with_dependents(session, [holding])
    }
    return books[holding]


def guarded(
    session: Session,
    holdings: Iterable[Holding],
    change: Callable[[], None],
    *,
    adding: Transaction | None = None,
) -> None:
    """Make `change`, then rebuild the lots of each holding and of every holding allotted
    shares from it. Refuses when one of them has a blocking issue it did not have before. The
    caller rolls back on a refusal, so a refusal names the transaction being added as "this"
    rather than by an id that will not exist.
    """
    wanted = with_dependents(session, holdings)
    before = {holding: _issue_keys(book_of(session, holding)) for holding in wanted}
    change()
    session.flush()
    problems: list[str] = []
    # The change may be a demerger, which sets the order the holdings are rebuilt in.
    for holding in with_dependents(session, wanted):
        book = rebuild_lots(session, holding, lock_months=lock_months(session, holding))
        new = [issue for issue in book.issues if _key(issue) not in before.get(holding, set())]
        this = None if adding is None else adding.id
        problems += [describe(issue, book, this) for issue in new if issue.kind not in NOT_BLOCKING]
    if problems:
        raise LedgerRefusedError(" ".join(problems))


def _issue_keys(book: LotBook) -> set[tuple[IssueKind, str, int]]:
    return {_key(issue) for issue in book.issues}


def _key(issue: Issue) -> tuple[IssueKind, str, int]:
    return (issue.kind, type(issue.event).__name__, issue.event.id)


def describe(issue: Issue, book: LotBook, this: int | None = None) -> str:
    """The issue in words, for a refusal or a holding's note. `this` is the transaction a
    refused change was adding.
    """
    event = issue.event
    match event:
        case Disposal() if issue.kind is IssueKind.OVERSELL:
            held = sum(
                (match.quantity for match in book.matches if match.sale == event.id), Decimal(0)
            )
            which = (
                f"This sell of {_units(event.quantity)} on {day_text(event.on)}"
                if event.id == this
                else f"The sell of {_units(event.quantity)} on {day_text(event.on)} (transaction "
                f"{event.id})"
            )
            return (
                f"{which} would sell {_units(event.quantity - held)} more than the lots hold "
                f"that day, {_units(held)}."
            )
        case Split() | Bonus() | Demerger() if issue.kind is IssueKind.ACTION_ON_EMPTY_POSITION:
            name = {Split: "split", Bonus: "bonus", Demerger: "demerger"}[type(event)]
            return (
                f"The {event.ratio_from}:{event.ratio_to} {name} with ex-date "
                f"{day_text(event.ex_date)} finds nothing held that day, so it changes no lot."
            )
        case Acquisition() | Disposal() | Reversal():
            return f"Transaction {event.id} on {day_text(event.on)}: {issue.message}."
        case Split() | Bonus() | Demerger():
            return f"Corporate action {event.id} on {day_text(event.ex_date)}: {issue.message}."
        case Allotment():
            return (
                f"The shares allotted in the demerger with ex-date {day_text(event.ex_date)} "
                f"(corporate action {event.id}): {issue.message}."
            )


def _units(quantity: Decimal) -> str:
    text = f"{quantity.normalize():f}"
    return f"{text} unit" if text == "1" else f"{text} units"
