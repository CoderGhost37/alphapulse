"""The Overview's pure parts: the index twin, the money by kind, shares of a whole and the
tax-free allowance."""

from datetime import date
from decimal import Decimal

from alphapulse.overview.figures import (
    MoneyKind,
    SoonLot,
    allowance_used,
    by_kind,
    concentrated,
    kind_of,
    largest_first,
    turning_soon,
)
from alphapulse.overview.twin import Close, NoTwin, Point, Twin, index_twin

D = Decimal
# Thursday 29 Oct to Tuesday 3 Nov 2026; Saturday 31 Oct and Sunday 1 Nov have no bar.
CLOSES = [
    Close(date(2026, 10, 29), D(100)),
    Close(date(2026, 10, 30), D(110)),
    Close(date(2026, 11, 2), D(120)),
    Close(date(2026, 11, 3), D(125)),
]


def twin(flows: list[tuple[date, str]], closes: list[Close] = CLOSES) -> Twin:
    found = index_twin([(day, D(amount)) for day, amount in flows], closes)
    assert isinstance(found, Twin), found
    return found


def test_a_buy_puts_its_rupees_in_the_index_at_that_days_close() -> None:
    found = twin([(date(2026, 10, 29), "-1000")])

    # 10 units at 100, worth 125 each at the latest close.
    assert (found.put_in, found.value, found.as_of) == (
        D("1000.00"),
        D("1250.00"),
        date(2026, 11, 3),
    )
    assert found.points == (
        Point(date(2026, 10, 30), D("1000.00"), D("1100.00"), date(2026, 10, 30)),
        Point(date(2026, 11, 3), D("1000.00"), D("1250.00"), date(2026, 11, 3)),
    )


def test_a_sale_takes_its_rupees_out_at_that_days_close() -> None:
    found = twin([(date(2026, 10, 29), "-1000"), (date(2026, 11, 2), "600")])

    # 10 units, less 600 / 120 = 5, leaves 5 at 125.
    assert (found.put_in, found.value) == (D("400.00"), D("625.00"))
    assert found.points[0] == Point(
        date(2026, 10, 30), D("1000.00"), D("1100.00"), date(2026, 10, 30)
    )


def test_a_day_with_no_index_bar_takes_the_close_before_it() -> None:
    found = twin([(date(2026, 10, 31), "-1100")])

    # Saturday's buy is at Friday's 110: 10 units.
    assert found.value == D("1250.00")
    assert found.points[0] == Point(
        date(2026, 10, 30), D("1100.00"), D("1100.00"), date(2026, 10, 30)
    )


def test_two_buys_on_one_day_both_take_that_close() -> None:
    found = twin([(date(2026, 11, 2), "-600"), (date(2026, 11, 2), "-600")])

    assert (found.put_in, found.value) == (D("1200.00"), D("1250.00"))
    assert [p.day for p in found.points] == [date(2026, 11, 3)]


def test_the_twin_never_sells_more_than_it_holds() -> None:
    found = twin([(date(2026, 10, 29), "-1000"), (date(2026, 10, 30), "1300")])

    # 10 units are worth 1,100 at 110: the twin pays out all of it and is 200 short.
    assert (found.value, found.paid_out, found.taken_out, found.short) == (
        D("0.00"),
        D("1100.00"),
        D("1300.00"),
        D("200.00"),
    )
    assert found.short_since == date(2026, 10, 30)
    assert found.gain == D("100.00")
    assert all(point.value >= 0 for point in found.points)


def test_a_twin_that_paid_out_everything_buys_again_with_new_money() -> None:
    found = twin(
        [(date(2026, 10, 29), "-1000"), (date(2026, 10, 30), "1300"), (date(2026, 11, 2), "-1200")]
    )

    # 1,200 buys 10 units at 120, worth 1,250 at 125.
    assert (found.value, found.bought, found.paid_out) == (D("1250.00"), D("2200.00"), D("1100.00"))
    assert found.short_since == date(2026, 10, 30)


def test_a_flow_counts_in_the_month_it_happened_though_priced_the_month_before() -> None:
    found = twin([(date(2026, 10, 29), "-1000"), (date(2026, 11, 1), "-1100")])

    # Sunday 1 Nov is priced at Friday's 110 but belongs to November.
    assert found.points == (
        Point(date(2026, 10, 30), D("1000.00"), D("1100.00"), date(2026, 10, 30)),
        Point(date(2026, 11, 3), D("2100.00"), D("2500.00"), date(2026, 11, 3)),
    )


def test_a_days_trades_give_the_same_twin_in_either_order() -> None:
    day = [(date(2026, 10, 30), "1500"), (date(2026, 10, 30), "-600")]
    before = [(date(2026, 10, 29), "-1000")]

    one = twin(before + day)
    other = twin(before + day[::-1])

    # The day's 600 in funds 600 of the 1,500 out; the twin sells 900 of its 1,100.
    assert one == other
    assert (one.value, one.paid_out, one.short) == (D("227.27"), D("1500.00"), D("0.00"))


def test_a_day_that_takes_out_more_than_the_twin_and_the_days_buys_runs_short_once() -> None:
    found = twin(
        [(date(2026, 10, 29), "-1000"), (date(2026, 10, 30), "-200"), (date(2026, 10, 30), "1500")]
    )

    # 1,100 held and 200 bought that day pay 1,300 of the 1,500.
    assert (found.value, found.paid_out, found.short) == (D("0.00"), D("1300.00"), D("200.00"))
    assert found.short_since == date(2026, 10, 30)


def test_a_flow_after_the_last_close_has_its_own_point_priced_at_that_close() -> None:
    closes = [Close(date(2026, 10, 30), D(110)), Close(date(2026, 11, 27), D(120))]

    found = twin([(date(2026, 11, 27), "-1200"), (date(2026, 12, 1), "-600")], closes)

    # November's point is before the December buy; the buy is priced at 27 Nov's 120.
    assert found.points == (
        Point(date(2026, 11, 27), D("1200.00"), D("1200.00"), date(2026, 11, 27)),
        Point(date(2026, 12, 1), D("1800.00"), D("1800.00"), date(2026, 11, 27)),
    )
    assert found.as_of == date(2026, 11, 27)


def test_a_buy_the_day_after_the_last_close_in_the_same_month_has_its_own_point() -> None:
    found = twin([(date(2026, 11, 2), "-1200"), (date(2026, 11, 4), "-500")])

    # 3 Nov's point is before the 4 Nov buy, which is priced at 3 Nov's 125.
    assert found.points == (
        Point(date(2026, 11, 3), D("1200.00"), D("1250.00"), date(2026, 11, 3)),
        Point(date(2026, 11, 4), D("1700.00"), D("1750.00"), date(2026, 11, 3)),
    )


def test_no_point_comes_before_the_first_rupee() -> None:
    found = twin([(date(2026, 11, 1), "-1100")])

    # Sunday 1 Nov is priced at Friday 30 Oct, but October had nothing in it.
    assert [point.day for point in found.points] == [date(2026, 11, 3)]


def test_a_flow_priced_at_a_close_more_than_a_week_old_gives_a_reason() -> None:
    closes = [Close(date(2026, 10, 1), D(100)), Close(date(2026, 10, 20), D(110))]

    found = index_twin([(date(2026, 10, 12), D(-1000))], closes)

    assert isinstance(found, NoTwin)
    assert "no stored close in the 7 days up to the trade of 2026-10-12" in found.reason


def test_with_no_flows_or_no_closes_there_is_no_twin() -> None:
    assert index_twin([], CLOSES) == NoTwin(
        "No trade is in the ledger yet, so there is nothing to compare."
    )
    assert index_twin([(date(2026, 10, 29), D(-1))], []) == NoTwin(
        "No Nifty 50 close is stored yet."
    )


def test_a_flow_before_the_first_stored_close_has_no_twin() -> None:
    found = index_twin([(date(2026, 10, 1), D(-1000))], CLOSES)

    assert isinstance(found, NoTwin)
    assert "before the first stored Nifty 50 close on 2026-10-29" in found.reason


def test_each_kind_of_holding() -> None:
    lists = {"fund_list": {"A", "AB"}, "trend_calm": {"T", "AB"}}

    def kind(isin: str | None, *, scheme: bool = False, metal: bool = False) -> MoneyKind:
        return kind_of(scheme=scheme, metal=metal, isin=isin, **lists)

    assert kind("A") is MoneyKind.FUND_LIST
    assert kind("T") is MoneyKind.TREND_CALM
    assert kind("AB") is MoneyKind.BOTH
    assert kind("X") is MoneyKind.OTHER_STOCK
    assert kind(None, scheme=True) is MoneyKind.MUTUAL_FUND
    assert kind("G", metal=True) is MoneyKind.GOLD_SILVER


def test_money_by_kind_keeps_the_legend_order_and_leaves_out_empty_kinds() -> None:
    shares = by_kind(
        [
            (MoneyKind.MUTUAL_FUND, D(250)),
            (MoneyKind.FUND_LIST, D(500)),
            (MoneyKind.FUND_LIST, D(100)),
            (MoneyKind.BOTH, D(150)),
        ]
    )

    assert [(s.label, s.value, s.percent) for s in shares] == [
        ("fund_list", D("600.00"), D("60.00")),
        ("both", D("150.00"), D("15.00")),
        ("mutual_fund", D("250.00"), D("25.00")),
    ]


def test_shares_are_largest_first_and_a_heavy_sector_is_named() -> None:
    bars = largest_first([("IT", D(100)), ("Banks", D(300)), ("IT", D(100)), ("Auto", D(100))])

    assert [(s.label, s.percent) for s in bars] == [
        ("Banks", D("50.00")),
        ("IT", D("33.33")),
        ("Auto", D("16.67")),
    ]
    assert concentrated(bars) == bars[0]
    even = largest_first([("A", D(1)), ("B", D(1)), ("C", D(1)), ("D", D(1))])
    assert concentrated(even) is None


def test_no_sector_is_never_the_sector_the_warning_names() -> None:
    bars = largest_first([("No sector", D(600)), ("Banks", D(300)), ("IT", D(100))])

    assert concentrated(bars) == bars[1]
    assert concentrated(largest_first([("No sector", D(900)), ("IT", D(100))])) is None


def test_the_allowance_with_nothing_realised_is_all_left() -> None:
    found = allowance_used(D(125000), [])

    assert (found.used, found.left, found.above) == (D(0), D("125000.00"), D(0))


def test_the_allowance_part_used_and_all_used() -> None:
    part = allowance_used(D(125000), [D("40000.50")])
    whole = allowance_used(D(125000), [D(100000), D(60000)])

    assert (part.used, part.left, part.above) == (D("40000.50"), D("84999.50"), D(0))
    assert (whole.used, whole.left, whole.above) == (D("125000.00"), D(0), D("35000.00"))


TODAY = date(2026, 11, 26)


def lot(name: str, on: date, gain: str) -> SoonLot:
    return SoonLot(name, on, D(10), D(gain))


def test_lots_turning_long_term_soon_are_inside_sixty_days_at_a_gain_soonest_first() -> None:
    found = turning_soon(
        [
            lot("Late", date(2027, 1, 25), "500"),
            lot("Outside", date(2027, 1, 26), "500"),
            lot("Loss", date(2026, 12, 1), "-10"),
            lot("Today", TODAY, "500"),
            lot("Soon", date(2026, 12, 8), "100"),
        ],
        TODAY,
    )

    assert [item.name for item in found] == ["Soon", "Late"]


def test_at_most_five_lots_are_shown() -> None:
    found = turning_soon([lot(f"L{k}", date(2026, 12, k + 1), "1") for k in range(7)], TODAY)

    assert [item.name for item in found] == ["L0", "L1", "L2", "L3", "L4"]
