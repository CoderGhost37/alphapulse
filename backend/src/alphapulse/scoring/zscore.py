"""Robust Z-scores, across sectors or against a sector's own history, and the weighted
composite, in exact decimals.

A factor's usable values, or one sector's own past values, give a center, their median, and a
scale, 1.4826 times the median absolute deviation. When more than half the values sit on the
median that deviation is 0, which is the normal state of a sparse factor such as the macro
tailwind, so the scale falls back to 1.253314 times the mean absolute deviation. Each Z is
clipped at ±3.

Center and scale are rounded to 12 places before any Z uses them, and each Z and contribution
is rounded half-even to 4 places once, so a stored run can be recomputed from its own rows. The
composite is the sum of the rounded contributions, so it can differ from the unrounded weighted
mean by up to half a unit in the 4th place per factor.
"""

import decimal
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from alphapulse.models.enums import Factor, FactorRunStatus, ScaleRule

# With four values the MAD is the gap between two of them, which is no robust scale.
MIN_VALUES = 5
# Two years of months, so a sector's own history spans more than one results season.
MIN_HISTORY = 24
MAD_SCALE = Decimal("1.4826")
MEAN_AD_SCALE = Decimal("1.253314")
CLIP = Decimal(3)
Z_PLACES = Decimal("0.0001")
STAT_PLACES = Decimal("0.000000000001")
_PRECISION = 60


@dataclass(frozen=True)
class Spread:
    """The center and scale a Z is measured from, or why there are none."""

    status: FactorRunStatus
    scale_rule: ScaleRule | None
    center: Decimal | None
    scale: Decimal | None
    count: int


@dataclass(frozen=True)
class Weighted:
    contributions: Mapping[Factor, Decimal]
    composite: Decimal | None
    weight_used: Decimal
    factors_used: int


def _round(value: Decimal, places: Decimal) -> Decimal:
    return value.quantize(places, rounding=decimal.ROUND_HALF_EVEN) + 0


def _median(values: Sequence[Decimal]) -> Decimal:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _spread(values: Sequence[Decimal], minimum: int) -> Spread:
    count = len(values)
    if count < minimum:
        return Spread(FactorRunStatus.TOO_FEW, None, None, None, count)
    with decimal.localcontext(prec=_PRECISION):
        center = _round(_median(values), STAT_PLACES)
        deviations = [abs(value - center) for value in values]
        mad = _median(deviations)
        if mad > 0:
            rule, scale = ScaleRule.MAD, MAD_SCALE * mad
        else:
            rule, scale = ScaleRule.MEAN_AD, MEAN_AD_SCALE * sum(deviations) / count
        scale = _round(scale, STAT_PLACES)
    if scale == 0:
        return Spread(FactorRunStatus.NO_SPREAD, None, None, None, count)
    return Spread(FactorRunStatus.SCORED, rule, center, scale, count)


def cross_section(values: Sequence[Decimal]) -> Spread:
    """One factor's usable values across sectors on one date."""
    return _spread(values, MIN_VALUES)


def own_history(history: Sequence[Decimal]) -> Spread:
    """One sector's past values of a factor, not including the one being scored."""
    return _spread(history, MIN_HISTORY)


def stat(value: Decimal) -> Decimal:
    with decimal.localcontext(prec=_PRECISION):
        return _round(value, STAT_PLACES)


def unclipped_z(raw: Decimal, center: Decimal, scale: Decimal) -> Decimal:
    with decimal.localcontext(prec=_PRECISION):
        return _round((raw - center) / scale, Z_PLACES)


def z_score(raw: Decimal, center: Decimal, scale: Decimal) -> Decimal:
    with decimal.localcontext(prec=_PRECISION):
        return _round(max(-CLIP, min(CLIP, (raw - center) / scale)), Z_PLACES)


def weigh(zs: Mapping[Factor, Decimal], weights: Mapping[Factor, Decimal]) -> Weighted:
    """Sum of weight * Z over sum of weight, for the factors with a Z and a weight above 0. A
    factor with no Z is left out and the other weights rescale; a factor weighted 0 is off.
    """
    used = {factor: weights[factor] for factor in zs if weights[factor] > 0}
    weight_used = sum(used.values(), Decimal(0))
    with decimal.localcontext(prec=_PRECISION):
        contributions = {
            factor: _round(
                used[factor] * z / weight_used if factor in used else Decimal(0), Z_PLACES
            )
            for factor, z in zs.items()
        }
    composite = sum(contributions.values(), Decimal(0)) if used else None
    return Weighted(contributions, composite, weight_used, len(used))
