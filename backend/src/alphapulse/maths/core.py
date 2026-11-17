"""Shared numeric context, input validation and the result shape for the maths package."""

import functools
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from types import MappingProxyType

CONTEXT = Context(
    prec=28,
    rounding=ROUND_HALF_EVEN,
    Emin=-999_999,
    Emax=999_999,
    capitals=1,
    clamp=0,
    flags=[],
    traps=[InvalidOperation, DivisionByZero, Overflow],
)


def fixed_context[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Run `fn` in `CONTEXT` whatever the caller's ambient decimal context is."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with localcontext(CONTEXT):
            return fn(*args, **kwargs)

    return wrapper


class BadInputError(ValueError):
    """A bar or parameter the maths refuses to guess about (NaN, infinity, high below low)."""


def _empty() -> Mapping[str, Decimal]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class Reading:
    """One computed figure with the working behind it.

    `value` is None while the indicator is warming up or undefined for the inputs. `inputs` names
    every quantity the last step used, including the previous state and the parameters, so the
    "How was this calculated" drawer can show the working without recomputing.
    """

    value: Decimal | None
    inputs: Mapping[str, Decimal] = field(default_factory=_empty)

    @classmethod
    def of(cls, value: Decimal | None, **inputs: Decimal) -> "Reading":
        return cls(value, MappingProxyType(inputs))


@dataclass(frozen=True, slots=True)
class Bar:
    high: Decimal
    low: Decimal
    close: Decimal

    def __post_init__(self) -> None:
        for name, price in (("high", self.high), ("low", self.low), ("close", self.close)):
            require_finite(price, name)
        if not self.low <= self.close <= self.high:
            raise BadInputError(f"bar violates low <= close <= high: {self}")


def require_finite(value: Decimal, name: str) -> Decimal:
    if not value.is_finite():
        raise BadInputError(f"{name} must be finite, got {value}")
    return value


def require_period(period: int, name: str = "period") -> int:
    if period < 1:
        raise BadInputError(f"{name} must be at least 1, got {period}")
    return period


def fold[S, X, R](step: Callable[[S, X], tuple[S, R]], state: S, items: Iterable[X]) -> list[R]:
    """Batch form of an incremental step: feed `items` through `step` and collect the readings."""
    readings: list[R] = []
    for item in items:
        state, reading = step(state, item)
        readings.append(reading)
    return readings
