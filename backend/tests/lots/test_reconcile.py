from datetime import date
from decimal import Decimal

from alphapulse.lots.engine import (
    Acquisition,
    ActionId,
    Bonus,
    Disposal,
    IssueKind,
    TransactionId,
    replay,
)
from alphapulse.lots.reconcile import FUND_UNIT_TOLERANCE, SHARE_TOLERANCE, reconcile

D = Decimal
AS_OF = date(2024, 6, 1)


def shares() -> list[Acquisition | Disposal]:
    return [
        Acquisition(TransactionId(1), date(2024, 1, 10), D(10), D(1000)),
        Acquisition(TransactionId(2), date(2024, 2, 10), D(5), D(600)),
        Disposal(TransactionId(3), date(2024, 3, 1), D(3), D(390)),
    ]


def test_shares_must_match_exactly() -> None:
    book = replay(shares())

    matched = reconcile(book, D(12), AS_OF, SHARE_TOLERANCE)
    assert matched.reconciled
    assert matched.held == D(12)

    short = reconcile(book, D(13), AS_OF, SHARE_TOLERANCE)
    assert not short.reconciled
    assert short.difference == D(1)


def test_fund_units_may_differ_by_one_thousandth() -> None:
    book = replay([Acquisition(TransactionId(1), date(2024, 1, 5), D("100.123"), D(5000))])

    assert reconcile(book, D("100.124"), AS_OF, FUND_UNIT_TOLERANCE).reconciled
    assert reconcile(book, D("100.122"), AS_OF, FUND_UNIT_TOLERANCE).reconciled
    off = reconcile(book, D("100.125"), AS_OF, FUND_UNIT_TOLERANCE)
    assert not off.reconciled
    assert off.difference == D("0.002")


def test_any_issue_leaves_the_holding_unreconciled() -> None:
    book = replay(
        [
            Acquisition(TransactionId(1), date(2024, 1, 10), D(10), D(1000)),
            Disposal(TransactionId(2), date(2024, 2, 1), D(12), D(1200)),
            Acquisition(TransactionId(3), date(2024, 3, 1), D(2), D(250)),
        ]
    )

    result = reconcile(book, D(2), AS_OF, SHARE_TOLERANCE)
    assert result.difference == 0
    assert not result.reconciled
    assert [issue.kind for issue in result.issues] == [IssueKind.OVERSELL]


def test_bonus_units_count_from_their_allotment_date() -> None:
    book = replay(
        [
            Acquisition(TransactionId(1), date(2024, 1, 10), D(10), D(1000)),
            Bonus(ActionId(2), date(2024, 5, 10), date(2024, 5, 13), ratio_from=1, ratio_to=1),
        ]
    )

    assert reconcile(book, D(10), date(2024, 5, 12), SHARE_TOLERANCE).reconciled
    assert reconcile(book, D(20), date(2024, 5, 13), SHARE_TOLERANCE).reconciled
