"""Research runs: dated snapshots of every built sector factor, with robust Z-scores across
sectors and a weighted composite. The only writer of `research_run`, `research_run_factor`,
`sector_factor_value` and `sector_score`, and of the factor weights in `user_settings`.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.models import AuditLog, UserSettings
from alphapulse.models.enums import Factor
from alphapulse.scoring.factors import BY_FACTOR

WEIGHTS_KEY = "factor_weights"
DEFAULT_WEIGHT = Decimal("1.00")
MAX_WEIGHT = Decimal(10)
_WEIGHT_PLACES = Decimal("0.01")
_WEIGHT_TEXT = re.compile(r"\d{1,2}(\.\d{1,2})?")


class InvalidWeightsError(ValueError):
    """Weights refused, with a message for Kushagra."""


@dataclass(frozen=True)
class FactorWeights:
    """A weight for every factor, from 0 to 10 with at most 2 places. At least one built factor
    weighs more than 0. A factor weighted 0 is left out of every composite.
    """

    by_factor: Mapping[Factor, Decimal]

    @classmethod
    def parse(cls, raw: Mapping[str, str]) -> "FactorWeights":
        known = {factor.value for factor in Factor}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise InvalidWeightsError(f"Unknown factors: {', '.join(unknown)}.")
        missing = [factor for factor in Factor if factor.value not in raw]
        if missing:
            names = ", ".join(BY_FACTOR[factor].name for factor in missing)
            raise InvalidWeightsError(f"Give a weight for every factor. Missing: {names}.")
        weights = {}
        for factor in Factor:
            text = raw[factor.value].strip()
            name = BY_FACTOR[factor].name
            if not _WEIGHT_TEXT.fullmatch(text) or Decimal(text) > MAX_WEIGHT:
                raise InvalidWeightsError(
                    f"{name}: {text!r} is not a weight. Use a number from 0 to 10 with at most "
                    "2 decimal places."
                )
            weights[factor] = Decimal(text).quantize(_WEIGHT_PLACES)
        if not any(weights[d.factor] > 0 for d in BY_FACTOR.values() if d.read is not None):
            raise InvalidWeightsError(
                "Give at least one built factor a weight above 0, or no sector has a composite."
            )
        return cls(weights)

    def as_json(self) -> dict[str, str]:
        return {factor.value: f"{weight:f}" for factor, weight in self.by_factor.items()}


def factor_weights(session: Session) -> FactorWeights:
    """The weights Kushagra set. A factor with none stored, such as one added since, weighs 1."""
    found = session.get(UserSettings, WEIGHTS_KEY)
    stored = {} if found is None else found.value
    return FactorWeights(
        {factor: Decimal(stored.get(factor.value, DEFAULT_WEIGHT)) for factor in Factor}
    )


def set_factor_weights(session: Session, weights: FactorWeights, *, now: datetime) -> None:
    """Replace the weights in the caller's transaction. The same weights again change nothing.
    A run already taken keeps the weights it was taken with.
    """
    before = factor_weights(session)
    if before == weights:
        return
    value = weights.as_json()
    statement = insert(UserSettings).values(key=WEIGHTS_KEY, value=value, updated_at=now)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[UserSettings.key], set_={"value": value, "updated_at": now}
        )
    )
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="set_factor_weights",
            entity_type="user_settings",
            entity_id=WEIGHTS_KEY,
            before=before.as_json(),
            after=value,
        )
    )
