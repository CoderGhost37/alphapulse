"""What an alert suggestion found, as its `detail` column stores it. Money and prices are
`Decimal`, which the column and every payload carry as strings.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from alphapulse.live import CircuitSide


class AlertType(StrEnum):
    STOP_MET = "stop_met"
    DROP_OUT_RISK = "drop_out_risk"
    BIG_MOVE = "big_move"
    BUY_BLOCKED = "buy_blocked"


# Sent on the Grok Bot channel as they are built. The others wait for the evening digest.
URGENT = frozenset({AlertType.STOP_MET, AlertType.BIG_MOVE})


class _Detail(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    isin: str
    symbol: str
    name: str


class StopMet(_Detail):
    """A holding's trend turned down at the close: Today v2's exit, so the day's calls sell it."""

    alert: Literal["stop_met"] = "stop_met"
    trade_date: date
    prices_session: date
    close: Decimal
    ema50: Decimal
    ema200: Decimal
    rank: int | None
    held: Decimal
    # The shares the day's sale sells, 0 when every share that could go waits to turn long-term.
    shares: int


class DropOutRisk(_Detail):
    """A holding came near an exit the rank or the pool sets, without reaching it."""

    alert: Literal["drop_out_risk"] = "drop_out_risk"
    trade_date: date
    prices_session: date
    rank: int | None
    sell_rank: int
    watch_rank: int
    # Its place in the pool by traded value, 1 the most traded, and the pool's size. None in
    # days built before the place was stored.
    traded_place: int | None
    pool: int
    near_rank: bool
    near_pool_edge: bool


class BigMove(_Detail):
    """A holding moved far from the previous close during the session. Information, no call."""

    alert: Literal["big_move"] = "big_move"
    day: date
    price: Decimal
    # None only for a stock at a circuit limit whose previous close the feed did not give.
    previous_close: Decimal | None
    # Percent from the previous close, to two places. None when that is.
    change_pct: Decimal | None
    threshold_pct: Decimal
    circuit: CircuitSide | None = None

    @model_validator(mode="after")
    def says_something(self) -> Self:
        if (self.previous_close is None) != (self.change_pct is None):
            raise ValueError("the previous close and the change are known together")
        if self.change_pct is None and self.circuit is None:
            raise ValueError("a move needs its change or a circuit limit")
        return self


class BuyBlocked(_Detail):
    """A top-ranked Today buy that waits because every slot is taken."""

    alert: Literal["buy_blocked"] = "buy_blocked"
    trade_date: date
    rank: int
    # The `BuyLater` the day gave it.
    why: str
    limit: Decimal
    shares: int
    # What one more slot of it costs at the limit, with Groww's buy charges. His own cash is not
    # known, so none is taken off.
    money_needed: Decimal
    slots: int


# The alerts a stored Today day raises.
DayAlert = StopMet | DropOutRisk | BuyBlocked
Alert = Annotated[StopMet | DropOutRisk | BigMove | BuyBlocked, Field(discriminator="alert")]
ALERT: TypeAdapter[Alert] = TypeAdapter(Alert)


def alert_type(alert: Alert) -> AlertType:
    return AlertType(alert.alert)


def key(alert: Alert) -> str:
    """One alert per event per IST day: the type, the day and the stock, and for a stock at a
    circuit limit, which one, since it may have made a big move before it got there.
    """
    if isinstance(alert, BigMove):
        side = "" if alert.circuit is None else f":{alert.circuit}"
        return f"alert:{alert.alert}:{alert.day.isoformat()}:{alert.isin}{side}"
    return day_key(alert, alert.trade_date)


def day_key(alert: DayAlert, trade_date: date) -> str:
    """The key the alert has, or would have had, on the stored day of `trade_date`."""
    return f"alert:{alert.alert}:{trade_date.isoformat()}:{alert.isin}"


def says_more(alert: DayAlert, before: DayAlert) -> bool:
    """Whether the alert tells him something the same alert of an earlier stored day did not.
    Its going on is no news. A second reason is, and so are shares of a sale that could not go
    then: more than that day's sale has left once the shares he sold since are taken off.
    """
    match alert, before:
        case StopMet(), StopMet():
            sold = max(Decimal(0), before.held - alert.held)
            return alert.shares > max(Decimal(0), before.shares - sold)
        case DropOutRisk(), DropOutRisk():
            return (alert.near_rank and not before.near_rank) or (
                alert.near_pool_edge and not before.near_pool_edge
            )
        case BuyBlocked(), BuyBlocked():
            return False
        case _:
            return True
