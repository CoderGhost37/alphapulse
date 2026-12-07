"""What the latest CAS statement says about each folio holding, for the fund advice.

The latest statement is the one that runs to the latest day, and of two to the same day the one
imported last, so an older statement imported again cannot speak over a newer one.

A blocked scheme leaves the ledger as an earlier statement or his own entries left it, so its
units may be stale. A holding the latest import blocked, one it confirmed whose units on the
statement's last day have changed since, one with CAS rows it did not list, and one entered by
hand in a folio it covers but does not list (the registrar shows no units of it there) keep their
verdict and every sale withheld until a statement confirms them. A Detailed CAS lists every
scheme with units in each folio it covers, and a folio counts as covered when the statement
lists it at all, even with only an empty scheme, and also when its folio account, matched by
AMC and folio number, was made after the import. A holding entered by hand in a folio no
statement covers is not affected, nor is one entered by hand that held no units on the
statement's last day, such as a fund bought after it. An import recorded before the import
named the holdings it confirmed withholds every holding with CAS rows until the statement is
imported again.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import case, func, select, tuple_
from sqlalchemy.orm import Session

from alphapulse.cas import amcs
from alphapulse.models import Account, CasImport, Scheme, Transaction
from alphapulse.models.enums import AccountKind, Source, TransactionType


class CasState(StrEnum):
    # The lots end at the statement's closing units, and still do.
    RECONCILED = "reconciled"
    # The statement lists the scheme in this folio, and the import blocked it.
    BLOCKED = "blocked"
    # The statement lists a scheme in this folio that could not be named, and blocked it.
    UNNAMED = "unnamed"
    # The statement covers the folio, or the holding has CAS rows, and it does not list the
    # scheme there.
    UNLISTED = "unlisted"
    # The import confirmed the units, and the ledger's units on the statement's last day differ
    # now: a row was changed or deleted since.
    CHANGED = "changed"
    # The import was recorded before it named the holdings it confirmed.
    NOT_RECORDED = "not_recorded"


@dataclass(frozen=True)
class CasCheck:
    state: CasState
    # The last day of the latest statement.
    statement_date: date
    reasons: tuple[str, ...] = ()

    @property
    def reconciled(self) -> bool:
        return self.state is CasState.RECONCILED


@dataclass(frozen=True)
class CasBook:
    statement_date: date | None
    checks: dict[tuple[int, int], CasCheck]
    # The latest statement blocked a scheme, so its sales may be missing from the ledger.
    blocked: bool = False

    def check(self, account_id: int, scheme_id: int) -> CasCheck | None:
        """None for a holding no statement has touched."""
        return self.checks.get((account_id, scheme_id))


def latest_import(session: Session) -> CasImport | None:
    return session.scalars(
        select(CasImport).order_by(CasImport.period_to.desc(), CasImport.id.desc()).limit(1)
    ).first()


def _units_on(
    session: Session, held: list[tuple[int, int]], day: date
) -> dict[tuple[int, int], Decimal]:
    signed = case(
        (
            Transaction.type.in_([TransactionType.SELL, TransactionType.SWITCH_OUT]),
            -Transaction.quantity,
        ),
        else_=Transaction.quantity,
    )
    return {
        (account_id, scheme_id): units
        for account_id, scheme_id, units in session.execute(
            select(Transaction.account_id, Transaction.scheme_id, func.sum(signed))
            .where(
                tuple_(Transaction.account_id, Transaction.scheme_id).in_(held),
                Transaction.trade_date <= day,
            )
            .group_by(Transaction.account_id, Transaction.scheme_id)
        )
    }


def cas_book(session: Session, held: list[tuple[int, int]]) -> CasBook:
    """Each held (account id, scheme id) as the latest CAS statement left it."""
    latest = latest_import(session)
    if latest is None:
        return CasBook(None, {})
    on = latest.period_to
    details = latest.details
    any_blocked = bool(details.get("blocked"))
    if not held:
        return CasBook(on, {}, any_blocked)
    codes = {
        scheme_id: code
        for scheme_id, code in session.execute(
            select(Scheme.id, Scheme.amfi_code).where(
                Scheme.id.in_({scheme_id for _, scheme_id in held})
            )
        )
    }
    by_cas = {
        (account_id, scheme_id)
        for account_id, scheme_id in session.execute(
            select(Transaction.account_id, Transaction.scheme_id)
            .where(Transaction.source == Source.CAS, Transaction.scheme_id.is_not(None))
            .distinct()
        )
    }
    listed = details.get("reconciled")
    if listed is None or any("units" not in item for item in listed):
        stale = CasCheck(CasState.NOT_RECORDED, on)
        return CasBook(on, {key: stale for key in held if key in by_cas}, any_blocked)
    confirmed = {(item["account_id"], item["amfi_code"]): Decimal(item["units"]) for item in listed}
    blocked: dict[tuple[int, int | None], list[str]] = {}
    for item in details.get("blocked", []):
        for account_id in item.get("account_ids", []):
            blocked.setdefault((account_id, item.get("amfi_code")), []).extend(item["reasons"])
    covered = {account_id for account_id, _ in [*confirmed, *blocked]} | set(
        details.get("folios", [])
    )
    numbers = details.get("folio_numbers", [])
    covered |= {
        account.id
        for account in session.scalars(
            select(Account).where(
                Account.id.in_({account_id for account_id, _ in held}),
                Account.kind == AccountKind.FOLIO,
            )
        )
        if any(
            "".join(account.number.split()) == number
            and amcs.same(account.institution, amc) is not False
            for amc, number in numbers
        )
    }
    units = _units_on(session, held, on)
    checks = {}
    for account_id, scheme_id in held:
        key = (account_id, codes[scheme_id])
        if key in blocked:
            state, reasons = CasState.BLOCKED, tuple(blocked[key])
        elif key in confirmed:
            same = units.get((account_id, scheme_id), Decimal(0)) == confirmed[key]
            state, reasons = (CasState.RECONCILED if same else CasState.CHANGED), ()
        elif (account_id, scheme_id) not in by_cas and account_id not in covered:
            continue
        elif (account_id, None) in blocked:
            state, reasons = CasState.UNNAMED, tuple(blocked[account_id, None])
        elif (account_id, scheme_id) not in by_cas and units.get(
            (account_id, scheme_id), Decimal(0)
        ) == Decimal(0):
            # Entered by hand and held no units on the statement's last day, as when bought
            # after it: the registrar showing none agrees with the ledger.
            continue
        else:
            state, reasons = CasState.UNLISTED, ()
        checks[account_id, scheme_id] = CasCheck(state, on, reasons)
    return CasBook(on, checks, any_blocked)
