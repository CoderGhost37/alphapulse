"""The Trend and Calm rule on small series: cleaning, eligibility, the universe, both ranks, the
review's stays, leaves, moves and caps, and the advice for one book."""

import math
from array import array
from datetime import date, timedelta
from decimal import Decimal

from alphapulse.market_calendar import Calendar, Holiday
from alphapulse.models import TrendCalmReview
from alphapulse.trendcalm import rule
from alphapulse.trendcalm.rule import (
    AboveSlot,
    Board,
    Close,
    Demerger,
    Leaver,
    LeftWhy,
    Measure,
    Member,
    NoPrice,
    Review,
    Shares,
    Sleeve,
    StoredLeaver,
)
from alphapulse.trendcalm.store import as_review

NAN = math.nan
TRADE = date(2026, 6, 1)
SIGNAL = date(2026, 5, 29)


def days(n: int, start: date = date(2024, 1, 1)) -> list[date]:
    out: list[date] = []
    day = start
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def isin(k: int) -> str:
    return f"INE{k:06d}A01X"[:11] + "0"


# ---------------------------------------------------------------- cleaning


def test_a_spike_that_reverses_next_bar_takes_the_previous_close() -> None:
    d = days(5)
    up = rule.clean("INE000001010", d, [100, 250, 101, 102, 103], [])
    down = rule.clean("INE000001010", d, [100, 40, 99, 100, 101], [])

    assert list(up.close) == [100, 100, 101, 102, 103]
    assert list(down.close) == [100, 100, 99, 100, 101]
    assert down.fixes.ticks == 1
    assert down.ticks == ((1, 2),)


def test_an_unexplained_jump_scales_every_earlier_close_and_a_named_real_move_stays() -> None:
    d = days(4, date(2020, 3, 4))
    split = rule.clean("INE000001010", d, [1000, 1010, 505, 510], [])
    yes_bank = rule.clean("INE528G01035", d, [37.0, 36.8, 16.6, 16.0], [])

    assert [round(x, 6) for x in split.close] == [500, 505, 505, 510]
    assert split.fixes.actions == 1
    assert [(e.position, e.action) for e in split.events] == [(2, True)]
    assert list(yes_bank.close) == [37.0, 36.8, 16.6, 16.0]
    assert yes_bank.fixes.actions == 0


def test_a_confirmed_demerger_scales_the_closes_before_its_ex_date_by_the_part_kept() -> None:
    d = days(4)
    found = rule.clean(
        "INE000001010", d, [100, 100, NAN, 70], [Demerger("INE000001010", d[2], Decimal(30))]
    )

    assert [round(x, 6) if not math.isnan(x) else None for x in found.close] == [70, 70, None, 70]
    assert found.fixes.demergers == 1
    assert [(e.position, e.action) for e in found.events] == [(2, False)]


def test_a_close_is_carried_forward_only_so_far() -> None:
    assert [None if math.isnan(x) else x for x in rule.carried([1, NAN, NAN, NAN, 2], 2)] == [
        1,
        1,
        1,
        None,
        2,
    ]


# ---------------------------------------------------------------- eligibility


def series(n: int, step: float = 1.001, start: float = 100.0) -> list[float]:
    out, price = [], start
    for k in range(n):
        out.append(price)
        price *= step if k % 2 else 1 / step**0.5
    return out


def history_of(stocks: dict[str, list[float]], n: int) -> rule.History:
    volume = array("d", [1000.0]) * n
    return rule.history(
        days(n), {k: (array("d", v), array("d", volume)) for k, v in stocks.items()}, []
    )


def eligible_at(stocks: dict[str, list[float]], n: int) -> list[str]:
    found = rule.measures(history_of(stocks, n), [n - 1])
    return [m.isin for m in found[n - 1]]


def test_a_stock_needs_a_clean_year_a_recent_close_and_a_price_of_five() -> None:
    n = 300
    good = series(n)
    gappy = [NAN if 50 < k < 70 else v for k, v in enumerate(series(n))]
    silent = [NAN if k > n - 6 else v for k, v in enumerate(series(n))]
    cheap = series(n, start=4.0)
    crashed = [v * (0.6 if k > 200 else 1) for k, v in enumerate(series(n))]
    young = [NAN if k < 100 else v for k, v in enumerate(series(n))]

    found = eligible_at(
        {
            "INE000000A10": good,
            "INE000000B10": gappy,
            "INE000000C10": silent,
            "INE000000D10": cheap,
            "INE000000E10": crashed,
            "INE000000F10": young,
        },
        n,
    )

    assert found == ["INE000000A10"]


def test_the_measures_are_the_returns_volatility_and_median_traded_value() -> None:
    n = 260
    prices = [100.0 * (1.001 ** (k // 2)) * (1.01 if k % 2 else 1.0) for k in range(n)]
    found = rule.measures(history_of({"INE000000A10": prices}, n), [n - 1])[n - 1][0]

    assert math.isclose(found.r12, prices[-1] / prices[-253] - 1)
    assert math.isclose(found.r6, prices[-1] / prices[-127] - 1)
    logs = [math.log(prices[j] / prices[j - 1]) for j in range(n - 252, n)]
    mean = sum(logs) / len(logs)
    sd = math.sqrt(sum((x - mean) ** 2 for x in logs) / (len(logs) - 1))
    assert math.isclose(found.vol, sd * math.sqrt(252), rel_tol=1e-9)
    traded = sorted(p * 1000 for p in prices[-126:])
    assert math.isclose(found.traded, (traded[62] + traded[63]) / 2)


# ---------------------------------------------------------------- the board


def measure(k: int, r12: float = 0.1, vol: float = 0.2, traded: float = 1e6) -> Measure:
    return Measure(isin(k), 100.0, r12, r12 / 2, vol, traded)


def test_the_universe_is_the_most_traded_hundred_or_sixty_percent_of_the_eligible() -> None:
    few = rule.board([measure(k, traded=float(k)) for k in range(1, 11)])
    many = rule.board([measure(k, traded=float(k)) for k in range(1, 301)])

    assert [s.isin for s in few.standings] == [isin(k) for k in range(10, 4, -1)]
    assert few.eligible == 10
    assert len(many.standings) == 100


def test_trend_ranks_the_steadiest_rise_first_and_calm_the_lowest_volatility() -> None:
    found = rule.board(
        [
            measure(1, r12=0.5, vol=0.5),
            measure(2, r12=0.4, vol=0.2),
            measure(3, r12=0.1, vol=0.1),
            measure(4, r12=-0.2, vol=0.3),
            measure(5, r12=0.0, vol=0.4),
        ]
    )

    assert found.trend_order[:2] == [isin(2), isin(1)]
    # Five eligible make a universe of three, the most traded, ties by ISIN.
    assert found.calm_order == [isin(3), isin(2), isin(1)]


def test_equal_scores_break_by_isin() -> None:
    found = rule.board([measure(k) for k in (3, 1, 2, 5, 4)])

    assert found.trend_order == [isin(k) for k in (1, 2, 3)]
    assert found.calm_order == [isin(k) for k in (1, 2, 3)]


# ---------------------------------------------------------------- reviews


def ranked(
    trend: list[int], calm: list[int], price: float = 100.0, extra: tuple[int, ...] = ()
) -> Board:
    """A board whose trend order is `trend` and calm order is `calm`, by stock number."""
    numbers = sorted(set(trend) | set(calm) | set(extra))
    standings = []
    for k in numbers:
        t = trend.index(k) + 1 if k in trend else len(trend) + 1 + numbers.index(k)
        c = calm.index(k) + 1 if k in calm else len(calm) + 1 + numbers.index(k)
        standings.append(rule.Standing(Measure(isin(k), price, 0.2, 0.1, 0.2, 1e6), -t, t, c))
    return Board(len(numbers), tuple(standings))


def member(k: int, sleeve: Sleeve, entered: date = date(2024, 6, 3), price: str = "100") -> Member:
    return Member(isin(k), sleeve, entered, Decimal(price))


def run(previous: list[Member], found: Board, sectors: dict[str, str] | None = None) -> Review:
    return rule.review(previous, found, SIGNAL, TRADE, lambda _: Decimal("123.4"), sectors or {})


def sleeve_of(found: Review) -> dict[str, Sleeve]:
    return {m.isin: m.sleeve for m in found.members}


def test_a_first_review_fills_ten_of_each_sleeve_from_the_best_ranks() -> None:
    found = run([], ranked(list(range(1, 31)), list(range(30, 0, -1))))

    trend = [m.isin for m in found.members if m.sleeve is Sleeve.TREND]
    calm = [m.isin for m in found.members if m.sleeve is Sleeve.CALM]
    assert trend == [isin(k) for k in range(1, 11)]
    assert calm == [isin(k) for k in range(30, 20, -1)]
    assert all(m.entry_price == Decimal("123.4") and m.entered == TRADE for m in found.members)
    assert len(found.entrants) == 20


def test_a_stock_is_in_one_sleeve_only() -> None:
    found = run([], ranked(list(range(1, 31)), list(range(1, 31))))

    assert len({m.isin for m in found.members}) == 20
    assert [m.isin for m in found.members if m.sleeve is Sleeve.CALM] == [
        isin(k) for k in range(11, 21)
    ]


def test_a_member_stays_at_rank_twenty_and_leaves_at_twenty_one() -> None:
    order = list(range(100, 130))
    order.insert(19, 1)
    order.insert(20, 2)
    old = date(2024, 6, 3)
    found = run(
        [member(1, Sleeve.TREND, old), member(2, Sleeve.TREND, old)],
        ranked(order, list(range(200, 230))),
    )

    assert isin(1) in sleeve_of(found)
    assert [(x.isin, x.why, x.rank, x.keep_rank) for x in found.leavers] == [
        (isin(2), LeftWhy.RANK, 21, 20)
    ]


def test_a_young_winner_stays_to_rank_forty_in_either_sleeve() -> None:
    order = list(range(100, 140))
    order.insert(34, 1)
    calm_order = list(range(200, 240))
    calm_order.insert(34, 2)
    young = date(2025, 12, 1)
    found = run(
        [member(1, Sleeve.TREND, young, "90"), member(2, Sleeve.CALM, young, "90")],
        ranked(order, calm_order, price=100.0),
    )

    assert sleeve_of(found)[isin(1)] is Sleeve.TREND
    assert sleeve_of(found)[isin(2)] is Sleeve.CALM
    assert found.leavers == ()


def test_the_extension_ends_a_year_after_entry_by_the_calendar_and_below_the_entry_price() -> None:
    order = list(range(100, 140))
    order.insert(34, 1)
    order.insert(35, 2)
    order.insert(36, 3)
    found = run(
        [
            # Entered exactly a year before the trade: still short-term, so still young.
            member(1, Sleeve.TREND, date(2025, 6, 1), "90"),
            member(2, Sleeve.TREND, date(2025, 5, 30), "90"),
            member(3, Sleeve.TREND, date(2025, 12, 1), "110"),
        ],
        ranked(order, list(range(200, 240)), price=100.0),
    )

    assert isin(1) in sleeve_of(found)
    assert {x.isin for x in found.leavers} == {isin(2), isin(3)}


def test_a_member_outside_the_universe_leaves() -> None:
    found = run([member(1, Sleeve.CALM)], ranked(list(range(10, 40)), list(range(10, 40))))

    assert [(x.isin, x.why, x.rank) for x in found.leavers] == [(isin(1), LeftWhy.UNIVERSE, None)]


def test_a_stock_that_leaves_one_sleeve_for_the_other_moves_with_its_entry() -> None:
    trend = list(range(100, 140))
    trend.insert(25, 1)
    calm = [1, *range(200, 240)]
    found = run([member(1, Sleeve.TREND, date(2024, 6, 3), "77")], ranked(trend, calm))

    moved = next(m for m in found.members if m.isin == isin(1))
    assert (moved.sleeve, moved.entered, moved.entry_price) == (
        Sleeve.CALM,
        date(2024, 6, 3),
        Decimal("77"),
    )
    assert found.leavers == ()
    assert isin(1) not in found.entrants
    assert [(x.isin, x.from_sleeve, x.to_sleeve) for x in found.moved] == [
        (isin(1), Sleeve.TREND, Sleeve.CALM)
    ]


def test_at_most_three_of_a_sector_in_a_sleeve_and_five_in_the_book() -> None:
    sectors = {isin(k): "banks" for k in range(1, 9)}
    found = run([], ranked(list(range(1, 41)), list(range(5, 45))), sectors)

    banks = [m for m in found.members if sectors.get(m.isin) == "banks"]
    assert [m.isin for m in banks if m.sleeve is Sleeve.TREND] == [isin(k) for k in (1, 2, 3)]
    assert [m.isin for m in banks if m.sleeve is Sleeve.CALM] == [isin(5), isin(6)]
    assert len([m for m in found.members if m.sleeve is Sleeve.TREND]) == 10


def test_a_stock_with_no_sector_is_never_capped() -> None:
    found = run([], ranked(list(range(1, 41)), list(range(1, 41))), {})

    assert len(found.members) == 20


def test_a_review_before_its_trade_session_closes_is_open() -> None:
    found = rule.review(
        [], ranked(list(range(1, 31)), list(range(30, 0, -1))), SIGNAL, TRADE, lambda _: None, {}
    )

    assert all(m.entry_price is None for m in found.members)


def test_long_term_is_after_the_buy_date_plus_twelve_calendar_months() -> None:
    assert not rule.long_term(date(2025, 6, 2), date(2026, 6, 2))
    assert rule.long_term(date(2025, 6, 2), date(2026, 6, 3))
    assert rule.long_term(date(2024, 2, 29), date(2025, 3, 1))
    assert not rule.long_term(date(2024, 2, 29), date(2025, 2, 28))


def test_the_next_review_is_after_the_last_session_of_may_or_november() -> None:
    calendar = Calendar.of([Holiday(date(2026, 12, 1), "made up")])

    assert rule.next_review(date(2026, 5, 29), calendar) == (date(2026, 11, 30), date(2026, 12, 2))
    assert rule.next_review(date(2026, 11, 30), calendar) == (date(2027, 5, 31), date(2027, 6, 1))


def test_the_fingerprint_follows_the_constants() -> None:
    assert len(rule.fingerprint()) == 64
    assert rule.fingerprint() == rule.fingerprint()


# ---------------------------------------------------------------- advice


def latest(members: list[Member], leavers: tuple[Leaver, ...] = ()) -> Review:
    return Review(SIGNAL, TRADE, tuple(members), leavers, (), (), 100, 300)


def leaver(k: int) -> Leaver:
    return Leaver(isin(k), Sleeve.TREND, date(2025, 6, 2), Decimal(90), LeftWhy.RANK, 33, 20)


def close(price: str) -> Close:
    return Close(date(2026, 6, 1), Decimal(price))


def test_in_the_thirty_days_a_member_he_lacks_is_a_buy_of_a_twentieth() -> None:
    members = [member(1, Sleeve.TREND), member(2, Sleeve.CALM), member(3, Sleeve.CALM)]
    advice = rule.advise(
        latest([*members, member(4, Sleeve.TREND)]),
        [],
        {isin(2): Decimal(7)},
        {isin(1): close("700"), isin(2): close("50"), isin(3): close("9000")},
        Decimal(150000),
        TRADE + timedelta(days=29),
        {},
    )

    assert advice.sizing
    assert advice.slot == Decimal("7500.00")
    sizes = {line.member.isin: line.sizing for line in advice.buys}
    bought = sizes[isin(1)]
    assert isinstance(bought, Shares)
    assert (bought.shares, bought.amount) == (10, Decimal(7000))
    assert bought.charges > 0
    assert sizes[isin(3)] == AboveSlot()
    assert sizes[isin(4)] == NoPrice()
    assert [(h.member.isin, h.quantity) for h in advice.held] == [(isin(2), Decimal(7))]
    assert advice.buy_amount == Decimal(7000)


def test_outside_the_thirty_days_nothing_is_sized() -> None:
    advice = rule.advise(
        latest([member(1, Sleeve.TREND)]),
        [],
        {},
        {isin(1): close("700")},
        Decimal(150000),
        TRADE + timedelta(days=30),
        {},
    )

    assert not advice.sizing
    assert [line.sizing for line in advice.buys] == [None]


def test_a_leaver_is_listed_when_it_left_now_or_when_he_still_holds_it() -> None:
    advice = rule.advise(
        latest([member(1, Sleeve.TREND)], (leaver(2),)),
        [
            StoredLeaver(leaver(2), TRADE),
            StoredLeaver(leaver(3), date(2025, 12, 1)),
            StoredLeaver(leaver(4), date(2025, 12, 1)),
            StoredLeaver(leaver(1), date(2025, 12, 1)),
        ],
        {isin(3): Decimal(5), isin(9): Decimal(1)},
        {},
        Decimal(150000),
        TRADE,
        {isin(3): 12},
    )

    assert [(x.leaver.isin, x.left_on, x.quantity, x.fund_rank) for x in advice.left] == [
        (isin(2), TRADE, None, None),
        (isin(3), date(2025, 12, 1), Decimal(5), 12),
    ]


def test_outside_the_thirty_days_only_a_leaver_he_holds_is_listed() -> None:
    advice = rule.advise(
        latest([member(1, Sleeve.TREND)], (leaver(2), leaver(3))),
        [StoredLeaver(leaver(2), TRADE), StoredLeaver(leaver(3), TRADE)],
        {isin(3): Decimal(5)},
        {},
        Decimal(150000),
        TRADE + timedelta(days=45),
        {},
    )

    assert [x.leaver.isin for x in advice.left] == [isin(3)]


# ---------------------------------------------------------------- what was known at a signal


def flat(n: int, price: float = 10.0) -> list[float]:
    """A quiet walk around `price` with a small daily wobble, so its volatility is above 0."""
    return [price * (1.002 if k % 2 else 0.998) for k in range(n)]


def test_a_later_unexplained_jump_does_not_reach_back_to_an_earlier_signal() -> None:
    n = 400
    prices = flat(n)
    # An unadjusted corporate action 100 sessions after the signal: the price falls to 40%.
    prices = [p * (0.4 if k >= 360 else 1.0) for k, p in enumerate(prices)]
    found = rule.measures(history_of({"INE000000A10": prices}, n), [259])[259]

    assert [m.isin for m in found] == ["INE000000A10"]
    assert math.isclose(found[0].price, prices[259])
    assert math.isclose(
        found[0].traded, sorted(p * 1000 for p in prices[134:260])[63], rel_tol=0.01
    )


def test_a_spike_is_not_fixed_before_the_bar_that_reverses_it() -> None:
    n = 300
    prices = flat(n)
    prices[280] = prices[279] * 2.5
    stock = history_of({"INE000000A10": prices}, n)

    found = rule.measures(stock, [280, 285])

    assert found[280] == []
    assert [m.isin for m in found[285]] == ["INE000000A10"]


def test_a_stock_whose_jump_was_cleaned_away_is_not_eligible_for_a_year() -> None:
    n = 600
    prices = flat(n, 30.0)
    prices = [p * (0.5 if k >= 300 else 1.0) for k, p in enumerate(prices)]
    stock = history_of({"INE000000A10": prices}, n)

    found = rule.measures(stock, [299, 300, 551, 552])

    assert [len(found[i]) for i in (299, 300, 551, 552)] == [1, 0, 0, 1]


def test_a_confirmed_demerger_leaves_the_stock_eligible() -> None:
    n = 300
    d = days(n)
    prices = [p * (1.0 if k >= 280 else 1.3) for k, p in enumerate(flat(n))]
    volume = array("d", [1000.0]) * n
    stock = rule.history(
        d,
        {"INE000000A10": (array("d", prices), volume)},
        [Demerger("INE000000A10", d[280], Decimal("23.0769"))],
    )

    assert len(rule.measures(stock, [290])[290]) == 1


def test_the_young_winner_test_reads_the_entry_from_the_current_prices() -> None:
    # A published review stored an entry price of 200; a 2-for-1 split later halved every
    # stored price, so the stock now reads 100 on its entry date and 150 at the signal.
    row = TrendCalmReview(
        trade_date=date(2025, 12, 1),
        signal_date=date(2025, 11, 28),
        universe_size=100,
        members={
            "rows": [
                {
                    "isin": isin(1),
                    "sleeve": "trend",
                    "entered": "2025-12-01",
                    "entry_price": "200",
                    "trend_rank": 5,
                    "calm_rank": 60,
                    "r12": "0.3",
                    "vol": "0.2",
                }
            ]
        },
        leavers={"rows": []},
        entrants={"rows": [isin(1)]},
        moved={"rows": []},
    )
    (published,) = as_review(row).members
    order = list(range(100, 140))
    order.insert(34, 1)
    board = ranked(order, list(range(200, 240)), price=150.0)

    without = rule.review([published], board, SIGNAL, TRADE, lambda _: None, {})
    with_prices = rule.review(
        [published], board, SIGNAL, TRADE, lambda _: None, {}, price_on=lambda _isin, _day: 100.0
    )

    assert [x.isin for x in without.leavers] == [isin(1)]
    assert with_prices.leavers == ()
    kept = next(m for m in with_prices.members if m.isin == isin(1))
    assert kept.entry_price == Decimal(200)


def test_the_next_review_counts_the_month_it_starts_in() -> None:
    calendar = Calendar.of([])

    assert rule.next_review(date(2026, 5, 4), calendar) == (date(2026, 5, 29), date(2026, 6, 1))
    assert rule.next_review(date(2026, 5, 29), calendar)[0] == date(2026, 11, 30)
    assert rule.next_review(date(2026, 6, 1), calendar)[0] == date(2026, 11, 30)
    assert rule.next_review(date(2026, 11, 2), calendar)[0] == date(2026, 11, 30)


def test_nothing_is_sized_while_his_book_is_unknown() -> None:
    advice = rule.advise(
        latest([member(1, Sleeve.TREND)]),
        [],
        {},
        {isin(1): close("700")},
        Decimal(150000),
        TRADE,
        {},
        book_known=False,
    )

    assert not advice.sizing
    assert [line.sizing for line in advice.buys] == [None]


def test_the_exact_rule_says_the_sector_cap_is_tested_on_entry_only() -> None:
    caps = dict(rule.constants_text())["Sector cap"]

    assert "tested when a stock enters" in caps
    assert "never sold for its sector" in caps


def test_a_confirmed_demerger_owns_its_fall_and_is_never_an_unexplained_jump() -> None:
    d = days(4)
    found = rule.clean(
        "INE000001010", d, [100, 100, 35, 35], [Demerger("INE000001010", d[2], Decimal(65))]
    )

    assert [round(x, 6) for x in found.close] == [35, 35, 35, 35]
    assert found.fixes.actions == 0
    assert [(e.position, e.action) for e in found.events] == [(2, False)]


def test_a_stock_with_a_confirmed_large_demerger_stays_eligible() -> None:
    n = 300
    d = days(n)
    prices = [p * (1.0 if k >= 280 else 1 / 0.35) for k, p in enumerate(flat(n, 30.0))]
    volume = array("d", [1000.0]) * n
    stock = rule.history(
        d,
        {"INE000000A10": (array("d", prices), volume)},
        [Demerger("INE000000A10", d[280], Decimal(65))],
    )

    assert len(rule.measures(stock, [290])[290]) == 1


def sets(*sizes: int) -> list[frozenset[int]]:
    return [frozenset(range(n)) for n in sizes]


def test_a_session_is_whole_only_when_it_and_the_one_before_hold_95_percent() -> None:
    assert rule.whole_session(sets(500, 500, 480).__getitem__, 2)
    assert not rule.whole_session(sets(500, 250, 240).__getitem__, 2)
    assert not rule.whole_session(sets(500, 500, 0).__getitem__, 2)


def test_coverage_counts_the_stocks_that_closed_on_both_sessions() -> None:
    before = frozenset(range(480))
    today = frozenset(range(436)) | frozenset(range(1000, 1020))
    present = [before, before, today]

    assert not rule.whole_session(present.__getitem__, 2)


def test_only_a_member_kept_by_the_young_winner_test_says_it_was_kept() -> None:
    order = list(range(100, 140))
    order.insert(34, 1)
    young = member(1, Sleeve.TREND, date(2025, 12, 1), "90")
    # Eight of one sector at the top: the caps let a stock ranked past 20 enter.
    sectors = {isin(k): "banks" for k in range(100, 125)}
    found = run([young], ranked(order, list(range(200, 240)), price=100.0), sectors)

    kept = {m.isin: rule.kept_to(m) for m in found.members}
    assert kept[isin(1)] == 40
    entrants = [m for m in found.members if m.isin in found.entrants]
    assert any((m.trend_rank or 0) > 20 for m in entrants if m.sleeve is Sleeve.TREND)
    assert all(kept[m.isin] is None for m in entrants)


def test_a_buy_is_sized_only_from_a_current_close() -> None:
    advice = rule.advise(
        latest([member(1, Sleeve.TREND), member(2, Sleeve.CALM)]),
        [],
        {},
        {isin(1): Close(date(2026, 5, 27), Decimal(700)), isin(2): close("700")},
        Decimal(150000),
        TRADE,
        {},
        fresh_from=date(2026, 5, 29),
    )

    sizes = {line.member.isin: line.sizing for line in advice.buys}
    assert sizes[isin(1)] == rule.StalePrice()
    assert isinstance(sizes[isin(2)], Shares)
