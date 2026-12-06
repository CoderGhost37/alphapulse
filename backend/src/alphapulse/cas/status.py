"""What the latest CAS import says about each folio holding, for the fund advice.

A blocked scheme leaves the ledger as an earlier statement or his own entries left it, so its
units may be stale. A holding with CAS rows that the latest import did not reconcile, and one the
latest import blocked, keeps its verdict and every sale withheld until a statement reconciles it.
A holding entered by hand that no statement has touched is not affected.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.models import CasImport, Scheme, Transaction
from alphapulse.models.enums import Source


class CasState(StrEnum):
    # The lots end at the statement's closing units.
    RECONCILED = "reconciled"
    # The statement lists the scheme in this folio, and the import blocked it.
    BLOCKED = "blocked"
    # The statement lists a scheme in this folio that could not be named, and blocked it.
    UNNAMED = "unnamed"
    # The holding has CAS rows and the statement does not list it.
    UNLISTED = "unlisted"


@dataclass(frozen=True)
class CasCheck:
    state: CasState
    # The last day of the statement the latest import read.
    statement_date: date
    reasons: tuple[str, ...] = ()

    @property
    def reconciled(self) -> bool:
        return self.state is CasState.RECONCILED


@dataclass(frozen=True)
class CasBook:
    statement_date: date | None
    checks: dict[tuple[int, int], CasCheck]

    def check(self, account_id: int, scheme_id: int) -> CasCheck | None:
        """None for a holding no statement has touched."""
        return self.checks.get((account_id, scheme_id))


def cas_book(session: Session, held: list[tuple[int, int]]) -> CasBook:
    """Each held (account id, scheme id) as the latest CAS import left it."""
    latest = session.scalars(select(CasImport).order_by(CasImport.id.desc()).limit(1)).first()
    if latest is None or not held:
        return CasBook(latest.period_to if latest is not None else None, {})
    on = latest.period_to
    details = latest.details
    codes = {
        scheme_id: code
        for scheme_id, code in session.execute(
            select(Scheme.id, Scheme.amfi_code).where(
                Scheme.id.in_({scheme_id for _, scheme_id in held})
            )
        )
    }
    reconciled = {(item["account_id"], item["amfi_code"]) for item in details.get("reconciled", [])}
    blocked: dict[tuple[int, int | None], list[str]] = {}
    for item in details.get("blocked", []):
        for account_id in item.get("account_ids", []):
            blocked.setdefault((account_id, item.get("amfi_code")), []).extend(item["reasons"])
    by_cas = {
        (account_id, scheme_id)
        for account_id, scheme_id in session.execute(
            select(Transaction.account_id, Transaction.scheme_id)
            .where(Transaction.source == Source.CAS, Transaction.scheme_id.is_not(None))
            .distinct()
        )
    }
    checks = {}
    for account_id, scheme_id in held:
        code = codes[scheme_id]
        if (account_id, code) in reconciled:
            checks[account_id, scheme_id] = CasCheck(CasState.RECONCILED, on)
        elif (account_id, code) in blocked:
            reasons = tuple(blocked[account_id, code])
            checks[account_id, scheme_id] = CasCheck(CasState.BLOCKED, on, reasons)
        elif (account_id, scheme_id) not in by_cas:
            continue
        elif (account_id, None) in blocked:
            reasons = tuple(blocked[account_id, None])
            checks[account_id, scheme_id] = CasCheck(CasState.UNNAMED, on, reasons)
        else:
            checks[account_id, scheme_id] = CasCheck(CasState.UNLISTED, on)
    return CasBook(on, checks)
