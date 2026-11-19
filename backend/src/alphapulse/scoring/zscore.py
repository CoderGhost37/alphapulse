"""Robust Z-scores across sectors and the weighted composite, in exact decimals.

A factor's usable values give a center, their median, and a scale, 1.4826 times the median
absolute deviation. When more than half the values sit on the median that deviation is 0, which
is the normal state of a sparse factor such as the macro tailwind, so the scale falls back to
1.253314 times the mean absolute deviation. Each Z is clipped at ±3.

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
MAD_SCALE = Decimal("1.4826")
MEAN_AD_SCALE = Decimal("1.253314")
CLIP = Decimal(3)
Z_PLACES = Decimal("0.0001")
STAT_PLACES = Decimal("0.000000000001")
_PRECISION = 60


@dataclass(frozen=True)
class CrossSection:
    """One factor's usable values across sectors: SCORED with a center and scale, or why not."""

    status: FactorRunStatus
    scale_rule: ScaleRule | None
    center: Decimal | None
    scale: Decimal | None
    count: int


@dataclass(frozen=True)
class Weighted:
    # One per factor with a Z, rounded once. A factor weighted 0 contributes 0.
    contributions: Mapping[Factor, Decimal]
    # The sum of the contributions, or None when no factor with a Z has a weight above 0.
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


def cross_section(values: Sequence[Decimal]) -> CrossSection:
    """The median and robust scale of one factor's usable values across sectors."""
    count = len(values)
    if count < MIN_VALUES:
        return CrossSection(FactorRunStatus.TOO_FEW, None, None, None, count)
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
        return CrossSection(FactorRunStatus.NO_SPREAD, None, None, None, count)
    return CrossSection(FactorRunStatus.SCORED, rule, center, scale, count)


def unclipped_z(raw: Decimal, center: Decimal, scale: Decimal) -> Decimal:
    """(raw - center) / scale, rounded to 4 places, before the clip."""
    with decimal.localcontext(prec=_PRECISION):
        return _round((raw - center) / scale, Z_PLACES)


def z_score(raw: Decimal, center: Decimal, scale: Decimal) -> Decimal:
    """(raw - center) / scale clipped at ±3, rounded to 4 places. Equal raws get equal Z."""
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
