"""The Trend 20 rule, as pure functions. Change the rule only here.

The package keeps the name of the rule it replaced on 28 Nov 2026, Trend and Calm.

Twice a year the rule takes the 200 most traded of the stocks with a clean year of prices, and
holds the 20 with the strongest steady trend. A member over a year old stays while it ranks
50th or better. A member under a year old and above its entry price stays whatever its rank,
so a gain is never sold short-term. One under a year old and below its entry price stays only
at 30th or better, so a loss is taken while it still sets off other gains.

`RULES` holds every rule the engine runs. They differ only in the pool they pick from and the
first review of their record: Midcap Trend 20 picks from the next 200 by traded value.

Prices are floats here: they only rank stocks and are adjusted by ratios. Anything that becomes
money, an entry price or an order, is turned into a `Decimal` first.
"""

import hashlib
import json
import math
from array import array
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from functools import cached_property

from alphapulse.market_calendar import Calendar
from alphapulse.picks.charges import Side, charges

# A change to any constant below changes the fingerprint. Raise this when the rule changes in a
# way the constants do not show.
RULE_VERSION = 2

# The days the Nifty 50 has a bar are the sessions.
SESSION_INDEX = "NIFTY 50"
# The stocks the rule may pick from: today's members of this index.
UNIVERSE_INDEX = "NIFTY 500"
# A review's signal session is the last session of these months; it trades the next session.
SIGNAL_MONTHS = (5, 11)

SLOTS = 20
# The rank a member over a year old stays at.
KEEP_RANK = 50
# The rank a member under a year old and at or below its entry price stays at. One under a year
# old and above its entry price stays at any rank, and outside the universe too. A member that
# is no longer in `UNIVERSE_INDEX` has no stored closes, so it has no price and leaves.
YOUNG_LOSER_KEEP_RANK = 30
SECTOR_CAP = 5

YEAR_SESSIONS = 252
HALF_SESSIONS = 126
MIN_CLOSES = 240
RECENT_SESSIONS = 5
MIN_PRICE = 5.0
# How long a close is carried forward as the price a holding is valued at, and as the price a
# one-session move or a daily return is measured from.
VALUE_CARRY = 60
MOVE_CARRY = 5
# A stock with a one-session move beyond these in the last year is not eligible: its prices may
# hold a corporate action nobody adjusted, or it has just crashed. A move past the cleaning's
# thresholds below is scaled away before this test sees it, so a stock with a bar the cleaning
# adjusted in the last year is not eligible either.
MOVE_DOWN = -0.30
MOVE_UP = 0.45

# Cleaning. A spike that reverses on the next bar is a bad tick.
TICK_UP, TICK_UP_BACK = 1.0, -0.45
TICK_DOWN, TICK_DOWN_BACK = -0.45, 0.8
# A one-bar move beyond these that is not a named real move is an unadjusted corporate action.
ACTION_UP, ACTION_DOWN = 1.0, -0.45
# Yes Bank's fall on 6 Mar 2020, when RBI took it over, really happened.
REAL_MOVES = frozenset({("INE528G01035", date(2020, 3, 6))})

# A session is whole once it and the session before are each covered: closes for this share of
# the most stocks with a close on any of the WHOLE_LOOKBACK sessions before it, and for this share
# of the stocks that had a close on the session before, counting only those same stocks. A review
# is published only from a whole signal session, and its entry prices are filled only from a
# whole trade session.
PUBLISH_COVERAGE_PCT = 95
WHOLE_LOOKBACK = 20
# Orders are sized only in this many days from a review's trade session.
ADVICE_DAYS = 30

PRICE_PLACES = Decimal("0.0001")
PAISA = Decimal("0.01")


@dataclass(frozen=True)
class RuleSpec:
    """One rule the engine runs. Everything a rule does not name here it shares with the
    others, as the constants above and below.
    """

    # Stored with each review and run, and what the API asks for.
    key: str
    name: str
    # The pool: the eligible stocks in order of traded value, without the first `skip`, then
    # the next `size`.
    skip: int
    size: int
    # The most of the eligible that `skip + size` may reach, percent. None for no ceiling.
    share_pct: int | None
    # The record and the walk start at the first review that trades on or after this day.
    first_review: date


TREND20 = RuleSpec(
    "trend20", "Trend 20", skip=0, size=200, share_pct=60, first_review=date(2006, 4, 3)
)
# From 2012, when the pool first held nearly 200 stocks: 179 at the review of May 2012.
MIDCAP20 = RuleSpec(
    "midcap20", "Midcap Trend 20", skip=100, size=200, share_pct=None, first_review=date(2012, 4, 2)
)
RULES: dict[str, RuleSpec] = {spec.key: spec for spec in (TREND20, MIDCAP20)}


def other(spec: RuleSpec) -> RuleSpec:
    """The rule whose stocks a page sets beside `spec`'s. There are two rules, so one other."""
    (found,) = (x for x in RULES.values() if x != spec)
    return found


def _constants(spec: RuleSpec) -> dict[str, object]:
    if spec == TREND20:
        # Trend 20's reviews and runs were stored under these names before a second rule
        # existed. Any other name would change its fingerprint and restate them.
        pool: dict[str, object] = {
            "FIRST_REVIEW_FROM": spec.first_review.isoformat(),
            "UNIVERSE_SIZE": spec.size,
            "UNIVERSE_SHARE_PCT": spec.share_pct,
        }
    else:
        pool = {
            "RULE": spec.key,
            "SKIP": spec.skip,
            "SIZE": spec.size,
            "SHARE_PCT": spec.share_pct,
            "FIRST_REVIEW_FROM": spec.first_review.isoformat(),
        }
    return {
        **pool,
        "RULE_VERSION": RULE_VERSION,
        "SESSION_INDEX": SESSION_INDEX,
        "UNIVERSE_INDEX": UNIVERSE_INDEX,
        "SIGNAL_MONTHS": list(SIGNAL_MONTHS),
        "SLOTS": SLOTS,
        "KEEP_RANK": KEEP_RANK,
        "YOUNG_LOSER_KEEP_RANK": YOUNG_LOSER_KEEP_RANK,
        "SECTOR_CAP": SECTOR_CAP,
        "YEAR_SESSIONS": YEAR_SESSIONS,
        "HALF_SESSIONS": HALF_SESSIONS,
        "MIN_CLOSES": MIN_CLOSES,
        "RECENT_SESSIONS": RECENT_SESSIONS,
        "MIN_PRICE": MIN_PRICE,
        "VALUE_CARRY": VALUE_CARRY,
        "MOVE_CARRY": MOVE_CARRY,
        "MOVE_DOWN": MOVE_DOWN,
        "MOVE_UP": MOVE_UP,
        "TICK": [TICK_UP, TICK_UP_BACK, TICK_DOWN, TICK_DOWN_BACK],
        "ACTION": [ACTION_UP, ACTION_DOWN],
        "REAL_MOVES": sorted([isin, day.isoformat()] for isin, day in REAL_MOVES),
        "PUBLISH_COVERAGE_PCT": PUBLISH_COVERAGE_PCT,
        "WHOLE_LOOKBACK": WHOLE_LOOKBACK,
        "ADVICE_DAYS": ADVICE_DAYS,
    }


def fingerprint(spec: RuleSpec) -> str:
    """The hash of the rule's constants and version."""
    text = json.dumps(_constants(spec), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _ordinal(n: int) -> str:
    teen = 11 <= n % 100 <= 13
    return f"{n}{'th' if teen else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def pool_words(spec: RuleSpec, size: int | None = None) -> str:
    """The pool, to follow "the": "200 most traded", or "101st to 300th most traded". `size`
    is how many stocks a review's pool held, where that may be fewer than the rule allows.
    """
    held = spec.size if size is None else size
    if spec.skip == 0:
        return f"{held} most traded"
    return f"{_ordinal(spec.skip + 1)} to {_ordinal(spec.skip + held)} most traded"


def above_words(spec: RuleSpec) -> str | None:
    """The stocks the pool skips, to follow "the": "100 most traded". None when it skips none."""
    return f"{spec.skip} most traded" if spec.skip else None


def rule_text(spec: RuleSpec) -> list[str]:
    """The rule in plain words, built from the constants."""
    months = " and ".join(_MONTH_NAMES[m] for m in SIGNAL_MONTHS)
    return [
        f"Twice a year, after the last session of {months}, the rule looks at the "
        f"{pool_words(spec)} stocks of today's Nifty 500 that have a clean year of "
        "prices.",
        f"It holds the {SLOTS} with the strongest steady rise over the last year and six months.",
        f"A stock held over a year stays while it ranks {KEEP_RANK}th or better. One under a "
        "year old stays at any rank while it is above its entry price, and only at "
        f"{YOUNG_LOSER_KEEP_RANK}th or better while it is at or below. Nothing changes between "
        "reviews.",
    ]


def constants_text(spec: RuleSpec) -> list[tuple[str, str]]:
    """The constants as label and value, for the page's exact rule."""
    months = " and ".join(_MONTH_NAMES[m] for m in SIGNAL_MONTHS)
    ceiling = (
        "fewer when fewer are eligible"
        if spec.share_pct is None
        else f"at most {spec.share_pct}% of those eligible"
    )
    return [
        ("Reviews", f"Signal at the last session of {months}; trade at the next session"),
        ("Pool", f"Today's {UNIVERSE_INDEX} members with a clean year of prices"),
        (
            "Universe",
            f"The {pool_words(spec)} by median daily value over {HALF_SESSIONS} "
            f"sessions, {ceiling}",
        ),
        (
            "Eligible",
            f"A close on {MIN_CLOSES} of {YEAR_SESSIONS + 1} sessions and in the last "
            f"{RECENT_SESSIONS}, a price of ₹{MIN_PRICE:.0f} or more, no one-session move "
            f"below {MOVE_DOWN:.0%} or above +{MOVE_UP:.0%} in a year, and no close the cleaning "
            "adjusted in a year; each signal sees the closes as they were cleaned that day",
        ),
        (
            "Trend",
            f"Half the 12-month and half the 6-month return, each divided by volatility, as "
            f"z-scores; the best {SLOTS}",
        ),
        (
            "Stays",
            f"Over a year old: rank {KEEP_RANK} or better. Under a year old and above its entry "
            "price: any rank, and outside the universe too while it is still in the "
            f"{UNIVERSE_INDEX} and has a price. Under a year old and at or below its entry "
            f"price: rank {YOUNG_LOSER_KEEP_RANK} or better",
        ),
        (
            "Sector cap",
            f"At most {SECTOR_CAP} of one sector in the {SLOTS}, tested when a stock enters; a "
            "member is never sold for its sector, and a stock that leaves at a review is not "
            "picked again at it",
        ),
        ("Money", f"Each stock gets a {SLOTS}th of the money; nothing is topped up or trimmed"),
        (
            "No price",
            f"In the record, a held stock with no close for {VALUE_CARRY} sessions is valued at "
            "₹0, and sold for nothing at the next review",
        ),
        ("Orders", f"Sized only in the {ADVICE_DAYS} days from a review's trade session"),
    ]


_MONTH_NAMES = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}

NAN = math.nan


def to_price(value: float) -> Decimal | None:
    """A float price as a `Decimal`, to 4 places. None for a missing price."""
    if math.isnan(value):
        return None
    return Decimal(repr(value)).quantize(PRICE_PLACES)


def add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def long_term(bought: date, sold: date) -> bool:
    """A lot is long-term when it is sold after its buy date plus 12 calendar months."""
    return sold > add_years(bought, 1)


# ---------------------------------------------------------------- prices


@dataclass(frozen=True)
class Demerger:
    isin: str
    ex_date: date
    cost_share_pct: Decimal


@dataclass(frozen=True)
class Fixes:
    ticks: int
    actions: int
    demergers: int


@dataclass(frozen=True)
class Event:
    """A rescaling of every close before session `position`: an unexplained jump (`action`)
    or a confirmed demerger.
    """

    position: int
    ratio: float
    action: bool


@dataclass(frozen=True)
class Cleaned:
    close: array[float]
    events: tuple[Event, ...]
    # Each bad tick's session and the session of the bar that reversed it.
    ticks: tuple[tuple[int, int], ...]
    fixes: Fixes


@dataclass(frozen=True)
class History:
    """Every stock's cleaned closes and volumes, aligned to the sessions, NaN where it has no
    bar. `value` is the price a holding is valued at: the cleaned close carried forward at most
    `VALUE_CARRY` sessions. These use every bar stored; `events` and `ticks` say what was known
    at an earlier session, so a signal there sees its closes as they were cleaned then.
    """

    days: tuple[date, ...]
    isins: tuple[str, ...]
    close: tuple[array[float], ...]
    volume: tuple[array[float], ...]
    value: tuple[array[float], ...]
    fixes: Fixes
    events: tuple[tuple[Event, ...], ...] = ()
    ticks: tuple[tuple[tuple[int, int], ...], ...] = ()

    @cached_property
    def position(self) -> dict[date, int]:
        return {day: k for k, day in enumerate(self.days)}

    @cached_property
    def stock(self) -> dict[str, int]:
        return {isin: k for k, isin in enumerate(self.isins)}

    def value_at(self, isin: str, position: int) -> float:
        found = self.stock.get(isin)
        return NAN if found is None else self.value[found][position]


def carried(series: Sequence[float], limit: int) -> array[float]:
    """`series` with each gap filled from the last value, at most `limit` sessions on."""
    out = array("d", series)
    last, since = NAN, 0
    for k, value in enumerate(out):
        if math.isnan(value):
            since += 1
            if since <= limit:
                out[k] = last
        else:
            last, since = value, 0
    return out


def clean(
    isin: str, days: Sequence[date], close: Sequence[float], demergers: Iterable[Demerger]
) -> Cleaned:
    """The closes the signals and the record both use. Upstox's daily closes hold a few bad
    ticks and some corporate actions it never adjusted, such as old demergers. Left in, an
    unadjusted fall would read as a crash in the record and a jump as a trend in the signal.
    Splits and bonuses are already in Upstox's prices. A real crash past the thresholds is
    scaled away too, so a stock with an adjusted bar in the last year is not eligible.
    """
    out = array("d", close)
    present = [k for k, value in enumerate(out) if not math.isnan(value)]
    events: list[Event] = []
    applied = 0
    # A confirmed demerger explains the move across its ex-date, so it is applied first: the
    # part that left is never taken for an unexplained jump, nor adjusted twice.
    for demerger in demergers:
        if demerger.isin != isin:
            continue
        keep = 1 - float(demerger.cost_share_pct) / 100
        for k in present:
            if days[k] < demerger.ex_date:
                out[k] *= keep
        events.append(Event(bisect_left(days, demerger.ex_date), keep, action=False))
        applied += 1
    v = [out[k] for k in present]
    ticks: list[tuple[int, int]] = []
    for i in range(1, len(v) - 1):
        a, b = v[i] / v[i - 1] - 1, v[i + 1] / v[i] - 1
        if (a > TICK_UP and b < TICK_UP_BACK) or (a < TICK_DOWN and b > TICK_DOWN_BACK):
            v[i] = v[i - 1]
            ticks.append((present[i], present[i + 1]))
    actions = 0
    for i in range(len(v) - 1, 0, -1):
        a = v[i] / v[i - 1] - 1
        if (a > ACTION_UP or a < ACTION_DOWN) and (isin, days[present[i]]) not in REAL_MOVES:
            ratio = v[i] / v[i - 1]
            for j in range(i):
                v[j] *= ratio
            events.append(Event(present[i], ratio, action=True))
            actions += 1
    for k, value in zip(present, v, strict=True):
        out[k] = value
    return Cleaned(
        out,
        tuple(sorted(events, key=lambda e: e.position)),
        tuple(ticks),
        Fixes(len(ticks), actions, applied),
    )


def history(
    days: Sequence[date],
    stocks: Mapping[str, tuple[array[float], array[float]]],
    demergers: Sequence[Demerger],
) -> History:
    """`stocks` maps each ISIN to its raw closes and volumes, aligned to `days`."""
    isins = tuple(sorted(stocks))
    closes, volumes, values, events, late = [], [], [], [], []
    ticks = actions = applied = 0
    for isin in isins:
        raw, volume = stocks[isin]
        cleaned = clean(isin, days, raw, demergers)
        fixes = cleaned.fixes
        ticks, actions, applied = (
            ticks + fixes.ticks,
            actions + fixes.actions,
            applied + fixes.demergers,
        )
        closes.append(cleaned.close)
        volumes.append(volume)
        values.append(carried(cleaned.close, VALUE_CARRY))
        events.append(cleaned.events)
        late.append(cleaned.ticks)
    return History(
        tuple(days),
        isins,
        tuple(closes),
        tuple(volumes),
        tuple(values),
        Fixes(ticks, actions, applied),
        tuple(events),
        tuple(late),
    )


# ---------------------------------------------------------------- standings


@dataclass(frozen=True)
class Measure:
    """A stock at one signal session. `price` and `traded` are on the closes as cleaned at that
    session; `value` is the valuation price on today's cleaned closes, which entry prices are
    compared with. NaN `value` means the two are the same.
    """

    isin: str
    price: float
    r12: float
    r6: float
    vol: float
    traded: float
    value: float = NAN

    @property
    def basis(self) -> float:
        return self.price if math.isnan(self.value) else self.value


@dataclass(frozen=True)
class Standing:
    measure: Measure
    score: float
    rank: int

    @property
    def isin(self) -> str:
        return self.measure.isin


@dataclass(frozen=True)
class Board:
    """The universe at one signal session, in order of traded value, with each stock's rank."""

    eligible: int
    standings: tuple[Standing, ...]
    # The eligible stocks the pool skips: each is traded more than every stock in it.
    above: frozenset[str] = frozenset()

    @cached_property
    def by_isin(self) -> dict[str, Standing]:
        return {s.isin: s for s in self.standings}

    @cached_property
    def order(self) -> list[str]:
        return [s.isin for s in sorted(self.standings, key=lambda s: s.rank)]


def _prefix(flags: Iterable[float]) -> array[float]:
    out = array("d", [0.0])
    total = 0.0
    for value in flags:
        total += value
        out.append(total)
    return out


def measures(
    history: History, positions: Iterable[int], min_price: float = MIN_PRICE
) -> dict[int, list[Measure]]:
    """The eligible stocks' measures at each session position. A lower `min_price` reads
    which stocks have a long and clean enough year, whatever their price.
    """
    wanted = sorted({p for p in positions if p >= YEAR_SESSIONS})
    found: dict[int, list[Measure]] = {p: [] for p in wanted}
    if not wanted:
        return found
    root = math.sqrt(YEAR_SESSIONS)
    for k, isin in enumerate(history.isins):
        close, volume, value = history.close[k], history.volume[k], history.value[k]
        events = history.events[k] if history.events else ()
        late = history.ticks[k] if history.ticks else ()
        jumps = {e.position for e in events if e.action}
        adjusted = _prefix(1.0 if j in jumps else 0.0 for j in range(len(close)))
        moves = carried(close, MOVE_CARRY)
        has = _prefix(0.0 if math.isnan(c) else 1.0 for c in close)
        n = len(close)
        bad, count, total, squares = [0.0] * n, [0.0] * n, [0.0] * n, [0.0] * n
        for j in range(1, n):
            a, b = moves[j - 1], moves[j]
            if math.isnan(a) or math.isnan(b):
                continue
            move = b / a - 1
            if move < MOVE_DOWN or move > MOVE_UP:
                bad[j] = 1.0
            r = math.log(b) - math.log(a)
            count[j], total[j], squares[j] = 1.0, r, r * r
        bad_sum, n_sum, s_sum, q_sum = (
            _prefix(bad),
            _prefix(count),
            _prefix(total),
            _prefix(squares),
        )
        for i in wanted:
            lo = i - YEAR_SESSIONS
            if has[i + 1] - has[lo] < MIN_CLOSES or has[i + 1] - has[i + 1 - RECENT_SESSIONS] < 1:
                continue
            # A spike whose reversing bar is still to come reads at `i` as an unexplained jump,
            # which the cleaning would scale away, so the year is not clean.
            if any(tick <= i < back for tick, back in late):
                continue
            first = i - YEAR_SESSIONS + 1
            if adjusted[i + 1] - adjusted[first] > 0:
                continue
            # The closes as cleaned at `i` differ from today's by the events since, one ratio
            # for the whole stock: returns and volatility are the same, price and value are not.
            scale = 1.0
            for event in events:
                if event.position > i:
                    scale *= event.ratio
            full, p12, p6 = value[i], value[lo], value[i - HALF_SESSIONS]
            if math.isnan(full) or math.isnan(p12) or math.isnan(p6):
                continue
            price = full / scale
            if price < min_price:
                continue
            if bad_sum[i + 1] - bad_sum[first] > 0:
                continue
            m = n_sum[i + 1] - n_sum[first]
            if m < 2:
                continue
            s = s_sum[i + 1] - s_sum[first]
            variance = (q_sum[i + 1] - q_sum[first] - s * s / m) / (m - 1)
            if variance <= 0:
                continue
            traded = sorted(
                close[j] * volume[j]
                for j in range(i - HALF_SESSIONS + 1, i + 1)
                if not math.isnan(close[j]) and not math.isnan(volume[j])
            )
            if not traded:
                continue
            mid = len(traded) // 2
            median = traded[mid] if len(traded) % 2 else (traded[mid - 1] + traded[mid]) / 2
            found[i].append(
                Measure(
                    isin,
                    price,
                    full / p12 - 1,
                    full / p6 - 1,
                    math.sqrt(variance) * root,
                    median / scale,
                    full,
                )
            )
    return found


def _z(values: Sequence[float]) -> list[float]:
    if len(values) < 2:
        return [0.0] * len(values)
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))
    return [(v - mean) / sd if sd > 0 else 0.0 for v in values]


def board(eligible: Sequence[Measure], spec: RuleSpec) -> Board:
    """The universe of `eligible` for `spec` and its ranking by trend. Ties break by ISIN."""
    by_traded = sorted(eligible, key=lambda m: (-m.traded, m.isin))
    end = spec.skip + spec.size
    if spec.share_pct is not None:
        end = min(end, len(eligible) * spec.share_pct // 100)
    universe = by_traded[spec.skip : end]
    scores = [
        0.5 * a + 0.5 * b
        for a, b in zip(
            _z([m.r12 / m.vol for m in universe]),
            _z([m.r6 / m.vol for m in universe]),
            strict=True,
        )
    ]
    by_trend = sorted(range(len(universe)), key=lambda k: (-scores[k], universe[k].isin))
    rank = {k: r for r, k in enumerate(by_trend, 1)}
    return Board(
        len(eligible),
        tuple(Standing(m, scores[k], rank[k]) for k, m in enumerate(universe)),
        frozenset(m.isin for m in by_traded[: spec.skip]),
    )


def boards(history: History, positions: Iterable[int], spec: RuleSpec) -> dict[int, Board]:
    return {i: board(found, spec) for i, found in measures(history, positions).items()}


# ---------------------------------------------------------------- reviews


class LeftWhy(StrEnum):
    # It ranked below what it needed to stay.
    RANK = "rank"
    # It was not among the most traded eligible stocks the rule picks from.
    UNIVERSE = "universe"
    # It was traded more than every stock the rule picks from.
    ABOVE = "above"


@dataclass(frozen=True)
class Member:
    isin: str
    # The trade session it entered, and the price it is valued at then. None until the trade
    # session's closes arrive.
    entered: date
    entry_price: Decimal | None
    # At this review's signal session. None for a member outside the universe then.
    rank: int | None = None
    r12: float | None = None
    vol: float | None = None
    # It stayed at this review only because it is under a year old and above its entry price:
    # it ranked past `YOUNG_LOSER_KEEP_RANK`, or outside the universe. An entrant never carries
    # it.
    kept_young: bool = False


@dataclass(frozen=True)
class Leaver:
    isin: str
    entered: date
    entry_price: Decimal | None
    why: LeftWhy
    # Its rank, and the rank it needed. `rank` is None when it left the universe.
    rank: int | None
    keep_rank: int


@dataclass(frozen=True)
class Review:
    signal: date
    trade: date
    # In the order they joined, which the record buys in.
    members: tuple[Member, ...]
    leavers: tuple[Leaver, ...]
    entrants: tuple[str, ...]
    universe: int
    eligible: int


def review(
    previous: Sequence[Member],
    found: Board,
    signal: date,
    trade: date,
    entry_price: Callable[[str], Decimal | None],
    sectors: Mapping[str, str],
    price_on: Callable[[str, date], float | None] | None = None,
) -> Review:
    """One review from the members of the review before. `entry_price` is a new member's price
    at the trade session, None before its closes arrive. `price_on` is a stock's valuation
    price on a day on today's closes: the young-winner test compares the signal's price with
    it on the entry date, so a split since entry cannot turn a winner into a loser. Without
    it, or with no price that day, the stored entry price is used. A member outside the
    universe has no measure, so its price at the signal comes from `price_on` too, and with
    none it is no winner.
    """
    kept: list[Member] = []
    leavers: list[Leaver] = []
    for m in previous:
        standing = found.by_isin.get(m.isin)
        rank = None if standing is None else standing.rank
        entered_at = price_on(m.isin, m.entered) if price_on is not None else None
        if entered_at is None or math.isnan(entered_at):
            entered_at = None if m.entry_price is None else float(m.entry_price)
        if standing is not None:
            now: float | None = standing.measure.basis
        else:
            now = price_on(m.isin, signal) if price_on is not None else None
            if now is not None and math.isnan(now):
                now = None
        young = not long_term(m.entered, trade)
        if young and entered_at is not None and now is not None and now > entered_at:
            kept.append(replace(m, kept_young=rank is None or rank > YOUNG_LOSER_KEEP_RANK))
            continue
        keep = YOUNG_LOSER_KEEP_RANK if young else KEEP_RANK
        if rank is not None and rank <= keep:
            kept.append(replace(m, kept_young=False))
        else:
            if rank is not None:
                why = LeftWhy.RANK
            elif m.isin in found.above:
                why = LeftWhy.ABOVE
            else:
                why = LeftWhy.UNIVERSE
            leavers.append(Leaver(m.isin, m.entered, m.entry_price, why, rank, keep))
    members = list(kept)
    taken = {m.isin for m in members} | {leaver.isin for leaver in leavers}
    entrants: list[str] = []
    for isin in found.order:
        if len(members) >= SLOTS:
            break
        if isin in taken:
            continue
        sector = sectors.get(isin)
        if (
            sector is not None
            and sum(1 for m in members if sectors.get(m.isin) == sector) >= SECTOR_CAP
        ):
            continue
        members.append(Member(isin, trade, entry_price(isin)))
        entrants.append(isin)
    ranked = []
    for m in members:
        standing = found.by_isin.get(m.isin)
        if standing is None:
            ranked.append(replace(m, rank=None, r12=None, vol=None))
        else:
            ranked.append(
                replace(m, rank=standing.rank, r12=standing.measure.r12, vol=standing.measure.vol)
            )
    return Review(
        signal,
        trade,
        tuple(ranked),
        tuple(leavers),
        tuple(entrants),
        len(found.standings),
        found.eligible,
    )


def whole_session(present: Callable[[int], AbstractSet[Hashable]], k: int) -> bool:
    """Whether session `k` is whole, from the stocks with a close on each session."""
    return k >= 2 and _covered(present, k) and _covered(present, k - 1)


def _covered(present: Callable[[int], AbstractSet[Hashable]], k: int) -> bool:
    today, before = present(k), present(k - 1)
    if not today or not before:
        return False
    most = max(len(present(j)) for j in range(max(0, k - WHOLE_LOOKBACK), k))
    return (
        len(today) * 100 >= most * PUBLISH_COVERAGE_PCT
        and len(today & before) * 100 >= len(before) * PUBLISH_COVERAGE_PCT
    )


def month_ends(days: Sequence[date]) -> list[int]:
    """Positions of each month's last session, where the next session is stored."""
    return [i for i in range(len(days) - 1) if days[i].month != days[i + 1].month]


def signal_positions(days: Sequence[date], months: Sequence[int] = SIGNAL_MONTHS) -> list[int]:
    return [i for i in month_ends(days) if days[i].month in months]


def entry_prices(found: History, at: int | None) -> Callable[[str], Decimal | None]:
    def price(isin: str) -> Decimal | None:
        return None if at is None else to_price(found.value_at(isin, at))

    return price


def prices_on(found: History) -> Callable[[str, date], float | None]:
    """A stock's valuation price on a session, on today's cleaned closes."""

    def price(isin: str, day: date) -> float | None:
        at = found.position.get(day)
        return None if at is None else found.value_at(isin, at)

    return price


def walk(
    found: History,
    standings: Mapping[int, Board],
    sectors: Mapping[str, str],
    spec: RuleSpec,
    months: Sequence[int] = SIGNAL_MONTHS,
) -> list[Review]:
    """Every review over the stored history, from the first that trades on or after
    `spec.first_review`. `standings` holds `spec`'s board for each signal position.
    """
    out: list[Review] = []
    members: tuple[Member, ...] = ()
    for i in signal_positions(found.days, months):
        t = i + 1
        # Too little history before it for a board.
        if found.days[t] < spec.first_review or i not in standings:
            continue
        done = review(
            members,
            standings[i],
            found.days[i],
            found.days[t],
            entry_prices(found, t),
            sectors,
            prices_on(found),
        )
        out.append(done)
        members = done.members
    return out


def next_review(after: date, calendar: Calendar) -> tuple[date, date]:
    """The signal and trade sessions of the first review whose signal is after `after`."""
    year, month = after.year, after.month
    while True:
        if month in SIGNAL_MONTHS:
            following = date(year + (month == 12), month % 12 + 1, 1)
            signal = calendar.previous_trading_day(following)
            if signal > after:
                return signal, calendar.next_trading_day(signal)
        month += 1
        if month > 12:
            year, month = year + 1, 1


# ---------------------------------------------------------------- advice


@dataclass(frozen=True)
class Close:
    day: date
    price: Decimal


@dataclass(frozen=True)
class Shares:
    shares: int
    amount: Decimal
    charges: Decimal


@dataclass(frozen=True)
class AboveSlot:
    """One share costs more than a slot."""


@dataclass(frozen=True)
class NoPrice:
    pass


@dataclass(frozen=True)
class StalePrice:
    """Its latest close is older than the session before the latest stored one."""


Sizing = Shares | AboveSlot | NoPrice | StalePrice


@dataclass(frozen=True)
class StoredLeaver:
    leaver: Leaver
    # The trade session of the review it left at.
    left_on: date


@dataclass(frozen=True)
class BuyLine:
    member: Member
    close: Close | None
    # None outside the days orders are sized in.
    sizing: Sizing | None


@dataclass(frozen=True)
class HeldLine:
    member: Member
    close: Close | None
    quantity: Decimal


@dataclass(frozen=True)
class OwnLot:
    """One of his open lots of a stock, from his imported trades."""

    bought: date
    quantity: Decimal
    # What one share cost, without charges.
    price: Decimal


@dataclass(frozen=True)
class Wait:
    """Shares of a stock that left, bought under a year ago and above their buy price. Sold
    today the gain is short-term; from `long_term_from` it is long-term.
    """

    quantity: Decimal
    bought: date
    long_term_from: date


@dataclass(frozen=True)
class Own:
    """What his own lots say about a stock that left: the shares to sell now, and the lots to
    keep until they turn long-term.
    """

    sell_now: Decimal
    waits: tuple[Wait, ...]
    # Shares bought after a lot that waits, and not in profit themselves. A demat sells the
    # oldest shares first, so they cannot be sold before that lot.
    behind: Decimal = Decimal(0)


@dataclass(frozen=True)
class LeftLine:
    leaver: Leaver
    left_on: date
    close: Close | None
    # His shares at Groww's latest sync. None when he holds none.
    quantity: Decimal | None
    # Its rank on the fund list, when Fund picks lists it.
    fund_rank: int | None
    # It leaves at a review still to trade: it is a member until `left_on`.
    pending: bool = False
    # None when he holds none, when it is still to leave, when Groww's sync is not his whole
    # book today, when his imported trades do not account for the shares Groww shows, so their
    # dates and prices are not known, or when no current close says whether a lot under a year
    # old is in profit.
    own: Own | None = None


@dataclass(frozen=True)
class Advice:
    review_trade: date
    # The last day orders are sized on.
    window_ends: date
    sizing: bool
    budget: Decimal
    slot: Decimal
    buys: tuple[BuyLine, ...]
    held: tuple[HeldLine, ...]
    left: tuple[LeftLine, ...]
    buy_amount: Decimal = field(default=Decimal(0))
    buy_charges: Decimal = field(default=Decimal(0))
    # Today is in the 30 days from the review's trade session, sized or not.
    in_window: bool = False


def window_ends(trade: date) -> date:
    return trade + timedelta(days=ADVICE_DAYS - 1)


def long_term_from(bought: date) -> date:
    """The first day a sale of a lot bought on `bought` is long-term."""
    return add_years(bought, 1) + timedelta(days=1)


def own_view(
    lots: Sequence[OwnLot], close: Close | None, today: date, fresh_from: date | None = None
) -> Own | None:
    """The rule's exits read from his own lots, for a stock that left the list. Shares under a
    year old and above their buy price wait until they are long-term, as the rule keeps a
    young winner. Shares bought before the first that wait are sold now: they are long-term
    already, or at a loss, which is worth more as a short-term loss. A demat sells the oldest
    shares first, so shares bought after some that wait cannot be sold before them, whatever
    their own state. The order of two buys on one day is not known, so on a day with shares
    that wait, that day's other shares are kept behind them, and the day's shares that wait
    are one entry.

    None when shares are under a year old and no close can say whether they are in profit:
    there is no close or it is not above 0, it is older than `fresh_from`, or it is from
    before the newest of them was bought.
    """
    days: dict[date, list[OwnLot]] = {}
    for lot in lots:
        days.setdefault(lot.bought, []).append(lot)
    young = [day for day in days if not long_term(day, today)]
    if young and (
        close is None
        or close.price <= 0
        or close.day < max(young)
        or (fresh_from is not None and close.day < fresh_from)
    ):
        return None
    sell = behind = Decimal(0)
    waits = []
    for day in sorted(days):
        mine = days[day]
        winners = Decimal(0)
        if close is not None and not long_term(day, today):
            winners = sum((x.quantity for x in mine if close.price > x.price), Decimal(0))
        others = sum((x.quantity for x in mine), Decimal(0)) - winners
        if winners > 0:
            waits.append(Wait(winners, day, long_term_from(day)))
        if waits:
            behind += others
        else:
            sell += others
    return Own(sell, tuple(waits), behind)


def advise(
    latest: Review,
    leavers: Sequence[StoredLeaver],
    holdings: Mapping[str, Decimal],
    closes: Mapping[str, Close],
    budget: Decimal,
    today: date,
    fund_ranks: Mapping[str, int],
    *,
    book_known: bool = True,
    fresh_from: date | None = None,
    lots: Mapping[str, Sequence[OwnLot]] | None = None,
) -> Advice:
    """What to do for one book. A member he does not hold is a buy of a slot, a `SLOTS`th of
    `budget`. A member he holds is a fact, never a top-up, a trim or a claim on the budget. A
    stock that left is information, not a sale: the app does not know which of his shares he
    bought for this rule. In the days orders are sized in it lists every leaver of the latest
    review; at any time, every leaver he still holds. No other holding is listed. Nothing is
    sized unless `book_known`: Groww's latest sync is his whole book today, so a buy is never
    sized for a stock he already holds. A buy is sized only from a close on or after
    `fresh_from`, the session before the latest stored one. `lots` holds his open lots of each
    stock whose imported trades account for the shares Groww shows: a stock that left and that
    he holds is then read lot by lot (`own_view`), from his own buy dates and prices, only
    from a close on or after `fresh_from`, and only while `book_known`: lots matched against
    an old sync may no longer be the shares he holds.
    """
    in_window = latest.trade <= today <= window_ends(latest.trade)
    sizing = book_known and in_window
    slot = (budget / SLOTS).quantize(PAISA, rounding=ROUND_DOWN)
    buys, held = [], []
    spent = fees = Decimal(0)
    for m in latest.members:
        close = closes.get(m.isin)
        quantity = holdings.get(m.isin)
        if quantity is not None and quantity > 0:
            held.append(HeldLine(m, close, quantity))
            continue
        found: Sizing | None = None
        if sizing:
            if close is None or close.price <= 0:
                found = NoPrice()
            elif fresh_from is not None and close.day < fresh_from:
                found = StalePrice()
            else:
                shares = int(slot // close.price)
                if shares < 1:
                    found = AboveSlot()
                else:
                    amount = shares * close.price
                    cost = charges(Side.BUY, amount).total
                    found = Shares(shares, amount, cost)
                    spent, fees = spent + amount, fees + cost
        buys.append(BuyLine(m, close, found))
    members = {m.isin for m in latest.members}
    newest: dict[str, StoredLeaver] = {}
    for stored in leavers:
        seen = newest.get(stored.leaver.isin)
        if seen is None or stored.left_on > seen.left_on:
            newest[stored.leaver.isin] = stored
    left = []
    for isin, stored in newest.items():
        if isin in members:
            continue
        quantity = holdings.get(isin)
        holds = quantity is not None and quantity > 0
        # Outside the days orders are sized in, a stock that left is listed only while he holds it.
        if not holds and (stored.left_on != latest.trade or not in_window):
            continue
        pending = today < stored.left_on
        mine = None if lots is None else lots.get(isin)
        left.append(
            LeftLine(
                stored.leaver,
                stored.left_on,
                closes.get(isin),
                quantity if holds else None,
                fund_ranks.get(isin),
                pending,
                own_view(mine, closes.get(isin), today, fresh_from)
                if holds and not pending and mine and book_known
                else None,
            )
        )
    left.sort(key=lambda line: (-line.left_on.toordinal(), line.leaver.isin))
    return Advice(
        latest.trade,
        window_ends(latest.trade),
        sizing,
        budget,
        slot,
        tuple(buys),
        tuple(held),
        tuple(left),
        spent,
        fees,
        in_window,
    )


def sector_counts(members: Iterable[Member], sectors: Mapping[str, str]) -> Counter[str]:
    return Counter(sectors[m.isin] for m in members if m.isin in sectors)
