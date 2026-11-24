"""Whether a holding's open lots agree with what the broker or statement reports.

Shares and ETF units are whole numbers in a demat, so they must match exactly. A CAS prints
fund units to 3 places, so lots may differ from its closing balance by at most 0.001 units,
one step in the last printed place.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from alphapulse.lots.engine import NOT_BLOCKING, Issue, LotBook

SHARE_TOLERANCE = Decimal(0)
FUND_UNIT_TOLERANCE = Decimal("0.001")


@dataclass(frozen=True)
class Reconciliation:
    held: Decimal
    reported: Decimal
    tolerance: Decimal
    issues: tuple[Issue, ...]

    @property
    def difference(self) -> Decimal:
        """Positive when the source reports more units than the lots hold."""
        return self.reported - self.held

    @property
    def reconciled(self) -> bool:
        blocking = any(issue.kind not in NOT_BLOCKING for issue in self.issues)
        return not blocking and abs(self.difference) <= self.tolerance


def reconcile(book: LotBook, reported: Decimal, as_of: date, tolerance: Decimal) -> Reconciliation:
    held = sum(
        (lot.remaining_quantity for lot in book.lots if lot.available_from <= as_of), Decimal(0)
    )
    return Reconciliation(held, reported, tolerance, book.issues)
