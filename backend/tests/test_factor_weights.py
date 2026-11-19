from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.models import AuditLog, UserSettings
from alphapulse.models.enums import Factor
from alphapulse.scoring.factors import FACTORS
from alphapulse.scoring.runs import (
    FactorWeights,
    InvalidWeightsError,
    factor_weights,
    set_factor_weights,
)

NOW = datetime(2026, 11, 19, 4, 30, tzinfo=UTC)
EQUAL = {factor.value: "1" for factor in Factor}
DEFAULTS = EQUAL | {"valuation": "0"}


def audits(session: Session) -> list[AuditLog]:
    return list(session.scalars(select(AuditLog).where(AuditLog.action == "set_factor_weights")))


def test_the_registry_lists_every_factor_once_in_plan_order() -> None:
    assert [definition.factor for definition in FACTORS] == list(Factor)
    assert [definition.factor for definition in FACTORS if definition.read is not None] == [
        Factor.MACRO_TAILWIND,
        Factor.ACTIVITY_ACCELERATION,
        Factor.EARNINGS_MOMENTUM,
        Factor.RELATIVE_STRENGTH,
        Factor.VALUATION,
        Factor.BREADTH,
    ]


def test_every_factor_but_valuation_weighs_one_until_set(session: Session) -> None:
    assert factor_weights(session).by_factor == dict.fromkeys(Factor, Decimal(1)) | {
        Factor.VALUATION: Decimal(0)
    }


def test_set_weights_are_read_back_and_audited_once(session: Session) -> None:
    weights = FactorWeights.parse(EQUAL | {"macro_tailwind": "2.5", "breadth": "0"})

    set_factor_weights(session, weights, now=NOW)
    set_factor_weights(
        session, FactorWeights.parse(EQUAL | {"macro_tailwind": "2.50", "breadth": "0.0"}), now=NOW
    )

    stored = factor_weights(session).by_factor
    assert stored[Factor.MACRO_TAILWIND] == Decimal("2.5")
    assert stored[Factor.BREADTH] == Decimal(0)
    assert stored[Factor.VALUATION] == Decimal(1)
    (audit,) = audits(session)
    assert audit.before == dict.fromkeys(EQUAL, "1.00") | {"valuation": "0.00"}
    assert audit.after is not None and audit.after["macro_tailwind"] == "2.50"


def test_a_factor_missing_from_the_stored_weights_weighs_one(session: Session) -> None:
    session.add(
        UserSettings(key="factor_weights", value={"macro_tailwind": "3.00"}, updated_at=NOW)
    )
    session.flush()

    stored = factor_weights(session).by_factor
    assert stored[Factor.MACRO_TAILWIND] == Decimal(3)
    assert stored[Factor.FOREIGN_FLOWS] == Decimal(1)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"macro_tailwind": "10.01"}, "Macro tailwind"),
        ({"macro_tailwind": "1.234"}, "at most 2 decimal places"),
        ({"macro_tailwind": "-1"}, "from 0 to 10"),
        ({"macro_tailwind": "one"}, "not a weight"),
        ({"macro_tailwind": ""}, "not a weight"),
        (
            {
                "macro_tailwind": "0",
                "activity_acceleration": "0",
                "earnings_momentum": "0",
                "relative_strength": "0",
                "valuation": "0",
                "breadth": "0",
            },
            "at least one built factor",
        ),
        ({"surprise": "1"}, "Unknown factors: surprise"),
    ],
)
def test_refused_weights_say_why(changes: dict[str, str], message: str) -> None:
    with pytest.raises(InvalidWeightsError, match=message):
        FactorWeights.parse(EQUAL | changes)


def test_every_factor_needs_a_weight() -> None:
    partial = {key: value for key, value in EQUAL.items() if key != "valuation"}
    with pytest.raises(InvalidWeightsError, match="Missing: Valuation"):
        FactorWeights.parse(partial)


def test_ten_is_the_largest_weight_and_unbuilt_factors_can_be_zero() -> None:
    weights = FactorWeights.parse(
        dict.fromkeys(EQUAL, "0") | {"activity_acceleration": "10", "macro_tailwind": "0"}
    )
    assert weights.by_factor[Factor.ACTIVITY_ACCELERATION] == Decimal(10)
