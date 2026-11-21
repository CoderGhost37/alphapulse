"""What a rule saw on one session, stored with every event and shown in its working.

Values are exact decimals with a unit, never formatted here: the frontend formats them, and the
notification channels (main plan item 21) will word them.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Data(BaseModel):
    """Immutable and strictly shaped, since it is stored as JSON and read back."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Unit(StrEnum):
    RUPEES = "rupees"
    PERCENT = "percent"
    NUMBER = "number"
    MULTIPLE = "multiple"
    SHARES = "shares"
    SESSIONS = "sessions"


class Relation(StrEnum):
    CROSSED_ABOVE = "crossed above"
    CROSSED_BELOW = "crossed below"
    ABOVE = "above"
    BELOW = "below"
    AT_OR_ABOVE = "at or above"
    AT_OR_BELOW = "at or below"
    WITHIN = "within"
    OUTSIDE = "outside"


class Figure(Data):
    label: str
    value: Decimal
    unit: Unit


class Reading(Data):
    """One figure on one session, with every named quantity the maths used to reach it."""

    label: str
    day: date
    value: Decimal
    unit: Unit
    inputs: dict[str, Decimal] = {}


class Comparison(Data):
    left: Figure
    relation: Relation
    right: Figure


class Evidence(Data):
    """The session's close, the readings in the order the working shows them, and the
    comparison the condition makes. On a firing session the comparison is the one that held.
    """

    day: date
    close: Decimal
    formula: str
    readings: tuple[Reading, ...]
    comparison: Comparison
