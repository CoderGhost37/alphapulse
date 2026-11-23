"""The monthly fund picks message: what a `fund_picks` suggestion froze when it was built, and
its Telegram wording. The inbox and Telegram show what was said that day, while Today moves
with prices and his holdings.
"""

import calendar
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from alphapulse.picks import method
from alphapulse.picks.method import Add, BelowOneShare, Buy, Hold, Keep, Sell, Shares, Trim
from alphapulse.picks.read import Today

# One Telegram message stays short enough to read on a phone.
LINES_SHOWN = 12
MONEY = Decimal("0.0001")
HEADINGS = {"sell": "Sell", "trim": "Trim", "buy": "Buy", "add": "Add"}


class PicksDigestLine(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    action: Literal["sell", "trim", "buy", "add"]
    isin: str
    # The symbol when there is one.
    name: str
    # Whole shares. None for a buy that could not be sized.
    shares: Decimal | None
    # Shares at the last close, or a buy's target when it could not be sized.
    amount: Decimal | None
    close: Decimal | None
    # A buy's or add's ceiling: the fund month's high.
    up_to: Decimal | None
    # Whether the close is at or under up_to.
    within: bool | None


class PicksDigest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    message: Literal["digest"]
    month: date
    # Of the month file it was built from.
    file_sha256: str
    previous_month: date | None
    schemes_read: int
    schemes_expected: int
    entered: list[str]
    left: list[str]
    holdings_as_of: date | None
    # Every action, holds and kept ones included.
    counts: dict[str, int]
    # Every sell, trim, buy and add, in Today's order.
    lines: list[PicksDigestLine]

    def waiting(self) -> frozenset[str]:
        """ISINs it told him to wait on: a buy or add whose close was above the month's high."""
        return frozenset(
            line.isin
            for line in self.lines
            if line.action in ("buy", "add") and line.within is False
        )


def _label(name: str, symbol: str | None) -> str:
    return symbol or name


def _line(today: Today, action: method.Action) -> PicksDigestLine | None:
    context = today.context

    def ceiling(
        instrument_id: int | None, close: Decimal | None
    ) -> tuple[Decimal | None, bool | None]:
        found = None if instrument_id is None else context.month_ranges.get(instrument_id)
        high = None if found is None else found.high
        return high, method.within_range(close, high)

    match action:
        case Sell(held=held):
            close = None if held.close is None else held.close.price
            return PicksDigestLine(
                action="sell",
                isin=held.isin,
                name=_label(held.name, held.symbol),
                shares=held.quantity,
                amount=None if held.value is None else held.value.quantize(MONEY),
                close=close,
                up_to=None,
                within=None,
            )
        case Trim(pick=pick, shares=shares):
            stock = pick.ranked.stock
            return PicksDigestLine(
                action="trim",
                isin=stock.isin,
                name=_label(stock.name, stock.symbol),
                shares=Decimal(shares.count),
                amount=shares.amount.quantize(MONEY),
                close=shares.close.price,
                up_to=None,
                within=None,
            )
        case Add(pick=pick, shares=shares):
            stock = pick.ranked.stock
            up_to, within = ceiling(stock.instrument_id, shares.close.price)
            return PicksDigestLine(
                action="add",
                isin=stock.isin,
                name=_label(stock.name, stock.symbol),
                shares=Decimal(shares.count),
                amount=shares.amount.quantize(MONEY),
                close=shares.close.price,
                up_to=up_to,
                within=within,
            )
        case Buy(pick=pick, target_value=target, sizing=sizing):
            if target is None:
                return None
            stock = pick.ranked.stock
            close = sizing.close.price if isinstance(sizing, Shares | BelowOneShare) else None
            up_to, within = ceiling(stock.instrument_id, close)
            return PicksDigestLine(
                action="buy",
                isin=stock.isin,
                name=_label(stock.name, stock.symbol),
                shares=Decimal(sizing.count) if isinstance(sizing, Shares) else None,
                amount=(sizing.amount if isinstance(sizing, Shares) else target).quantize(MONEY),
                close=close,
                up_to=up_to,
                within=within,
            )
        case Hold() | Keep():
            return None


def digest(today: Today) -> PicksDigest:
    month = today.consensus.month
    counts = dict.fromkeys(("sell", "trim", "buy", "add", "hold", "keep"), 0)
    for action in today.advice.actions:
        counts[type(action).__name__.lower()] += 1
    return PicksDigest(
        message="digest",
        month=month.month,
        file_sha256=month.file_sha256,
        previous_month=month.previous_month,
        schemes_read=month.schemes_read,
        schemes_expected=month.schemes_expected,
        entered=[_label(r.stock.name, r.stock.symbol) for r in today.consensus.entered()],
        left=[_label(r.stock.name, r.stock.symbol) for r in today.consensus.left()],
        holdings_as_of=today.holdings_as_of,
        counts=counts,
        lines=[line for a in today.advice.actions if (line := _line(today, a)) is not None],
    )


def inr(value: Decimal, places: int = 0) -> str:
    """Rupees with Indian digit grouping, such as ₹12,34,567. The only backend place that words
    a rupee figure, for Telegram, which has no frontend formatter.
    """
    rounded = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    whole, _, fraction = f"{abs(rounded):f}".partition(".")
    head, groups = whole[:-3], [whole[-3:]]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    sign = "-" if rounded < 0 else ""
    return f"{sign}₹{','.join(groups)}" + (f".{fraction}" if fraction else "")


def month_name(day: date) -> str:
    return f"{calendar.month_name[day.month]} {day.year}"


def _shares(count: Decimal) -> str:
    whole = count.normalize()
    return f"{whole:f} {'share' if whole == 1 else 'shares'}"


def _words(line: PicksDigestLine) -> str:
    about = "" if line.amount is None else f"about {inr(line.amount)}"
    match line.action:
        case "sell" | "trim":
            shares = "" if line.shares is None else f" ({_shares(line.shares)})"
            price = "" if line.close is None else f", {about}{shares}"
            return f"{line.name} at the market{price or shares}."
        case "buy" | "add":
            ceiling = "" if line.up_to is None else f" up to {inr(line.up_to, 2)}"
            if line.close is None:
                return f"{line.name}{ceiling}, {about}. No price on file yet."
            if line.shares is None:
                return (
                    f"{line.name}{ceiling}: one share at {inr(line.close, 2)} is more than its "
                    f"{inr(line.amount or Decimal(0))} share."
                )
            wait = ", wait for it" if line.within is False else ""
            now = f"Last close {inr(line.close, 2)}{wait}."
            return f"{line.name}{ceiling}, {about} ({_shares(line.shares)}). {now}"


def telegram_body(detail: PicksDigest) -> list[str]:
    """The message's middle paragraphs. At most LINES_SHOWN order lines, then "and N more"."""
    compared = (
        f"compared with {month_name(detail.previous_month)}"
        if detail.previous_month
        else "the first month on file"
    )
    paragraphs = [
        f"{detail.schemes_read} of {detail.schemes_expected} fund schemes read, {compared}."
    ]
    changes = [
        *([f"New on the list: {', '.join(detail.entered)}"] if detail.entered else []),
        *([f"Off the list: {', '.join(detail.left)}"] if detail.left else []),
    ]
    if changes:
        paragraphs.append("\n".join(changes))
    if detail.holdings_as_of is None:
        paragraphs.append("Groww holdings are not synced yet, so there are no share counts.")
        return paragraphs
    on = detail.holdings_as_of
    paragraphs.append(
        f"For your stocks as Groww had them on {on.day} {calendar.month_abbr[on.month]} {on.year}:"
    )
    shown = detail.lines[:LINES_SHOWN]
    for action, heading in HEADINGS.items():
        group = [f"- {_words(line)}" for line in shown if line.action == action]
        if group:
            paragraphs.append("\n".join([heading, *group]))
    tail = []
    if len(detail.lines) > LINES_SHOWN:
        tail.append(f"and {len(detail.lines) - LINES_SHOWN} more")
    steady = detail.counts.get("hold", 0) + detail.counts.get("keep", 0)
    if steady:
        tail.append(f"{steady} {'holding needs' if steady == 1 else 'holdings need'} no change.")
    if not detail.lines:
        tail.insert(0, "Nothing to buy or sell.")
    if tail:
        paragraphs.append("\n".join(tail))
    return paragraphs
