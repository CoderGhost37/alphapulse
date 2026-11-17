from datetime import UTC, date, datetime
from decimal import Decimal

from alphapulse.lots.engine import (
    Acquisition,
    ActionId,
    Bonus,
    Disposal,
    Event,
    FromAction,
    FromTransaction,
    IssueKind,
    LotBook,
    Origin,
    Reversal,
    Split,
    TransactionId,
    replay,
)
from alphapulse.lots.periods import ELSS_LOCK_MONTHS

D = Decimal


def buy(
    id: int, on: date, quantity: str, amount: str, fees: str = "0", at: datetime | None = None
) -> Acquisition:
    return Acquisition(TransactionId(id), on, D(quantity), D(amount), D(fees), at)


def sell(
    id: int, on: date, quantity: str, amount: str, fees: str = "0", at: datetime | None = None
) -> Disposal:
    return Disposal(TransactionId(id), on, D(quantity), D(amount), D(fees), at)


def bought(id: int) -> FromTransaction:
    return FromTransaction(TransactionId(id))


def acted(action: int, parent: Origin) -> FromAction:
    return FromAction(ActionId(action), parent)


LotRow = tuple[Origin, date, Decimal, Decimal, Decimal, Decimal]
MatchRow = tuple[int, Origin, date, Decimal, Decimal, Decimal]


def lots(book: LotBook) -> list[LotRow]:
    """Origin, acquired on, original and remaining quantity, cost and remaining cost."""
    return [
        (
            lot.origin,
            lot.acquired_on,
            lot.original_quantity,
            lot.remaining_quantity,
            lot.cost,
            lot.remaining_cost,
        )
        for lot in book.lots
    ]


def matches(book: LotBook) -> list[MatchRow]:
    """Sale, lot, acquired on, quantity, proceeds and cost."""
    return [
        (match.sale, match.lot, match.acquired_on, match.quantity, match.proceeds, match.cost)
        for match in book.matches
    ]


def issues(book: LotBook) -> list[tuple[IssueKind, int]]:
    return [(issue.kind, issue.event.id) for issue in book.issues]


def test_partial_sells_take_the_oldest_lot_first_and_share_every_amount() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "10", "1000", fees="10"),
            buy(2, date(2024, 2, 10), "10", "1200", fees="12"),
            sell(3, date(2024, 3, 1), "15", "1950", fees="15"),
            sell(4, date(2024, 4, 1), "3", "405", fees="3"),
        ]
    )

    assert [
        (m.sale, m.lot, m.quantity, m.proceeds, m.sale_fees, m.cost, m.acquisition_fees)
        for m in book.matches
    ] == [
        (3, bought(1), D(10), D(1300), D(10), D(1000), D(10)),
        (3, bought(2), D(5), D(650), D(5), D(600), D(6)),
        (4, bought(2), D(3), D(405), D(3), D(360), D("3.6")),
    ]
    assert lots(book) == [
        (bought(1), date(2024, 1, 10), D(10), D(0), D(1000), D(0)),
        (bought(2), date(2024, 2, 10), D(10), D(2), D(1200), D(240)),
    ]
    assert book.lots[1].remaining_fees == D("2.4")
    assert book.lots[1].unit_cost == D(120)
    assert book.matches[0].sold_on == date(2024, 3, 1)
    assert book.issues == ()


def test_a_sell_that_exactly_empties_a_lot_leaves_the_next_lot_untouched() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "5", "500"),
            buy(2, date(2024, 1, 11), "5", "600"),
            sell(3, date(2024, 2, 1), "5", "700"),
        ]
    )

    assert matches(book) == [(3, bought(1), date(2024, 1, 10), D(5), D(700), D(500))]
    assert lots(book)[1] == (bought(2), date(2024, 1, 11), D(5), D(5), D(600), D(600))


def test_rounding_remainder_lands_on_the_match_that_crosses_it() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "3", "100"),
            sell(2, date(2024, 2, 1), "1", "40"),
            sell(3, date(2024, 2, 2), "1", "40"),
            sell(4, date(2024, 2, 3), "1", "40"),
        ]
    )

    assert [m.cost for m in book.matches] == [D("33.3333"), D("33.3334"), D("33.3333")]
    assert book.lots[0].remaining_cost == D(0)
    assert book.lots[0].unit_cost == D("33.33333333")


def test_sip_redemption_spans_several_instalments() -> None:
    instalments = [
        buy(
            100 + month,
            date(2023 + month // 12, month % 12 + 1, 5),
            "100" if month % 2 == 0 else "125",
            "5000",
        )
        for month in range(24)
    ]
    book = replay([*instalments, sell(200, date(2025, 2, 10), "560", "35000")])

    assert matches(book) == [
        (200, bought(100), date(2023, 1, 5), D(100), D(6250), D(5000)),
        (200, bought(101), date(2023, 2, 5), D(125), D("7812.5"), D(5000)),
        (200, bought(102), date(2023, 3, 5), D(100), D(6250), D(5000)),
        (200, bought(103), date(2023, 4, 5), D(125), D("7812.5"), D(5000)),
        (200, bought(104), date(2023, 5, 5), D(100), D(6250), D(5000)),
        (200, bought(105), date(2023, 6, 5), D(10), D(625), D(400)),
    ]
    assert lots(book)[5] == (bought(105), date(2023, 6, 5), D(125), D(115), D(5000), D(4600))
    assert sum(lot.remaining_quantity for lot in book.lots) == D(2140)
    assert all(lot.remaining_quantity == lot.original_quantity for lot in book.lots[6:])


def test_elss_lots_lock_for_three_years_from_each_instalment() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 31), "10.123", "500"),
            buy(2, date(2024, 2, 29), "9.876", "500"),
            buy(3, date(2024, 3, 15), "0.412", "21.36"),
        ],
        lock_months=ELSS_LOCK_MONTHS,
    )

    assert [lot.locked_until for lot in book.lots] == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 15),
    ]
    assert replay([buy(1, date(2024, 1, 31), "1", "1")]).lots[0].locked_until is None


def test_split_keeps_acquisition_date_and_cost_then_sells_from_the_successor() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "10", "1000", fees="10"),
            buy(2, date(2024, 3, 10), "5", "600", fees="5"),
            sell(3, date(2024, 4, 1), "4", "520", fees="4"),
            Split(ActionId(9), date(2024, 6, 1), ratio_from=1, ratio_to=2),
            sell(4, date(2024, 7, 1), "15", "1050", fees="15"),
        ]
    )

    assert lots(book) == [
        (bought(1), date(2024, 1, 10), D(10), D(0), D(1000), D(0)),
        (bought(2), date(2024, 3, 10), D(5), D(0), D(600), D(0)),
        (acted(9, bought(1)), date(2024, 1, 10), D(12), D(0), D(600), D(0)),
        (acted(9, bought(2)), date(2024, 3, 10), D(10), D(7), D(600), D(420)),
    ]
    assert [
        (m.sale, m.lot, m.acquired_on, m.quantity, m.proceeds, m.sale_fees, m.cost)
        for m in book.matches
    ] == [
        (3, bought(1), date(2024, 1, 10), D(4), D(520), D(4), D(400)),
        (4, acted(9, bought(1)), date(2024, 1, 10), D(12), D(840), D(12), D(600)),
        (4, acted(9, bought(2)), date(2024, 3, 10), D(3), D(210), D(3), D(180)),
    ]
    assert [m.acquisition_fees for m in book.matches] == [D(4), D(6), D("1.5")]
    assert book.lots[3].remaining_fees == D("3.5")


def test_bonus_lots_cost_nothing_and_sell_last_by_allotment_date() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "10", "1000"),
            buy(2, date(2024, 5, 2), "5", "600"),
            Bonus(ActionId(9), date(2024, 5, 10), date(2024, 5, 13), ratio_from=1, ratio_to=1),
            buy(3, date(2024, 5, 11), "2", "250"),
            sell(4, date(2024, 5, 12), "17", "1700"),
            sell(5, date(2024, 6, 1), "12", "1200"),
        ]
    )

    assert lots(book) == [
        (bought(1), date(2024, 1, 10), D(10), D(0), D(1000), D(0)),
        (bought(2), date(2024, 5, 2), D(5), D(0), D(600), D(0)),
        (acted(9, bought(1)), date(2024, 5, 13), D(10), D(0), D(0), D(0)),
        (acted(9, bought(2)), date(2024, 5, 13), D(5), D(3), D(0), D(0)),
        (bought(3), date(2024, 5, 11), D(2), D(0), D(250), D(0)),
    ]
    assert matches(book) == [
        (4, bought(1), date(2024, 1, 10), D(10), D(1000), D(1000)),
        (4, bought(2), date(2024, 5, 2), D(5), D(500), D(600)),
        (4, bought(3), date(2024, 5, 11), D(2), D(200), D(250)),
        (5, acted(9, bought(1)), date(2024, 5, 13), D(10), D(1000), D(0)),
        (5, acted(9, bought(2)), date(2024, 5, 13), D(2), D(200), D(0)),
    ]
    assert book.issues == ()


def test_bonus_units_cannot_be_sold_before_allotment() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "10", "1000"),
            Bonus(ActionId(9), date(2024, 5, 10), date(2024, 5, 13), ratio_from=1, ratio_to=1),
            sell(2, date(2024, 5, 12), "11", "1100"),
        ]
    )

    assert [m.quantity for m in book.matches] == [D(10)]
    assert issues(book) == [(IssueKind.OVERSELL, 2)]


def test_switch_out_proceeds_become_the_switch_in_cost() -> None:
    switched_from = replay(
        [
            buy(1, date(2023, 4, 3), "200", "10000"),
            sell(2, date(2024, 6, 14), "200", "13000"),
        ]
    )
    switched_to = replay([buy(3, date(2024, 6, 14), "650", "13000")])

    assert matches(switched_from) == [
        (2, bought(1), date(2023, 4, 3), D(200), D(13000), D(10000)),
    ]
    assert lots(switched_to) == [
        (bought(3), date(2024, 6, 14), D(650), D(650), D(13000), D(13000)),
    ]


def test_a_reversal_cancels_the_rejected_purchase() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 5), "100", "5000"),
            buy(2, date(2024, 2, 5), "100", "5000"),
            Reversal(TransactionId(3), date(2024, 2, 9), TransactionId(2), D(100)),
            buy(4, date(2024, 3, 5), "80", "5000"),
            sell(5, date(2024, 4, 1), "150", "9000"),
        ]
    )

    assert [lot.origin for lot in book.lots] == [bought(1), bought(4)]
    assert matches(book) == [
        (5, bought(1), date(2024, 1, 5), D(100), D(6000), D(5000)),
        (5, bought(4), date(2024, 3, 5), D(50), D(3000), D(3125)),
    ]
    assert book.issues == ()


def test_a_reversal_that_does_not_fit_its_target_is_reported_and_ignored() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 5), "100", "5000"),
            Reversal(TransactionId(2), date(2024, 1, 9), TransactionId(1), D(90)),
            Reversal(TransactionId(3), date(2024, 1, 4), TransactionId(1), D(100)),
            Reversal(TransactionId(4), date(2024, 1, 9), TransactionId(77), D(100)),
        ]
    )

    assert [lot.origin for lot in book.lots] == [bought(1)]
    assert sorted(issues(book)) == [
        (IssueKind.UNMATCHED_REVERSAL, 2),
        (IssueKind.UNMATCHED_REVERSAL, 3),
        (IssueKind.UNMATCHED_REVERSAL, 4),
    ]


def test_an_oversell_matches_what_is_held_and_names_the_shortfall() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "10", "1000"),
            sell(2, date(2024, 2, 1), "15", "1500"),
        ]
    )

    assert matches(book) == [(2, bought(1), date(2024, 1, 10), D(10), D(1000), D(1000))]
    assert [lot.origin for lot in book.lots] == [bought(1)]
    assert issues(book) == [(IssueKind.OVERSELL, 2)]
    assert "5 units have no lot" in book.issues[0].message


def test_a_sell_before_any_buy_invents_no_lot() -> None:
    book = replay(
        [
            sell(1, date(2024, 1, 1), "5", "500"),
            buy(2, date(2024, 2, 1), "5", "450"),
        ]
    )

    assert book.matches == ()
    assert lots(book) == [(bought(2), date(2024, 2, 1), D(5), D(5), D(450), D(450))]
    assert issues(book) == [(IssueKind.OVERSELL, 1)]


def test_invalid_events_are_reported_and_skipped() -> None:
    day = date(2024, 1, 10)
    book = replay(
        [
            buy(1, day, "0", "0"),
            buy(2, day, "-3", "300"),
            buy(3, day, "1", "-100"),
            buy(4, day, "1", "100", fees="-1"),
            buy(5, day, "1", "100.00001"),
            buy(6, day, "1.0000001", "100"),
            buy(7, day, "NaN", "100"),
            buy(8, day, "4", "400"),
            sell(9, day, "0", "0"),
            Split(ActionId(10), date(2024, 2, 1), ratio_from=0, ratio_to=2),
            Bonus(ActionId(11), date(2024, 2, 1), date(2024, 1, 31), ratio_from=1, ratio_to=1),
            Reversal(TransactionId(12), day, TransactionId(8), D(0)),
        ]
    )

    assert [lot.origin for lot in book.lots] == [bought(8)]
    assert book.lots[0].remaining_quantity == D(4)
    assert issues(book) == [
        (IssueKind.INVALID_EVENT, id) for id in (1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12)
    ]


def test_a_duplicate_id_is_reported_and_only_the_first_counts() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "4", "400"),
            buy(1, date(2024, 1, 11), "6", "700"),
            Split(ActionId(1), date(2024, 2, 1), ratio_from=1, ratio_to=2),
        ]
    )

    assert issues(book) == [(IssueKind.DUPLICATE_EVENT, 1)]
    assert book.lots[0].original_quantity == D(4)
    assert book.lots[1].original_quantity == D(8)


def test_a_corporate_action_on_an_empty_position_is_reported() -> None:
    book = replay(
        [
            Split(ActionId(1), date(2024, 1, 1), ratio_from=1, ratio_to=2),
            buy(2, date(2024, 1, 10), "4", "400"),
            sell(3, date(2024, 2, 1), "4", "500"),
            Bonus(ActionId(4), date(2024, 3, 1), date(2024, 3, 2), ratio_from=1, ratio_to=1),
        ]
    )

    assert issues(book) == [
        (IssueKind.ACTION_ON_EMPTY_POSITION, 1),
        (IssueKind.ACTION_ON_EMPTY_POSITION, 4),
    ]
    assert [lot.origin for lot in book.lots] == [bought(2)]


def test_a_split_that_would_empty_a_lot_is_reported_and_not_applied() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "0.000001", "1"),
            Split(ActionId(2), date(2024, 2, 1), ratio_from=2, ratio_to=1),
        ]
    )

    assert issues(book) == [(IssueKind.INVALID_EVENT, 2)]
    assert lots(book) == [(bought(1), date(2024, 1, 10), D("0.000001"), D("0.000001"), D(1), D(1))]


def test_a_consolidation_rounds_to_millionths_by_largest_remainder() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "1", "100"),
            buy(2, date(2024, 1, 11), "1", "110"),
            buy(3, date(2024, 1, 12), "1", "120"),
            Split(ActionId(9), date(2024, 2, 1), ratio_from=3, ratio_to=1),
        ]
    )

    assert [(lot.origin, lot.remaining_quantity, lot.cost) for lot in book.lots[3:]] == [
        (acted(9, bought(1)), D("0.333334"), D(100)),
        (acted(9, bought(2)), D("0.333333"), D(110)),
        (acted(9, bought(3)), D("0.333333"), D(120)),
    ]


def test_a_bonus_on_an_odd_holding_keeps_the_exact_fraction() -> None:
    book = replay(
        [
            buy(1, date(2024, 1, 10), "3", "300"),
            buy(2, date(2024, 1, 11), "2", "200"),
            Bonus(ActionId(9), date(2024, 2, 1), date(2024, 2, 2), ratio_from=2, ratio_to=1),
        ]
    )

    assert [(lot.origin, lot.original_quantity) for lot in book.lots[2:]] == [
        (acted(9, bought(1)), D("1.5")),
        (acted(9, bought(2)), D(1)),
    ]


def test_same_day_corporate_action_then_buys_then_sells() -> None:
    day = date(2024, 3, 1)
    events: list[Event] = [
        sell(5, day, "3", "390"),
        buy(4, day, "3", "360"),
        Split(ActionId(1), day, ratio_from=1, ratio_to=2),
        buy(2, date(2024, 2, 1), "1", "200"),
    ]
    book = replay(events)

    assert book.issues == ()
    assert matches(book) == [
        (5, acted(1, bought(2)), date(2024, 2, 1), D(2), D(260), D(200)),
        (5, bought(4), day, D(1), D(130), D(120)),
    ]
    assert replay(reversed(events)) == book


def test_same_day_buys_sell_in_execution_order_then_by_id() -> None:
    day = date(2024, 3, 1)
    book = replay(
        [
            buy(1, day, "1", "100"),
            buy(2, day, "1", "200", at=datetime(2024, 3, 1, 5, 0, tzinfo=UTC)),
            buy(3, day, "1", "300", at=datetime(2024, 3, 1, 4, 0, tzinfo=UTC)),
            buy(0, day, "1", "400"),
            sell(9, date(2024, 3, 2), "4", "1000"),
        ]
    )

    assert [m.lot for m in book.matches] == [bought(3), bought(2), bought(0), bought(1)]
