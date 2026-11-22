"""A demerger in the lot engine: what it leaves in the holding that demerged and what it
allots in the holding of the company that left. Every figure is made up.
"""

import random
from datetime import date, timedelta
from decimal import Decimal

import pytest
from test_engine import bought, buy, issues, lots, matches, sell
from test_engine_properties import SEEDS, acquisitions, random_ledger

from alphapulse.lots.engine import (
    ActionId,
    Allotment,
    Allotted,
    Demerger,
    Entitlement,
    Event,
    FromAction,
    IssueKind,
    Kept,
    Origin,
    Split,
    replay,
    through_demerger,
)

D = Decimal
EX_DATE = date(2024, 1, 15)


def demerger(id: int = 9, on: date = EX_DATE, ratio: str = "2:1", cost: str = "26.5") -> Demerger:
    held, allotted = ratio.split(":")
    return Demerger(ActionId(id), on, int(held), int(allotted), D(cost))


def kept(action: int, parent: Origin) -> Kept:
    return Kept(ActionId(action), parent)


def allotted(action: int, parent: Origin) -> Allotted:
    return Allotted(ActionId(action), parent)


def entitlement(
    parent: Origin, acquired_on: date, quantity: str, cost: str, fees: str = "0", action: int = 9
) -> Entitlement:
    return Entitlement(ActionId(action), parent, acquired_on, D(quantity), D(cost), D(fees), None)


PARENT: list[Event] = [
    buy(1, date(2021, 3, 10), "10", "1000", fees="10"),
    buy(2, date(2023, 6, 1), "6", "900.01", fees="3"),
    sell(3, date(2023, 8, 1), "4", "600"),
    demerger(),
]
# 26.5% of each lot's unsold cost and fees: of 600 and 6, and of 900.01 and 3. The second
# cost comes to 238.50265, which rounds half to even.
ENTITLED = (
    entitlement(bought(1), date(2021, 3, 10), "3", "159", "1.59"),
    entitlement(bought(2), date(2023, 6, 1), "3", "238.5026", "0.795"),
)


def test_a_demerger_keeps_each_lots_quantity_and_date_and_moves_part_of_its_unsold_cost() -> None:
    book = replay(PARENT)

    assert lots(book) == [
        (bought(1), date(2021, 3, 10), D(10), D(0), D(1000), D(0)),
        (bought(2), date(2023, 6, 1), D(6), D(0), D("900.01"), D(0)),
        (kept(9, bought(1)), date(2021, 3, 10), D(6), D(6), D(441), D(441)),
        (kept(9, bought(2)), date(2023, 6, 1), D(6), D(6), D("661.5074"), D("661.5074")),
    ]
    assert [(lot.fees, lot.available_from) for lot in book.lots[2:]] == [
        (D("4.41"), date(2021, 3, 10)),
        (D("2.205"), date(2023, 6, 1)),
    ]
    assert book.entitlements == ENTITLED
    assert book.issues == ()


def test_no_rupee_appears_or_vanishes_on_any_lot() -> None:
    book = replay(PARENT)
    unsold: dict[Origin, tuple[Decimal, Decimal]] = {
        bought(1): (D(600), D(6)),
        bought(2): (D("900.01"), D(3)),
    }

    for item in book.entitlements:
        (left,) = [lot for lot in book.lots if lot.origin == kept(9, item.lot)]
        assert (left.cost + item.cost, left.fees + item.fees) == unsold[item.lot]


def test_a_sell_after_the_demerger_costs_what_the_lot_kept() -> None:
    book = replay([*PARENT, sell(4, date(2024, 2, 1), "8", "800")])

    assert matches(book)[1:] == [
        (4, kept(9, bought(1)), date(2021, 3, 10), D(6), D(600), D(441)),
        (4, kept(9, bought(2)), date(2023, 6, 1), D(2), D(200), D("220.5025")),
    ]
    assert book.lots[3].remaining_cost == D("441.0049")


def test_allotted_lots_keep_the_parent_lots_date_and_cost_and_exist_from_the_ex_date() -> None:
    book = replay([Allotment(ActionId(9), EX_DATE, ENTITLED)])

    assert lots(book) == [
        (allotted(9, bought(1)), date(2021, 3, 10), D(3), D(3), D(159), D(159)),
        (allotted(9, bought(2)), date(2023, 6, 1), D(3), D(3), D("238.5026"), D("238.5026")),
    ]
    assert [(lot.available_from, lot.fees) for lot in book.lots] == [
        (EX_DATE, D("1.59")),
        (EX_DATE, D("0.795")),
    ]
    assert book.issues == ()


def test_allotted_and_bought_shares_sell_first_in_first_out_by_acquisition_date() -> None:
    book = replay(
        [
            buy(5, date(2022, 5, 5), "2", "300"),
            Allotment(ActionId(9), EX_DATE, ENTITLED),
            buy(6, date(2024, 3, 1), "1", "200"),
            sell(7, date(2024, 4, 1), "7", "1400"),
        ]
    )

    assert matches(book) == [
        (7, allotted(9, bought(1)), date(2021, 3, 10), D(3), D(600), D(159)),
        (7, bought(5), date(2022, 5, 5), D(2), D(400), D(300)),
        (7, allotted(9, bought(2)), date(2023, 6, 1), D(2), D(400), D("159.0017")),
    ]
    assert [lot.remaining_quantity for lot in book.lots] == [D(0), D(0), D(1), D(1)]
    assert book.issues == ()


def test_allotted_shares_cannot_be_sold_before_the_ex_date() -> None:
    allotment = Allotment(ActionId(9), EX_DATE, ENTITLED)
    early = replay([allotment, sell(1, EX_DATE - timedelta(days=1), "1", "100")])
    on_the_day = replay([allotment, sell(1, EX_DATE, "1", "100")])

    assert (early.matches, issues(early)) == ((), [(IssueKind.OVERSELL, 1)])
    assert [lot.remaining_quantity for lot in early.lots] == [D(3), D(3)]
    assert matches(on_the_day) == [
        (1, allotted(9, bought(1)), date(2021, 3, 10), D(1), D(100), D(53))
    ]
    assert on_the_day.issues == ()


def test_an_entitlement_keeps_its_fraction_and_the_cash_for_it_is_a_sell_of_the_fraction() -> None:
    parent = replay(
        [
            buy(1, date(2023, 1, 10), "3", "300"),
            buy(2, date(2023, 1, 11), "2", "200"),
            demerger(ratio="2:1", cost="40"),
        ]
    )

    assert parent.entitlements == (
        entitlement(bought(1), date(2023, 1, 10), "1.5", "120"),
        entitlement(bought(2), date(2023, 1, 11), "1", "80"),
    )

    child = replay(
        [
            Allotment(ActionId(9), EX_DATE, parent.entitlements),
            sell(4, date(2024, 2, 20), "0.5", "55"),
        ]
    )

    assert matches(child) == [
        (4, allotted(9, bought(1)), date(2023, 1, 10), D("0.5"), D(55), D(40))
    ]
    assert sum(lot.remaining_quantity for lot in child.lots) == D(2)
    assert sum(lot.remaining_cost for lot in child.lots) == D(160)


def test_an_entitlement_of_thirds_is_shared_to_the_millionth() -> None:
    book = replay(
        [
            buy(1, date(2023, 1, 10), "5", "500"),
            buy(2, date(2023, 1, 11), "5", "500"),
            demerger(ratio="3:1", cost="10"),
        ]
    )

    assert [item.quantity for item in book.entitlements] == [D("1.666667"), D("1.666666")]


def test_an_allotted_lot_that_is_later_split_stays_through_the_demerger() -> None:
    book = replay(
        [
            Allotment(ActionId(9), EX_DATE, ENTITLED[:1]),
            Split(ActionId(4), date(2024, 6, 3), ratio_from=1, ratio_to=2),
        ]
    )
    successor = book.lots[1]

    assert successor.origin == FromAction(ActionId(4), allotted(9, bought(1)))
    assert (successor.acquired_on, successor.available_from, successor.original_quantity) == (
        date(2021, 3, 10),
        EX_DATE,
        D(6),
    )
    assert through_demerger(successor.origin)
    assert through_demerger(kept(9, bought(1)))
    assert not through_demerger(FromAction(ActionId(4), bought(1)))


def test_on_one_date_allotted_shares_come_before_the_holdings_own_action() -> None:
    events: list[Event] = [
        Split(ActionId(4), EX_DATE, ratio_from=1, ratio_to=2),
        Allotment(ActionId(9), EX_DATE, ENTITLED[:1]),
    ]
    book = replay(events)

    assert [lot.remaining_quantity for lot in book.lots] == [D(0), D(6)]
    assert replay(reversed(events)) == book


def test_a_demerger_with_nothing_held_is_reported_and_allots_nothing() -> None:
    book = replay(
        [
            buy(1, date(2023, 1, 10), "4", "400"),
            sell(2, date(2023, 2, 1), "4", "500"),
            demerger(),
        ]
    )

    assert issues(book) == [(IssueKind.ACTION_ON_EMPTY_POSITION, 9)]
    assert book.entitlements == ()


def test_a_demerger_that_would_allot_a_lot_nothing_is_reported_and_not_applied() -> None:
    book = replay([buy(1, date(2023, 1, 10), "0.000001", "1"), demerger(ratio="2:1")])

    assert issues(book) == [(IssueKind.INVALID_EVENT, 9)]
    assert lots(book) == [(bought(1), date(2023, 1, 10), D("0.000001"), D("0.000001"), D(1), D(1))]
    assert book.entitlements == ()


@pytest.mark.parametrize("cost", ["0", "100", "-5", "12.34567", "NaN"])
def test_a_cost_share_that_is_not_a_part_of_the_cost_is_invalid(cost: str) -> None:
    book = replay([buy(1, date(2023, 1, 10), "4", "400"), demerger(cost=cost)])

    assert issues(book) == [(IssueKind.INVALID_EVENT, 9)]
    assert book.lots[0].remaining_cost == D(400)


@pytest.mark.parametrize(
    "entitlements",
    [
        (),
        (ENTITLED[0], ENTITLED[0]),
        (entitlement(bought(1), date(2021, 3, 10), "3", "159", action=8),),
        (entitlement(bought(1), date(2021, 3, 10), "0", "159"),),
        (entitlement(bought(1), date(2021, 3, 10), "3", "159.00001"),),
        (entitlement(bought(1), EX_DATE + timedelta(days=1), "3", "159"),),
    ],
)
def test_an_allotment_that_does_not_hold_together_is_invalid_and_makes_no_lot(
    entitlements: tuple[Entitlement, ...],
) -> None:
    book = replay([Allotment(ActionId(9), EX_DATE, entitlements)])

    assert issues(book) == [(IssueKind.INVALID_EVENT, 9)]
    assert book.lots == ()


def test_an_allotment_from_a_ledger_that_does_not_add_up_says_so() -> None:
    book = replay([Allotment(ActionId(9), EX_DATE, ENTITLED, unsettled="a sell has no lot")])

    assert [(issue.kind, issue.message) for issue in book.issues] == [
        (IssueKind.UNSETTLED_ALLOTMENT, "a sell has no lot")
    ]
    assert len(book.lots) == 2


def test_a_transaction_an_action_and_an_allotment_may_share_an_id() -> None:
    book = replay(
        [
            buy(9, date(2023, 1, 10), "4", "400"),
            Allotment(ActionId(9), EX_DATE, ENTITLED[:1]),
            Split(ActionId(9), date(2024, 6, 3), ratio_from=1, ratio_to=2),
        ]
    )

    assert book.issues == ()


@pytest.mark.parametrize("seed", SEEDS)
def test_cost_is_conserved_across_both_holdings_of_a_random_ledger(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311
    events = random_ledger(seed, actions=True, whole=rng.random() < 0.5)
    days = sorted({event.on for event in acquisitions(events)})
    action = Demerger(
        ActionId(1),
        rng.choice(days) + timedelta(days=1),
        ratio_from=rng.choice([1, 2, 3, 7]),
        ratio_to=rng.choice([1, 2, 5]),
        cost_percent=D(rng.randrange(1, 1_000_000)) / 10_000,
    )
    book = replay([*events, action])
    assert {issue.kind for issue in book.issues} <= {IssueKind.ACTION_ON_EMPTY_POSITION}

    bought_cost = sum(event.amount for event in acquisitions(events))
    bought_fees = sum(event.fees for event in acquisitions(events))
    moved_cost = sum(item.cost for item in book.entitlements)
    moved_fees = sum(item.fees for item in book.entitlements)
    assert (
        sum(match.cost for match in book.matches)
        + sum(lot.remaining_cost for lot in book.lots)
        + moved_cost
        == bought_cost
    )
    assert (
        sum(match.acquisition_fees for match in book.matches)
        + sum(lot.remaining_fees for lot in book.lots)
        + moved_fees
        == bought_fees
    )
    for item in book.entitlements:
        (before,) = [lot for lot in book.lots if lot.origin == item.lot]
        (after,) = [lot for lot in book.lots if lot.origin == Kept(action.id, item.lot)]
        sold = [match for match in book.matches if match.lot == item.lot]
        assert after.cost + item.cost == before.cost - sum(match.cost for match in sold)
        assert (after.acquired_on, after.original_quantity) == (
            before.acquired_on,
            before.original_quantity - sum(match.quantity for match in sold),
        )

    if book.entitlements:
        child = replay([Allotment(action.id, action.ex_date, book.entitlements)])
        assert child.issues == ()
        assert sum(lot.cost for lot in child.lots) == moved_cost
        assert sum(lot.fees for lot in child.lots) == moved_fees
        assert [lot.acquired_on for lot in child.lots] == [
            item.acquired_on for item in book.entitlements
        ]
