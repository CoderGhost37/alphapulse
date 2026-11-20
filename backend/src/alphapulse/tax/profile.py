"""Kushagra's tax profile: residency, regime, rates, gains realised this year and losses carried
forward. Migration 0032 wrote the plan's values; he edits them in Settings.
"""

import re
from dataclasses import asdict, astuple, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from alphapulse.models import AuditLog
from alphapulse.models import TaxProfile as TaxProfileRow
from alphapulse.models.enums import TaxRegime, TaxResidency

PROFILE_ID = 1
PERCENTS = ("slab_percent", "surcharge_percent", "cess_percent")
GAINS = (
    "realised_stcg_equity",
    "realised_ltcg_equity",
    "realised_stcg_slab",
    "realised_ltcg_other",
)
LOSSES = ("short_term_loss_carried", "long_term_loss_carried")
# Far above any one person's yearly gains, and inside Money's 14 digits before the point.
MAX_RUPEES = Decimal("1000000000000")

_PERCENT = re.compile(r"^\d{1,3}(\.\d{1,2})?$")
_RUPEES = re.compile(r"^-?\d{1,13}(\.\d{1,2})?$")


class InvalidProfileError(ValueError):
    pass


@dataclass(frozen=True)
class TaxProfile:
    residency: TaxResidency
    regime: TaxRegime
    slab_percent: Decimal
    surcharge_percent: Decimal
    cess_percent: Decimal
    # The first year of the financial year the gains belong to: 2026 is FY 2026-27.
    financial_year: int
    realised_stcg_equity: Decimal
    realised_ltcg_equity: Decimal
    realised_stcg_slab: Decimal
    realised_ltcg_other: Decimal
    short_term_loss_carried: Decimal
    long_term_loss_carried: Decimal

    @classmethod
    def parse(cls, fields: dict[str, Any]) -> "TaxProfile":
        """A profile from text fields, refused with a reason naming the first bad field."""
        values: dict[str, Any] = {
            "residency": TaxResidency(fields["residency"]),
            "regime": TaxRegime(fields["regime"]),
            "financial_year": fields["financial_year"],
        }
        year = values["financial_year"]
        if not 2000 <= year <= 2100:
            raise InvalidProfileError("financial_year must be a year from 2000 to 2100")
        for name in PERCENTS:
            text = fields[name]
            if not _PERCENT.match(text) or Decimal(text) > 100:
                raise InvalidProfileError(
                    f"{name} must be a percent from 0 to 100 with at most 2 decimal places"
                )
            values[name] = Decimal(text)
        for name in (*GAINS, *LOSSES):
            text = fields[name]
            if not _RUPEES.match(text) or abs(Decimal(text)) >= MAX_RUPEES:
                raise InvalidProfileError(
                    f"{name} must be rupees with at most 2 decimal places, below ₹1 lakh crore"
                )
            if name in LOSSES and Decimal(text) < 0:
                raise InvalidProfileError(f"{name} must not be negative")
            values[name] = Decimal(text)
        return cls(**values)

    def as_json(self) -> dict[str, Any]:
        return {
            name: f"{value:f}" if isinstance(value, Decimal) else value
            for name, value in asdict(self).items()
        }

    def same_as(self, other: "TaxProfile") -> bool:
        """Whether the two hold the same values, so 25 and 25.00 count as the same."""

        def key(profile: TaxProfile) -> tuple[object, ...]:
            return tuple(
                value.normalize() if isinstance(value, Decimal) else value
                for value in astuple(profile)
            )

        return key(self) == key(other)


# The plan's values, which migration 0032 wrote (docs/plan-fable.md, Decisions: Tax profile).
SEEDED_PROFILE = TaxProfile(
    residency=TaxResidency.RESIDENT,
    regime=TaxRegime.NEW,
    slab_percent=Decimal(25),
    surcharge_percent=Decimal(0),
    cess_percent=Decimal(4),
    financial_year=2026,
    realised_stcg_equity=Decimal(0),
    realised_ltcg_equity=Decimal(0),
    realised_stcg_slab=Decimal(0),
    realised_ltcg_other=Decimal(0),
    short_term_loss_carried=Decimal(0),
    long_term_loss_carried=Decimal(0),
)


def _of(row: TaxProfileRow) -> TaxProfile:
    return TaxProfile(
        residency=row.residency,
        regime=row.regime,
        slab_percent=row.slab_percent,
        surcharge_percent=row.surcharge_percent,
        cess_percent=row.cess_percent,
        financial_year=row.financial_year,
        realised_stcg_equity=row.realised_stcg_equity,
        realised_ltcg_equity=row.realised_ltcg_equity,
        realised_stcg_slab=row.realised_stcg_slab,
        realised_ltcg_other=row.realised_ltcg_other,
        short_term_loss_carried=row.short_term_loss_carried,
        long_term_loss_carried=row.long_term_loss_carried,
    )


def tax_profile(session: Session) -> tuple[TaxProfile, datetime]:
    """The stored profile and when it last changed."""
    row = session.get_one(TaxProfileRow, PROFILE_ID)
    return _of(row), row.updated_at


def set_tax_profile(session: Session, profile: TaxProfile, *, now: datetime) -> bool:
    """Replace the profile in the caller's transaction and audit it. The same values again
    change nothing and return False.
    """
    row = session.get_one(TaxProfileRow, PROFILE_ID, with_for_update=True)
    before = _of(row)
    if before.same_as(profile):
        return False
    for name, value in asdict(profile).items():
        setattr(row, name, value)
    row.updated_at = now
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="set_tax_profile",
            entity_type="tax_profile",
            entity_id=str(PROFILE_ID),
            before=before.as_json(),
            after=profile.as_json(),
        )
    )
    session.flush()
    return True
