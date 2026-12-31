"""Every word an alert says: its headline and what to consider, fixed per type and never an
order, and the figures Telegram shows under them. The inbox formats the figures itself from the
stored detail.
"""

from typing import assert_never

from alphapulse.alerts.detail import Alert, BigMove, BuyBlocked, DropOutRisk, StopMet
from alphapulse.picks.digest import inr


def headline(alert: Alert) -> str:
    match alert:
        case StopMet(symbol=s, shares=0):
            return f"{s} met its stop at the close, but its sale waits"
        case StopMet(symbol=s):
            return f"{s} met its stop at the close, so Today sells it"
        case DropOutRisk(symbol=s, near_rank=True):
            return f"{s}'s rank is nearing Today's sell rank"
        case DropOutRisk(symbol=s):
            return f"{s} is nearing the edge of the most traded stocks"
        case BigMove(symbol=s, circuit="upper"):
            return f"{s} hit its upper circuit"
        case BigMove(symbol=s, circuit="lower"):
            return f"{s} hit its lower circuit"
        case BigMove(symbol=s, change_pct=change):
            return f"{s} is {'up' if change is not None and change > 0 else 'down'} sharply today"
        case BuyBlocked(symbol=s):
            return f"{s}, a top Today buy, waits for a slot"
        case other:
            assert_never(other)


def action(alert: Alert) -> str:
    match alert:
        case StopMet(shares=0):
            return (
                "Its close and its 50-day average are both under its 200-day average, Today's "
                "exit. The sale waits until its young winners turn long-term; Today shows when."
            )
        case StopMet():
            return (
                "Its close and its 50-day average are both under its 200-day average, Today's "
                "exit. Today lists the sale for this session; check it and place it yourself."
            )
        case DropOutRisk():
            return (
                "Nothing to do yet: Today still keeps it. Today sells a holding whose rank falls "
                "past the sell rank or that leaves the pool of most traded stocks."
            )
        case BigMove():
            return (
                "Information only, with no call: Today's calls do not change during the session. "
                "Read the news on it before you decide anything."
            )
        case BuyBlocked():
            return (
                "Every slot is taken, so Today's call is to wait. To take it anyway you would add "
                "fresh money for one more stock than the rule keeps. The alert says what that "
                "costs; AlphaPulse cannot see your cash, so it takes none off."
            )
        case other:
            assert_never(other)


def figures(alert: Alert) -> str:
    """The day the alert is about and its numbers, for Telegram. A message can go out up to a
    day late, when its headline's "today" is over.
    """
    day = alert.day if isinstance(alert, BigMove) else alert.trade_date
    return f"{day.day} {day:%b %Y}. {_numbers(alert)}"


def _numbers(alert: Alert) -> str:
    match alert:
        case StopMet():
            sold = f"Today sells {alert.shares:,} shares." if alert.shares else "The sale waits."
            return (
                f"Close {inr(alert.close, 2)}, 50-day {inr(alert.ema50, 2)}, 200-day "
                f"{inr(alert.ema200, 2)}. {sold}"
            )
        case DropOutRisk():
            parts = []
            if alert.rank is not None:
                parts.append(f"Rank {alert.rank}, sold past {alert.sell_rank}.")
            if alert.traded_place is not None:
                parts.append(f"{alert.traded_place} of {alert.pool} by traded value.")
            return " ".join(parts)
        case BigMove(previous_close=previous):
            if previous is None:
                return f"{inr(alert.price, 2)}. Its previous close is not known."
            return (
                f"{inr(alert.price, 2)}, {alert.change_pct:+}% from the previous close of "
                f"{inr(previous, 2)}."
            )
        case BuyBlocked():
            return (
                f"Rank {alert.rank}. About {inr(alert.money_needed)} of fresh money buys "
                f"{alert.shares:,} shares at the {inr(alert.limit, 2)} limit, with charges."
            )
        case other:
            assert_never(other)
