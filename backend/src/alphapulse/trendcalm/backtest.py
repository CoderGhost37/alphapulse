"""The Trend 20 record: a fresh walk of the rule over all stored history, as pure
functions. It is recomputed history, labelled as such; only the published reviews are frozen.

A person starts at a review by buying that review's members, then follows the model: at each
review he sells every share of a stock that is no longer a member and buys each member he does
not hold, in whole shares, with Groww's charges. Tax follows today's law over the whole
history. Prices, amounts, charges and tax are `Decimal`; the statistics are floats.
"""

import math
import statistics
from array import array
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from alphapulse.picks.charges import Side, charges
from alphapulse.trendcalm import rule
from alphapulse.trendcalm.rule import Board, History, Review

START_AMOUNT = Decimal(600000)
SMALL_AMOUNT = Decimal(150000)
ROLLING_YEARS = (3, 5, 10)
MONTH_PAIRS = ((1, 7), (2, 8), (3, 9), (4, 10), (5, 11), (6, 12))
# Today's capital gains tax on listed shares, applied to every year of the history.
SHORT_RATE = Decimal("0.20")
LONG_RATE = Decimal("0.125")
LONG_FREE = Decimal(125000)
CESS = Decimal("1.04")
CARRY_YEARS = 8
# The periods the record is split into: (key, first year, last year), None for open.
PERIODS = (
    ("2006-11", None, 2011),
    ("2012-20", 2012, 2020),
    ("2021-now", 2021, None),
    ("whole", None, None),
)

PAISA = Decimal("0.01")
ZERO = Decimal(0)


def _paise(value: Decimal) -> Decimal:
    return value.quantize(PAISA, rounding=ROUND_HALF_UP)


def tax_year(day: date) -> int:
    """The April-to-March year, named by the year it starts in."""
    return day.year if day.month >= 4 else day.year - 1


@dataclass
class _Loss:
    year: int
    short: bool
    amount: Decimal


@dataclass
class Tax:
    """One tax year's gains and the losses carried into it. Tax is settled against the year's
    running total, so a later loss in the year refunds tax already paid.
    """

    year: int
    on: bool = True
    short: Decimal = ZERO
    long: Decimal = ZERO
    paid: Decimal = ZERO
    total: Decimal = ZERO
    carried: list[_Loss] = field(default_factory=list)

    def _net(self, consume: bool) -> tuple[Decimal, Decimal]:
        short, long = self.short, self.long
        # This year's short-term loss sets off long-term gains.
        if short < 0 < long:
            use = min(-short, long)
            short, long = short + use, long - use
        losses = [_Loss(x.year, x.short, x.amount) for x in self.carried]
        # Oldest first: a short-term loss against short-term then long-term gains, a long-term
        # loss against long-term gains only.
        for loss in losses:
            if loss.short:
                use = min(max(short, ZERO), loss.amount)
                loss.amount -= use
                short -= use
            use = min(max(long, ZERO), loss.amount)
            loss.amount -= use
            long -= use
        if consume:
            self.carried = [x for x in losses if x.amount > 0]
        return short, long

    def due(self) -> Decimal:
        short, long = self._net(consume=False)
        return _paise(
            CESS * (SHORT_RATE * max(short, ZERO) + LONG_RATE * max(long - LONG_FREE, ZERO))
        )

    def settle(self) -> Decimal:
        """Tax to take from cash now; negative is a refund of tax paid earlier in the year."""
        if not self.on:
            return ZERO
        pay = self.due() - self.paid
        self.paid += pay
        self.total += pay
        return pay

    def roll(self, year: int) -> None:
        short, long = self._net(consume=True)
        if short < 0:
            self.carried.append(_Loss(self.year, True, -short))
        if long < 0:
            self.carried.append(_Loss(self.year, False, -long))
        self.carried = [x for x in self.carried if year - x.year <= CARRY_YEARS]
        self.short = self.long = self.paid = ZERO
        self.year = year


@dataclass
class _Lot:
    quantity: int
    price: Decimal
    bought: int


@dataclass(frozen=True)
class Walk:
    first: int
    last: int
    # The book's value each session from `first` to `last`, tax paid so far taken out. Empty
    # when not asked for.
    values: array[float]
    # Everything sold and taxed on the last session.
    sold: Decimal
    charges_before: Decimal
    tax_before: Decimal
    charges_total: Decimal
    tax_total: Decimal
    orders: int
    years: float
    # The book's value in rupees on each session asked for in `points`.
    points: Mapping[int, Decimal] = field(default_factory=dict)


def money(
    found: History,
    reviews: Sequence[Review],
    first: int = 0,
    end: int | None = None,
    cash: Decimal = START_AMOUNT,
    costs: bool = True,
    taxed: bool = True,
    marks: bool = True,
    points: Collection[int] = (),
) -> Walk:
    """Start at `reviews[first]` by buying its members and follow the model to session `end`."""
    days = found.days
    s0 = found.position[reviews[first].trade]
    e0 = len(days) - 1 if end is None else end
    stock = found.stock

    def price(isin: str, at: int) -> Decimal:
        value = found.value[stock[isin]][at]
        return ZERO if math.isnan(value) else Decimal(repr(value)).quantize(rule.PRICE_PLACES)

    lots: dict[str, list[_Lot]] = {}
    tax = Tax(tax_year(days[s0]), taxed)
    paid_charges = ZERO
    orders = 0
    values = array("d")
    booked: dict[int, Decimal] = {}

    def mark(a: int, b: int) -> None:
        if not marks or b < a:
            return
        held = [
            (found.value[stock[isin]], sum(x.quantity for x in book)) for isin, book in lots.items()
        ]
        base = float(cash)
        for at in range(a, b + 1):
            total = base
            for series, quantity in held:
                value = series[at]
                if not math.isnan(value):
                    total += quantity * value
            values.append(total)
            if at in points:
                booked[at] = cash + sum(
                    (
                        sum(x.quantity for x in book) * price(isin, at)
                        for isin, book in lots.items()
                    ),
                    ZERO,
                )

    def fee(side: Side, amount: Decimal) -> Decimal:
        return charges(side, amount).total if costs and amount > 0 else ZERO

    def book_gains(isin: str, at: int, sold_at: Decimal) -> None:
        for lot in lots[isin]:
            gain = lot.quantity * (sold_at - lot.price)
            if rule.long_term(days[lot.bought], days[at]):
                tax.long += gain
            else:
                tax.short += gain

    last = s0
    for done in reviews[first:]:
        t = found.position.get(done.trade)
        if t is None or t > e0:
            break
        mark(last, t - 1)
        if tax_year(days[t]) != tax.year:
            cash -= tax.settle()
            tax.roll(tax_year(days[t]))
        members = [m.isin for m in done.members]
        keep = set(members)
        for isin in [k for k in lots if k not in keep]:
            p = price(isin, t)
            amount = sum(x.quantity for x in lots[isin]) * p
            cost = fee(Side.SELL, amount)
            book_gains(isin, t, p)
            del lots[isin]
            cash += amount - cost
            paid_charges += cost
            orders += 1
        cash -= tax.settle()
        total = cash + sum(
            (sum(x.quantity for x in book) * price(isin, t) for isin, book in lots.items()), ZERO
        )
        slot = total / rule.SLOTS
        want = [isin for isin in members if isin not in lots]
        free = len(want)
        for isin in want:
            p = price(isin, t)
            per = min(slot, cash / max(free, 1))
            quantity = int(per // p) if p > 0 else 0
            while quantity > 0 and quantity * p + fee(Side.BUY, quantity * p) > cash:
                quantity -= 1
            free -= 1
            if quantity < 1:
                continue
            cost = fee(Side.BUY, quantity * p)
            cash -= quantity * p + cost
            paid_charges += cost
            orders += 1
            lots[isin] = [_Lot(quantity, p, t)]
        last = t
    mark(last, e0)
    if tax_year(days[e0]) != tax.year:
        cash -= tax.settle()
        tax.roll(tax_year(days[e0]))
    sold = cash
    final_charges = ZERO
    for isin, book in lots.items():
        p = price(isin, e0)
        amount = sum(x.quantity for x in book) * p
        cost = fee(Side.SELL, amount)
        final_charges += cost
        sold += amount - cost
        book_gains(isin, e0, p)
    tax_before = tax.total
    sold -= tax.settle()
    years = (days[e0] - days[s0]).days / 365.25
    return Walk(
        s0,
        e0,
        values,
        sold,
        paid_charges,
        tax_before,
        paid_charges + final_charges,
        tax.total,
        orders,
        years,
        booked,
    )


def basket(found: History, standings: Mapping[int, Board], s0: int) -> array[float]:
    """The equal weight of each month-end's universe, bought at the next session and held a
    month, valued daily, with no costs: the yardstick for what picking among these stocks adds.
    Values from session `s0`, starting at 1.
    """
    ends = [i for i in rule.month_ends(found.days) if i + 1 >= s0]
    out = array("d")
    level = 1.0
    last = len(found.days) - 1
    for k, a in enumerate(ends):
        b = ends[k + 1] if k + 1 < len(ends) else last - 1
        series = [found.value[found.stock[s.isin]] for s in standings[a].standings]
        start = a + 1
        stop = b + 1
        path = []
        for at in range(start, stop + 1):
            rel = []
            for values in series:
                ratio = values[at] / values[start]
                rel.append(1.0 if math.isnan(ratio) else ratio)
            path.append((sum(rel) / len(rel) if rel else 1.0) * level)
        out.extend(path if stop >= last else path[:-1])
        level = path[-1]
        if stop >= last:
            break
    return out


# ---------------------------------------------------------------- statistics


def a_year(first: float, last: float, start: date, end: date) -> float:
    """The return a year, percent."""
    years = (end - start).days / 365.25
    if years <= 0 or first <= 0:
        return 0.0
    return float(((last / first) ** (1 / years) - 1) * 100)


def worst_fall(values: Sequence[float]) -> float:
    """The largest fall from a high, percent, as a negative number."""
    peak, worst = -math.inf, 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0:
            worst = min(worst, value / peak - 1)
    return worst * 100


def _span(
    days: Sequence[date], s0: int, first: int | None, last: int | None
) -> tuple[int, int] | None:
    """The first and last session of a period inside the record. None when it has under two."""
    inside = [
        k
        for k in range(s0, len(days))
        if (first is None or days[k].year >= first) and (last is None or days[k].year <= last)
    ]
    return (inside[0], inside[-1]) if len(inside) > 1 else None


def _round(value: float, places: int = 2) -> str:
    return f"{value:.{places}f}"


def _rupees(value: Decimal | float) -> str:
    return str(Decimal(repr(value) if isinstance(value, float) else value).quantize(Decimal(1)))


def _year_points(days: Sequence[date], series: Sequence[float], s0: int) -> list[tuple[int, float]]:
    """Each calendar year's return, percent, from the first session to the year's last."""
    ends: list[tuple[int, float]] = []
    for k in range(s0, len(days)):
        if k == len(days) - 1 or days[k + 1].year != days[k].year:
            ends.append((days[k].year, series[k - s0]))
    out = []
    before = series[0]
    for year, value in ends:
        out.append((year, (value / before - 1) * 100))
        before = value
    return out


def index_sold(
    nifty: Sequence[float], days: Sequence[date], s0: int, e0: int, cash: Decimal
) -> Decimal:
    """The Nifty 50 bought on session `s0` and sold and taxed on `e0`."""
    value = cash * Decimal(repr(nifty[e0])) / Decimal(repr(nifty[s0]))
    gain = value - cash
    if rule.long_term(days[s0], days[e0]):
        tax = CESS * LONG_RATE * max(gain - LONG_FREE, ZERO)
    else:
        tax = CESS * SHORT_RATE * max(gain, ZERO)
    return _paise(value - tax)


def _growth(sold: Decimal, cash: Decimal, years: float) -> float:
    if years <= 0 or sold <= 0:
        return -100.0
    return float(((float(sold) / float(cash)) ** (1 / years) - 1) * 100)


@dataclass(frozen=True)
class Inputs:
    history: History
    # The Nifty 50's close on each session, carried forward over a missing one.
    nifty: Sequence[float]
    # A board at every month-end session.
    standings: Mapping[int, Board]
    sectors: Mapping[str, str]


def chart_points(days: Sequence[date], reviews: Sequence[Review], h: History) -> set[int]:
    """The first session of the record, each month's last session after it, and the last."""
    s0 = h.position[reviews[0].trade] if reviews else 0
    last = len(days) - 1
    return {k for k in range(s0, last + 1) if k in (s0, last) or days[k + 1].month != days[k].month}


def record(found: Inputs, reviews: Sequence[Review]) -> dict[str, object]:
    """Every figure the page shows about the rule's past, as JSON. Percents and rupees are
    strings rounded for display.
    """
    days = found.history.days
    h = found.history
    main = money(h, reviews, points=chart_points(days, reviews, h))
    gross = money(h, reviews, costs=False, taxed=False)
    small = money(h, reviews, cash=SMALL_AMOUNT)
    s0, e0 = main.first, main.last
    nifty = [found.nifty[k] / found.nifty[s0] * float(START_AMOUNT) for k in range(s0, e0 + 1)]
    yardstick = basket(h, found.standings, s0)
    series = {
        "rule": list(main.values),
        "gross": list(gross.values),
        "nifty": nifty,
        "basket": list(yardstick),
    }
    periods = []
    for key, first_year, last_year in PERIODS:
        span = _span(days, s0, first_year, last_year)
        if span is None:
            continue
        a, b = span
        periods.append(
            {
                "key": key,
                "from": days[a].isoformat(),
                "to": days[b].isoformat(),
                **{
                    name: _round(a_year(values[a - s0], values[b - s0], days[a], days[b]))
                    for name, values in series.items()
                },
            }
        )
    falls = {name: _round(worst_fall(values)) for name, values in series.items()}
    rule_years = _year_points(days, series["rule"], s0)
    nifty_years = dict(_year_points(days, nifty, s0))
    calendar = [
        {"year": year, "rule": _round(value), "nifty": _round(nifty_years[year])}
        for year, value in rule_years
    ]
    base = Decimal(repr(found.nifty[s0]))
    chart = [
        {
            "day": days[k].isoformat(),
            "rule": _rupees(main.points[k]),
            "nifty": _rupees(START_AMOUNT * Decimal(repr(found.nifty[k])) / base),
        }
        for k in sorted(main.points)
    ]
    nifty_sold = index_sold(found.nifty, days, s0, e0, START_AMOUNT)
    starts = []
    for years in ROLLING_YEARS:
        rows = []
        for k, done in enumerate(reviews):
            end = rule.add_years(done.trade, years)
            if end > days[-1]:
                continue
            ee = max(p for p, d in enumerate(days) if d <= end)
            walked = money(h, reviews, first=k, end=ee, marks=False)
            t = h.position[done.trade]
            rows.append(
                (
                    _growth(walked.sold, START_AMOUNT, years),
                    _growth(
                        index_sold(found.nifty, days, t, ee, START_AMOUNT), START_AMOUNT, years
                    ),
                )
            )
        gaps = [a - b for a, b in rows]
        starts.append(
            {
                "years": years,
                "count": len(rows),
                "in_profit": sum(1 for a, _ in rows if a > 0),
                "ahead": sum(1 for a, b in rows if a > b),
                "median_rule": _round(statistics.median(a for a, _ in rows)) if rows else None,
                "median_nifty": _round(statistics.median(b for _, b in rows)) if rows else None,
                "worst_rule": _round(min(a for a, _ in rows)) if rows else None,
                "worst_nifty": _round(min(b for _, b in rows)) if rows else None,
                "worst_gap": _round(min(gaps)) if rows else None,
                "best_gap": _round(max(gaps)) if rows else None,
            }
        )
    pairs = []
    for months in MONTH_PAIRS:
        walked_reviews = rule.walk(h, found.standings, found.sectors, months=months)
        if not walked_reviews:
            continue
        walked = money(h, walked_reviews)
        a = max(s0, walked.first)
        values = walked.values
        pairs.append(
            {
                "months": list(months),
                "marked": _round(
                    a_year(values[a - walked.first], values[-1], days[a], days[walked.last])
                ),
                "sold": _round(_growth(walked.sold, START_AMOUNT, walked.years)),
                "worst_fall": _round(worst_fall(values)),
                "own": months == rule.SIGNAL_MONTHS,
            }
        )
    small_fall = worst_fall(small.values)
    return {
        "label": "recomputed history",
        "first_trade": days[s0].isoformat(),
        "last_session": days[e0].isoformat(),
        "years": _round(main.years),
        "start_amount": _rupees(START_AMOUNT),
        "reviews": len(reviews),
        "fixes": {
            "ticks": h.fixes.ticks,
            "actions": h.fixes.actions,
            "demergers": h.fixes.demergers,
        },
        "chart": chart,
        "periods": periods,
        "worst_fall": falls,
        "calendar_years": calendar,
        "years_ahead": sum(1 for year, value in rule_years if value > nifty_years[year]),
        "sold": {
            "rule": _rupees(main.sold),
            "rule_pct": _round(_growth(main.sold, START_AMOUNT, main.years)),
            "nifty": _rupees(nifty_sold),
            "nifty_pct": _round(_growth(nifty_sold, START_AMOUNT, main.years)),
        },
        "charges_before_final": _rupees(main.charges_before),
        "tax_before_final": _rupees(main.tax_before),
        "charges_total": _rupees(main.charges_total),
        "tax_total": _rupees(main.tax_total),
        "orders": main.orders,
        "orders_a_year": _round(main.orders / main.years, 1) if main.years > 0 else "0",
        "starts": starts,
        "month_pairs": pairs,
        "small": {
            "amount": _rupees(SMALL_AMOUNT),
            "marked_pct": _round(a_year(small.values[0], small.values[-1], days[s0], days[e0])),
            "sold": _rupees(small.sold),
            "sold_pct": _round(_growth(small.sold, SMALL_AMOUNT, small.years)),
            "charges_before_final": _rupees(small.charges_before),
            "charges_total": _rupees(small.charges_total),
            "tax_total": _rupees(small.tax_total),
            "worst_fall": _round(small_fall),
            "fell_to": _rupees(SMALL_AMOUNT * (1 + Decimal(repr(small_fall)) / 100)),
        },
    }


def caveats(figures: Mapping[str, Any]) -> list[str]:
    """What the record cannot show, in plain words, with its own figures."""
    pairs = figures["month_pairs"]
    low = min((p["marked"] for p in pairs), key=float, default=None)
    high = max((p["marked"] for p in pairs), key=float, default=None)
    five = next((s for s in figures["starts"] if s["years"] == 5), None)
    small = figures["small"]
    slot = Decimal(small["amount"]) / rule.SLOTS
    fixes = figures["fixes"]
    lines = [
        "The record is a replay on stocks that are in the Nifty 500 today, and it uses today's "
        "members for every past year. Companies that collapsed and left the index are missing, "
        "so real falls would have been deeper and real returns lower. The gap grows with the "
        "number of stocks the rule picks from, and it is larger for a rule that buys what has "
        "risen.",
        "Measured on 27 Nov 2026: a copy of NSE's Nifty200 Momentum 30 index built on the 200 "
        "most traded of today's members made about 25% a year from August 2020, where the real "
        "index made about 15%, no more than the Nifty 500. Read every figure here with that "
        "gap in mind.",
        "Prices leave out dividends, for the rule and for the Nifty 50 alike.",
        "Today's tax law is applied to every year, with the whole ₹1.25 lakh allowance for "
        "long-term gains given to this rule. The rule uses the allowance every year, while the "
        "index holding uses it once at the end, which flatters the sold-and-taxed comparison.",
        "There is one history, and the rule was chosen after seeing it.",
    ]
    if five is not None and five["count"]:
        lines.append(
            f"The starts overlap, so {five['ahead']} of {five['count']} five-year starts ahead is "
            "far fewer independent tests than it sounds."
        )
    if low is not None and high is not None:
        lines.append(
            f"Review timing alone moved the result between {float(low):.1f}% and "
            f"{float(high):.1f}% a year, depending on which two months the reviews fall in."
        )
    lines += [
        "Nothing in the rule limits how far the book can fall. Selling when the market broke "
        "its trend, and stop-losses, were tested on 27 Nov 2026 and cost more than they saved.",
        "The rule has no live record. Every figure here is a replay.",
        f"Today a ₹{_indian(Decimal(small['amount']))} book skips any share that costs more "
        f"than a ₹{_indian(slot)} slot, and fixed charges are a larger share of each order. The "
        "replay judges that on adjusted prices, so its small book is only a rough guide.",
        "The list's one-year test uses the model's entry date. For a stock that left, the page "
        "reads your own buy dates from your imported trades when they account for the shares "
        "Groww shows; without them, check your buy date in Groww before a sale.",
        "Running Fund picks and this rule in one Groww account needs a decision on which rule "
        "owns a stock both name.",
        "A one-day fall beyond 45% or rise beyond 100% that is not a known real move is taken "
        "as a corporate action nobody adjusted and scaled out of every earlier close. A real "
        "crash that large does not show in the record at all: a stock held through it shows no "
        "loss that day. The stock is then kept out of the rule for a year.",
        "Old prices are Upstox's, adjusted for every later split and bonus, so the replay cannot "
        "size an order on the price of the day. A share that cost more than a slot at the time "
        "can look affordable in the replay, so a small book's record may hold shares it could "
        "not have bought.",
        f"The closes were cleaned before use: {fixes['ticks']} bad ticks undone, "
        f"{fixes['actions']} unadjusted corporate actions adjusted, and {fixes['demergers']} "
        "confirmed demergers adjusted by their cost share.",
    ]
    return lines


def _indian(amount: Decimal) -> str:
    """Rupees in the Indian grouping, whole rupees."""
    digits = str(amount.quantize(Decimal(1)))
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail]) if groups else tail
