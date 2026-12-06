"""The Trend 20 rule on small series: cleaning, eligibility, the universe, the rank, the
review's stays, leaves and cap, and the advice for one book."""

import math
from array import array
from dataclasses import replace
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
    OwnLot,
    Review,
    Shares,
    StoredLeaver,
    Wait,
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


def test_the_universe_is_the_most_traded_two_hundred_or_sixty_percent_of_the_eligible() -> None:
    few = rule.board([measure(k, traded=float(k)) for k in range(1, 11)], rule.TREND20)
    many = rule.board([measure(k, traded=float(k)) for k in range(1, 401)], rule.TREND20)

    assert [s.isin for s in few.standings] == [isin(k) for k in range(10, 4, -1)]
    assert few.eligible == 10
    assert len(many.standings) == 200


def test_the_midcap_pool_is_ranks_101_to_300_by_traded_value_with_no_ceiling() -> None:
    # Stock k trades k rupees a day, so the 400th is the most traded.
    found = rule.board([measure(k, traded=float(k)) for k in range(1, 401)], rule.MIDCAP20)
    # 60% of 320 is 192, short of rank 300: this pool has no such ceiling.
    wide = rule.board([measure(k, traded=float(k)) for k in range(1, 321)], rule.MIDCAP20)

    assert [s.isin for s in found.standings] == [isin(k) for k in range(300, 100, -1)]
    assert found.above == {isin(k) for k in range(301, 401)}
    assert found.eligible == 400
    assert len(wide.standings) == 200


def test_the_midcap_pool_is_smaller_when_fewer_than_300_are_eligible() -> None:
    some = rule.board([measure(k, traded=float(k)) for k in range(1, 151)], rule.MIDCAP20)
    none = rule.board([measure(k, traded=float(k)) for k in range(1, 81)], rule.MIDCAP20)

    assert [s.isin for s in some.standings] == [isin(k) for k in range(50, 0, -1)]
    assert sorted(s.rank for s in some.standings) == list(range(1, 51))
    assert none.standings == ()
    assert len(none.above) == 80


def test_trend_20s_pool_skips_no_stock() -> None:
    found = rule.board([measure(k, traded=float(k)) for k in range(1, 401)], rule.TREND20)

    assert [s.isin for s in found.standings] == [isin(k) for k in range(400, 200, -1)]
    assert found.above == frozenset()


def test_the_rank_puts_the_steadiest_rise_first() -> None:
    found = rule.board(
        [
            measure(1, r12=0.5, vol=0.5),
            measure(2, r12=0.4, vol=0.2),
            measure(3, r12=0.1, vol=0.1),
            measure(4, r12=-0.2, vol=0.3),
            measure(5, r12=0.0, vol=0.4),
        ],
        rule.TREND20,
    )

    # Five eligible make a universe of three, the most traded, ties by ISIN.
    assert found.order == [isin(2), isin(1), isin(3)]
    assert [s.rank for s in found.standings] == [2, 1, 3]


def test_equal_scores_break_by_isin() -> None:
    found = rule.board([measure(k) for k in (3, 1, 2, 5, 4)], rule.TREND20)

    assert found.order == [isin(k) for k in (1, 2, 3)]


# ---------------------------------------------------------------- reviews


def ranked(order: list[int], price: float = 100.0) -> Board:
    """A board whose order by rank is `order`, by stock number."""
    standings = [
        rule.Standing(Measure(isin(k), price, 0.2, 0.1, 0.2, 1e6), -float(r), r)
        for r, k in enumerate(order, 1)
    ]
    return Board(len(order), tuple(standings))


OLD = date(2024, 6, 3)
YOUNG = date(2025, 12, 1)


def member(k: int, entered: date = OLD, price: str = "100") -> Member:
    return Member(isin(k), entered, Decimal(price))


def run(previous: list[Member], found: Board, sectors: dict[str, str] | None = None) -> Review:
    return rule.review(previous, found, SIGNAL, TRADE, lambda _: Decimal("123.4"), sectors or {})


def at(rank: int, *stocks: int, size: int = 120) -> list[int]:
    """An order of `size` other stocks with `stocks` put at `rank` and the ranks after it."""
    order = list(range(1000, 1000 + size))
    for n, k in enumerate(stocks):
        order.insert(rank - 1 + n, k)
    return order


def test_a_first_review_takes_the_twenty_best_ranks() -> None:
    found = run([], ranked(list(range(1, 61))))

    assert [m.isin for m in found.members] == [isin(k) for k in range(1, 21)]
    assert [m.rank for m in found.members] == list(range(1, 21))
    assert all(m.entry_price == Decimal("123.4") and m.entered == TRADE for m in found.members)
    assert found.entrants == tuple(isin(k) for k in range(1, 21))
    assert not any(m.kept_young for m in found.members)


def test_a_member_over_a_year_old_stays_at_rank_fifty_and_leaves_at_fifty_one() -> None:
    found = run([member(1), member(2)], ranked(at(50, 1, 2)))

    assert isin(1) in {m.isin for m in found.members}
    assert [(x.isin, x.why, x.rank, x.keep_rank) for x in found.leavers] == [
        (isin(2), LeftWhy.RANK, 51, 50)
    ]


def test_a_young_winner_stays_at_any_rank() -> None:
    found = run([member(1, YOUNG, "90")], ranked(at(119, 1), price=100.0))

    (kept,) = [m for m in found.members if m.isin == isin(1)]
    assert (kept.rank, kept.kept_young, kept.entered) == (119, True, YOUNG)
    assert found.leavers == ()


def test_a_young_loser_stays_at_rank_thirty_and_leaves_at_thirty_one() -> None:
    found = run(
        [member(1, YOUNG, "110"), member(2, YOUNG, "110"), member(3, YOUNG, "100")],
        ranked(at(30, 1, 2, 3), price=100.0),
    )

    assert isin(1) in {m.isin for m in found.members}
    # At its entry price exactly it is no winner.
    assert [(x.isin, x.rank, x.keep_rank) for x in found.leavers] == [
        (isin(2), 31, 30),
        (isin(3), 32, 30),
    ]


def test_a_member_is_young_until_a_year_after_entry_by_the_calendar() -> None:
    found = run(
        [
            # Entered exactly a year before the trade: still short-term, so still young.
            member(1, date(2025, 6, 1), "90"),
            member(2, date(2025, 5, 30), "90"),
        ],
        ranked(at(80, 1, 2), price=100.0),
    )

    assert isin(1) in {m.isin for m in found.members}
    assert [(x.isin, x.keep_rank) for x in found.leavers] == [(isin(2), 50)]


def test_a_member_that_rose_into_the_stocks_the_pool_skips_leaves_as_above() -> None:
    pool = ranked(list(range(10, 70)))
    board = Board(pool.eligible, pool.standings, frozenset({isin(1), isin(2)}))
    prices = {(isin(2), YOUNG): 80.0, (isin(2), SIGNAL): 100.0}
    found = rule.review(
        [member(1), member(2, YOUNG, "80"), member(3)],
        board,
        SIGNAL,
        TRADE,
        lambda _: Decimal("123.4"),
        {},
        price_on=lambda stock, day: prices.get((stock, day)),
    )

    # The young winner stays whatever the pool; the other two left it at opposite ends.
    assert isin(2) in {m.isin for m in found.members}
    assert [(x.isin, x.why, x.rank) for x in found.leavers] == [
        (isin(1), LeftWhy.ABOVE, None),
        (isin(3), LeftWhy.UNIVERSE, None),
    ]


def test_a_walk_starts_at_the_first_review_that_trades_on_or_after_the_rules_first_day() -> None:
    d = days(400, date(2024, 1, 1))
    flat = array("d", [100.0] * len(d))
    found = rule.History(tuple(d), (isin(1),), (flat,), (flat,), (flat,), rule.Fixes(0, 0, 0))
    standings = {i: ranked([1]) for i in rule.month_ends(d)}

    early = rule.walk(found, standings, {}, replace(rule.TREND20, first_review=date(2024, 6, 3)))
    late = rule.walk(found, standings, {}, replace(rule.TREND20, first_review=date(2024, 6, 4)))

    assert [r.trade for r in early] == [date(2024, 6, 3), date(2024, 12, 2), date(2025, 6, 2)]
    assert [r.trade for r in late] == [date(2024, 12, 2), date(2025, 6, 2)]


def test_a_member_outside_the_universe_leaves_unless_it_is_a_young_winner() -> None:
    board = ranked(list(range(10, 70)))
    prices = {(isin(2), YOUNG): 80.0, (isin(2), SIGNAL): 100.0, (isin(3), SIGNAL): 70.0}
    found = rule.review(
        [member(1), member(2, YOUNG, "80"), member(3, YOUNG, "80"), member(4, YOUNG, "80")],
        board,
        SIGNAL,
        TRADE,
        lambda _: Decimal("123.4"),
        {},
        price_on=lambda stock, day: prices.get((stock, day)),
    )

    (kept,) = [m for m in found.members if m.isin == isin(2)]
    assert (kept.rank, kept.r12, kept.kept_young) == (None, None, True)
    # Over a year old, below its entry price, and with no price at the signal.
    assert [(x.isin, x.why, x.rank, x.keep_rank) for x in found.leavers] == [
        (isin(1), LeftWhy.UNIVERSE, None, 50),
        (isin(3), LeftWhy.UNIVERSE, None, 30),
        (isin(4), LeftWhy.UNIVERSE, None, 30),
    ]
    assert len(found.members) == 20


def test_without_prices_a_young_member_outside_the_universe_is_no_winner() -> None:
    found = run([member(1, YOUNG, "80")], ranked(list(range(10, 70))))

    assert [x.isin for x in found.leavers] == [isin(1)]


def test_at_most_five_of_a_sector_enter() -> None:
    sectors = {isin(k): "banks" for k in range(1, 9)}
    found = run([], ranked(list(range(1, 61))), sectors)

    banks = [m.isin for m in found.members if sectors.get(m.isin) == "banks"]
    assert banks == [isin(k) for k in range(1, 6)]
    assert len(found.members) == 20
    assert found.members[-1].rank == 23


def test_a_member_is_never_sold_for_its_sector() -> None:
    sectors = {isin(k): "banks" for k in range(1, 9)}
    found = run([member(k) for k in range(1, 9)], ranked(list(range(1, 61))), sectors)

    assert found.leavers == ()
    assert len([m for m in found.members if sectors.get(m.isin) == "banks"]) == 8


def test_a_stock_with_no_sector_is_never_capped() -> None:
    found = run([], ranked(list(range(1, 61))), {})

    assert len(found.members) == 20


def test_a_stock_that_leaves_is_not_picked_again_at_the_same_review() -> None:
    # 25 of one sector lead the ranks, so entrants are taken from past rank 30, where a young
    # loser has just left.
    order = at(31, 1, size=60)
    sectors = {isin(k): "banks" for k in order[:25]}
    found = run([member(1, YOUNG, "110")], ranked(order, price=100.0), sectors)

    assert [x.isin for x in found.leavers] == [isin(1)]
    assert isin(1) not in {m.isin for m in found.members}
    assert max(m.rank or 0 for m in found.members) > 31


def test_only_a_member_kept_as_a_young_winner_past_thirty_says_so() -> None:
    found = run(
        [member(1, YOUNG, "90"), member(2, YOUNG, "90"), member(3)],
        ranked([2, *at(40, 1, 3)], price=100.0),
    )

    assert {
        m.isin: m.kept_young for m in found.members if m.isin in (isin(1), isin(2), isin(3))
    } == {
        isin(1): True,
        isin(2): False,
        isin(3): False,
    }


def test_a_review_before_its_trade_session_closes_is_open() -> None:
    found = rule.review([], ranked(list(range(1, 61))), SIGNAL, TRADE, lambda _: None, {})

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
    assert len(rule.fingerprint(rule.TREND20)) == 64
    assert rule.fingerprint(rule.TREND20) == rule.fingerprint(rule.TREND20)


def test_trend_20s_fingerprint_is_the_one_its_stored_reviews_carry() -> None:
    # What main computed before a second rule existed. A different hash here would mark every
    # stored Trend 20 review and run as another rule's.
    assert (
        rule.fingerprint(rule.TREND20)
        == "35d79d7f754fed7d500345784a171b562e8746ccba6c40f01c3d468f1b0b9603"
    )


def test_each_rule_has_its_own_fingerprint_that_follows_its_pool() -> None:
    wider = replace(rule.MIDCAP20, size=300)

    assert rule.fingerprint(rule.MIDCAP20) != rule.fingerprint(rule.TREND20)
    assert rule.fingerprint(wider) != rule.fingerprint(rule.MIDCAP20)
    assert rule.fingerprint(replace(rule.MIDCAP20, name="Another name")) == rule.fingerprint(
        rule.MIDCAP20
    )


def test_the_rules_are_listed_by_key_and_each_names_the_other() -> None:
    assert list(rule.RULES) == ["trend20", "midcap20"]
    assert rule.RULES["midcap20"].name == "Midcap Trend 20"
    assert rule.other(rule.TREND20) == rule.MIDCAP20
    assert rule.other(rule.MIDCAP20) == rule.TREND20


def test_each_rules_words_name_its_own_pool() -> None:
    trend, midcap = rule.rule_text(rule.TREND20), rule.rule_text(rule.MIDCAP20)

    assert trend[0] == (
        "Twice a year, after the last session of May and November, the rule looks at the 200 "
        "most traded stocks of today's Nifty 500 that have a clean year of prices."
    )
    assert midcap[0] == (
        "Twice a year, after the last session of May and November, the rule looks at the 101st "
        "to 300th most traded stocks of today's Nifty 500 that have a clean year of prices."
    )
    assert midcap[1:] == trend[1:]
    assert dict(rule.constants_text(rule.TREND20))["Universe"] == (
        "The 200 most traded by median daily value over 126 sessions, at most 60% of those eligible"
    )
    assert dict(rule.constants_text(rule.MIDCAP20))["Universe"] == (
        "The 101st to 300th most traded by median daily value over 126 sessions, fewer when "
        "fewer are eligible"
    )
    assert (rule.pool_words(rule.TREND20), rule.above_words(rule.TREND20)) == (
        "200 most traded",
        None,
    )
    assert (rule.pool_words(rule.MIDCAP20), rule.above_words(rule.MIDCAP20)) == (
        "101st to 300th most traded",
        "100 most traded",
    )


def test_a_reviews_pool_is_worded_by_how_many_stocks_it_held() -> None:
    assert rule.pool_words(rule.TREND20, 187) == "187 most traded"
    assert rule.pool_words(rule.MIDCAP20, 179) == "101st to 279th most traded"
    assert rule.pool_words(rule.MIDCAP20, 200) == rule.pool_words(rule.MIDCAP20)


# ---------------------------------------------------------------- advice


def latest(members: list[Member], leavers: tuple[Leaver, ...] = ()) -> Review:
    return Review(SIGNAL, TRADE, tuple(members), leavers, (), 200, 300)


def leaver(k: int) -> Leaver:
    return Leaver(isin(k), date(2025, 6, 2), Decimal(90), LeftWhy.RANK, 63, 50)


def close(price: str) -> Close:
    return Close(date(2026, 6, 1), Decimal(price))


def test_in_the_thirty_days_a_member_he_lacks_is_a_buy_of_a_twentieth() -> None:
    members = [member(1), member(2), member(3)]
    advice = rule.advise(
        latest([*members, member(4)]),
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
        latest([member(1)]),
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
        latest([member(1)], (leaver(2),)),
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
        latest([member(1)], (leaver(2), leaver(3))),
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
                    "entered": "2025-12-01",
                    "entry_price": "200",
                    "rank": 5,
                    "r12": "0.3",
                    "vol": "0.2",
                }
            ]
        },
        leavers={"rows": []},
        entrants={"rows": [isin(1)]},
    )
    (published,) = as_review(row).members
    board = ranked(at(35, 1), price=150.0)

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
        latest([member(1)]),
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
    caps = dict(rule.constants_text(rule.TREND20))["Sector cap"]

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


def test_a_buy_is_sized_only_from_a_current_close() -> None:
    advice = rule.advise(
        latest([member(1), member(2)]),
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


# ---------------------------------------------------------------- his own lots


def test_the_oldest_shares_sell_first_so_a_lot_after_one_that_waits_is_not_sold() -> None:
    today = date(2026, 6, 10)
    lots = [
        OwnLot(date(2026, 1, 5), Decimal(4), Decimal(90)),
        OwnLot(date(2025, 3, 3), Decimal(3), Decimal(60)),
        OwnLot(date(2026, 2, 2), Decimal(2), Decimal(120)),
        OwnLot(date(2025, 12, 1), Decimal(5), Decimal(80)),
    ]

    found = rule.own_view(lots, Close(today, Decimal(100)), today)

    # Only the long-term lot goes now. The lot below its buy price was bought after two that
    # wait, and a demat sells the oldest shares first.
    assert found == rule.Own(
        Decimal(3),
        (
            Wait(Decimal(5), date(2025, 12, 1), date(2026, 12, 2)),
            Wait(Decimal(4), date(2026, 1, 5), date(2027, 1, 6)),
        ),
        Decimal(2),
    )


def test_a_young_lot_at_or_below_its_buy_price_before_any_that_waits_is_sold_now() -> None:
    today = date(2026, 6, 10)
    lots = [
        OwnLot(date(2026, 1, 5), Decimal(2), Decimal(120)),
        OwnLot(date(2026, 1, 6), Decimal(1), Decimal(100)),
        OwnLot(date(2026, 2, 2), Decimal(4), Decimal(90)),
    ]

    found = rule.own_view(lots, Close(today, Decimal(100)), today)

    assert found == rule.Own(Decimal(3), (Wait(Decimal(4), date(2026, 2, 2), date(2027, 2, 3)),))


def test_a_lot_turns_long_term_the_day_after_a_year_and_then_is_sold() -> None:
    lot = OwnLot(date(2025, 6, 10), Decimal(4), Decimal(90))
    price = Close(date(2026, 6, 10), Decimal(100))

    assert rule.own_view([lot], price, date(2026, 6, 10)) == rule.Own(
        Decimal(0), (Wait(Decimal(4), date(2025, 6, 10), date(2026, 6, 11)),)
    )
    assert rule.own_view([lot], price, date(2026, 6, 11)) == rule.Own(Decimal(4), ())
    assert rule.long_term_from(date(2025, 6, 10)) == date(2026, 6, 11)


def test_a_young_lot_is_not_judged_without_a_current_close_after_its_buy() -> None:
    today = date(2026, 6, 10)
    lot = OwnLot(date(2026, 6, 5), Decimal(4), Decimal(90))

    assert rule.own_view([lot], None, today) is None
    # The close is from before he bought, and then older than the freshness floor.
    assert rule.own_view([lot], Close(date(2026, 6, 4), Decimal(100)), today) is None
    assert (
        rule.own_view([lot], Close(date(2026, 6, 5), Decimal(100)), today, date(2026, 6, 9)) is None
    )
    assert rule.own_view([lot], Close(date(2026, 6, 9), Decimal(100)), today, date(2026, 6, 9))


def test_a_close_of_zero_judges_no_young_lot() -> None:
    lot = OwnLot(date(2026, 1, 5), Decimal(4), Decimal(90))

    assert rule.own_view([lot], Close(date(2026, 6, 10), Decimal(0)), date(2026, 6, 10)) is None


def test_on_a_day_with_shares_that_wait_the_days_other_shares_stay_behind_them() -> None:
    today = date(2026, 6, 10)
    price = Close(today, Decimal(100))
    day = date(2026, 2, 3)
    mixed = [OwnLot(day, Decimal(2), Decimal(110)), OwnLot(day, Decimal(3), Decimal(90))]
    winners = [OwnLot(day, Decimal(2), Decimal(80)), OwnLot(day, Decimal(2), Decimal(90))]

    # The order of two buys on one day is not known, so neither order sells the loser first.
    expected = rule.Own(Decimal(0), (Wait(Decimal(3), day, date(2027, 2, 4)),), Decimal(2))
    assert rule.own_view(mixed, price, today) == expected
    assert rule.own_view(mixed[::-1], price, today) == expected
    assert rule.own_view(winners, price, today) == rule.Own(
        Decimal(0), (Wait(Decimal(4), day, date(2027, 2, 4)),)
    )


def test_lots_over_a_year_old_need_no_close_to_be_sold() -> None:
    lot = OwnLot(date(2025, 3, 3), Decimal(4), Decimal(90))

    assert rule.own_view([lot], None, date(2026, 6, 10)) == rule.Own(Decimal(4), ())


def test_a_leaver_he_holds_is_read_from_his_lots_when_they_are_known() -> None:
    lots = {
        isin(2): [OwnLot(date(2026, 1, 5), Decimal(4), Decimal(90))],
        isin(4): [OwnLot(date(2026, 1, 5), Decimal(1), Decimal(90))],
    }
    advice = rule.advise(
        latest([member(1)], (leaver(2), leaver(3), leaver(4))),
        [StoredLeaver(leaver(k), TRADE) for k in (2, 3, 4)],
        {isin(2): Decimal(4), isin(3): Decimal(6)},
        {isin(2): close("100"), isin(3): close("100"), isin(4): close("100")},
        Decimal(150000),
        TRADE,
        {},
        lots=lots,
    )

    own = {x.leaver.isin: x.own for x in advice.left}
    assert own[isin(2)] == rule.Own(
        Decimal(0), (Wait(Decimal(4), date(2026, 1, 5), date(2027, 1, 6)),)
    )
    # His trades do not account for it, and he holds none of the last.
    assert own[isin(3)] is None
    assert own[isin(4)] is None


def test_a_leaver_is_not_read_from_his_lots_while_his_book_is_unknown() -> None:
    advice = rule.advise(
        latest([member(1)], (leaver(2),)),
        [StoredLeaver(leaver(2), TRADE)],
        {isin(2): Decimal(4)},
        {isin(2): close("100")},
        Decimal(150000),
        TRADE,
        {},
        book_known=False,
        lots={isin(2): [OwnLot(date(2025, 1, 6), Decimal(4), Decimal(90))]},
    )

    (line,) = advice.left
    assert (line.quantity, line.own) == (Decimal(4), None)


def test_a_leaver_still_to_leave_is_not_read_from_his_lots() -> None:
    advice = rule.advise(
        latest([member(1)], (leaver(2),)),
        [StoredLeaver(leaver(2), TRADE)],
        {isin(2): Decimal(4)},
        {isin(2): close("100")},
        Decimal(150000),
        TRADE - timedelta(days=1),
        {},
        lots={isin(2): [OwnLot(date(2026, 1, 5), Decimal(4), Decimal(90))]},
    )

    (line,) = advice.left
    assert (line.pending, line.own) == (True, None)
