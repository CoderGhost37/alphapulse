"""Which good price alerts are due, as a pure function of today's advice, the fund month's
price range and the live quotes.

Only a pick he would buy or add today, sized by the same `advise` as the Today screen, and only
from a fresh trade in today's session. It fires once per stock and fund month: `sent` holds the
keys already stored.
"""

from collections.abc import Mapping, Set
from datetime import date, datetime, timedelta
from typing import Literal

from alphapulse.clock import IST
from alphapulse.live import Quote, Symbol
from alphapulse.market_calendar import Calendar
from alphapulse.picks.message import PicksGoodPrice, price_key
from alphapulse.picks.method import Add, Advice, Buy, Shares
from alphapulse.picks.read import MonthRange

# The job samples once a minute, so a trade must stay fresh for longer than the gap between
# two runs, or a quiet minute hides a price that still stands.
FRESH = timedelta(seconds=90)


def _fresh(quote: Quote, calendar: Calendar, now: datetime) -> datetime | None:
    """The trade's time when it is within FRESH of `now` and in today's session. No upper
    bound: a trade the feed wrote after the job's start is fresher still.
    """
    at = quote.traded_at
    if at is None or at < now - FRESH:
        return None
    session = calendar.session_at(at)
    if session is None or session.day != now.astimezone(IST).date():
        return None
    return at


def due(
    month: date,
    advice: Advice,
    ranges: Mapping[int, MonthRange],
    quotes: Mapping[Symbol, Quote],
    calendar: Calendar,
    now: datetime,
    sent: Set[str],
) -> list[PicksGoodPrice]:
    found: list[PicksGoodPrice] = []
    for action in advice.actions:
        match action:
            case Buy(pick=pick, sizing=Shares(count=count)):
                verb: Literal["buy", "add"] = "buy"
            case Add(pick=pick, shares=Shares(count=count)):
                verb = "add"
            case _:
                continue
        stock = pick.ranked.stock
        span = None if stock.instrument_id is None else ranges.get(stock.instrument_id)
        quote = quotes.get(Symbol("isin", stock.isin))
        if span is None or quote is None or quote.price > span.low:
            continue
        at = _fresh(quote, calendar, now)
        if at is None or price_key(month, stock.isin) in sent:
            continue
        found.append(
            PicksGoodPrice(
                message="good_price",
                month=month,
                isin=stock.isin,
                name=stock.name,
                action=verb,
                price=quote.price,
                traded_at=at,
                shares=count,
                amount=count * quote.price,
                month_low=span.low,
            )
        )
    return found
