"""XIRR, the money-weighted annualised return of dated cash flows.

Convention. The rate r solves the sum over flows of amount_i / (1 + r) ** ((date_i - date_0) / 365)
equal to zero. Time is the actual number of calendar days divided by 365, with no leap-year
adjustment, which is what spreadsheet XIRR does (Excel, LibreOffice and Google Sheets). Investments
are negative and money received, including the current value of a holding, is positive. The root is
independent of which date is date_0, so flows may arrive in any order.

Method. Substituting x = ln(1 + r) makes every term amount_i * exp(-t_i * x), defined for all real
x and so for every r above -100%. The function is scanned on a fixed grid of x covering the rate
bounds and every sign change is refined by bisection, which cannot leave its bracket. There is no
Newton step, so there is no divergence and no dependence on a starting guess.

Outcomes are explicit result types rather than a number or an exception:

- `XirrConverged`: exactly one root found. `rate` is a fraction (1 is 100%) quantised to 1e-10 and
  `npv_residual` is the sum at that rate, so the caller can see how close to zero it is.
- `XirrNoSignChange`: all flows are inflows or all outflows (after netting flows that share a
  date), so no rate exists.
- `XirrNoRoot`: flows of both signs but no root inside the bounds, such as a gain of 1e20 in a day.
- `XirrMultipleRoots`: more than one root, which happens when the flows change sign more than once
  (invest, withdraw, invest again). Any single answer would be a guess, so all are returned.

When the flows, in date order, change sign exactly once, Descartes' rule of signs allows at most one
root, so the two ends of the bracket are enough and the scan is skipped.

Roots closer together than one grid step (about 26% apart in 1 + r) can be missed or merged.
"""

import itertools
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from alphapulse.maths.core import BadInputError, fixed_context, require_finite

DAYS_PER_YEAR = Decimal(365)
DEFAULT_LOWER = Decimal("-0.9999999")
DEFAULT_UPPER = Decimal(1_000_000)
GRID_STEPS = 256
X_TOLERANCE = Decimal("1e-15")
MAX_BISECTIONS = 200
RATE_QUANTUM = Decimal("1e-10")


@dataclass(frozen=True, slots=True)
class CashFlow:
    """`amount` is negative for money put in and positive for money received."""

    on: date
    amount: Decimal


@dataclass(frozen=True, slots=True)
class XirrConverged:
    rate: Decimal
    npv_residual: Decimal


@dataclass(frozen=True, slots=True)
class XirrNoSignChange:
    pass


@dataclass(frozen=True, slots=True)
class XirrNoRoot:
    lower: Decimal
    upper: Decimal


@dataclass(frozen=True, slots=True)
class XirrMultipleRoots:
    rates: tuple[Decimal, ...]


type XirrResult = XirrConverged | XirrNoSignChange | XirrNoRoot | XirrMultipleRoots


def _net_by_date(flows: Iterable[CashFlow]) -> dict[date, Decimal]:
    net: dict[date, Decimal] = defaultdict(Decimal)
    for flow in flows:
        require_finite(flow.amount, "amount")
        net[flow.on] += flow.amount
    return {on: net[on] for on in sorted(net) if net[on] != 0}


def _bisect(f: Callable[[Decimal], Decimal], low: Decimal, high: Decimal) -> Decimal:
    f_low = f(low)
    for _ in range(MAX_BISECTIONS):
        if high - low <= X_TOLERANCE:
            break
        mid = (low + high) / 2
        f_mid = f(mid)
        if f_mid == 0:
            return mid
        if (f_mid > 0) == (f_low > 0):
            low, f_low = mid, f_mid
        else:
            high = mid
    return (low + high) / 2


@fixed_context
def xirr(
    flows: Iterable[CashFlow],
    lower: Decimal = DEFAULT_LOWER,
    upper: Decimal = DEFAULT_UPPER,
) -> XirrResult:
    """The annualised rate that discounts `flows` to zero, searched between `lower` and `upper`."""
    if not -1 < lower < upper:
        raise BadInputError(f"need -1 < lower < upper, got {lower} and {upper}")
    net = _net_by_date(flows)
    if not any(amount > 0 for amount in net.values()) or not any(
        amount < 0 for amount in net.values()
    ):
        return XirrNoSignChange()

    start = min(net)
    years = [(Decimal((on - start).days) / DAYS_PER_YEAR, amount) for on, amount in net.items()]

    def npv(x: Decimal) -> Decimal:
        return sum((amount * (-t * x).exp() for t, amount in years), Decimal(0))

    x_low = (1 + lower).ln()
    x_high = (1 + upper).ln()
    amounts = list(net.values())
    sign_changes = sum((p > 0) != (q > 0) for p, q in itertools.pairwise(amounts))
    steps = 1 if sign_changes == 1 else GRID_STEPS
    grid = [x_low + (x_high - x_low) * i / steps for i in range(steps + 1)]
    values = [npv(x) for x in grid]

    roots: list[Decimal] = []
    for i, value in enumerate(values):
        if value == 0:
            roots.append(grid[i])
        elif i > 0 and values[i - 1] != 0 and (value > 0) != (values[i - 1] > 0):
            roots.append(_bisect(npv, grid[i - 1], grid[i]))

    if not roots:
        return XirrNoRoot(lower, upper)
    rates = tuple((x.exp() - 1).quantize(RATE_QUANTUM) for x in roots)
    if len(rates) > 1:
        return XirrMultipleRoots(rates)
    return XirrConverged(rates[0], npv((1 + rates[0]).ln()))
