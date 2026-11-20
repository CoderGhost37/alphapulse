"""Upstox's daily FII and DII buying and selling, parsed into one row per day and segment.

`GET /v2/market/fii` and `/v2/market/dii` with `data_type=NSE_EQ|CASH&interval=1D` send `data`
as a map from the segment to a list of rows, newest first, each with `time_stamp` (epoch
milliseconds at IST midnight of the session), `buy_amount`, `sell_amount` and contract and open
interest fields that are 0 for cash. The docs say the amounts are in rupees, but they are in
crore: the FII cash buy on 20 Nov 2026 is 23,596.4. A call returns the 30 sessions up to and
including `from`, or up to the latest session without it, and history starts on 1 Apr 2026
(measured 21 Nov 2026).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from alphapulse.clock import IST

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class FlowRow:
    day: date
    segment: str
    buy: Decimal
    sell: Decimal

    @property
    def net(self) -> Decimal:
        return self.buy - self.sell


def _amount(row: Mapping[str, object], name: str) -> Decimal:
    value = row.get(name)
    if isinstance(value, bool) or not isinstance(value, Decimal | int):
        raise ValueError(f"{name} {value!r} is not a number")
    if value < 0:
        raise ValueError(f"{name} {value} is below 0")
    return Decimal(value)


def _day(value: object) -> date:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"time_stamp {value!r} is not epoch milliseconds")
    local = (_EPOCH + timedelta(milliseconds=value)).astimezone(IST)
    if local.time() != time(0):
        raise ValueError(f"time_stamp {value} is not at IST midnight")
    return local.date()


def parse_flows(data: object) -> tuple[FlowRow, ...]:
    """Every row in `data`, oldest first. A segment that names a day twice is refused."""
    if not isinstance(data, dict):
        raise ValueError("data is not a map of segments")
    rows: dict[tuple[str, date], FlowRow] = {}
    for segment, entries in data.items():
        if not isinstance(segment, str) or not segment:
            raise ValueError(f"segment {segment!r} is not text")
        if not isinstance(entries, list):
            raise ValueError(f"{segment} is not a list of rows")
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError(f"{segment} has a row {entry!r}")
            day = _day(entry.get("time_stamp"))
            if (segment, day) in rows:
                raise ValueError(f"{segment} sends {day} twice")
            rows[segment, day] = FlowRow(
                day, segment, _amount(entry, "buy_amount"), _amount(entry, "sell_amount")
            )
    return tuple(sorted(rows.values(), key=lambda row: (row.day, row.segment)))
