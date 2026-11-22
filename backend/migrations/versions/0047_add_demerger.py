"""add demerger

Revision ID: 0047
Revises: 0046
Create Date: 2026-11-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TYPES = ("split", "bonus")
NEW_TYPES = ("split", "bonus", "demerger")
OLD_LOT_KEY = "uq_lot_corporate_action_parent_lot"
NEW_LOT_KEY = "uq_lot_instrument_corporate_action_parent_lot"


def _types(old: Sequence[str], new: Sequence[str]) -> None:
    """The column holds the longest value, so it is resized before its CHECK names it.
    Autogenerate does not see a changed CHECK on an existing table, so it is swapped by hand.
    """
    name = op.f("ck_corporate_action_corporateactiontype")
    op.drop_constraint(name, "corporate_action", type_="check")
    op.alter_column(
        "corporate_action",
        "type",
        type_=sa.String(max(len(value) for value in new)),
        existing_type=sa.String(max(len(value) for value in old)),
        existing_nullable=False,
    )
    quoted = ", ".join(f"'{value}'" for value in new)
    op.create_check_constraint(name, "corporate_action", f"type IN ({quoted})")


def upgrade() -> None:
    _types(OLD_TYPES, NEW_TYPES)
    op.add_column("corporate_action", sa.Column("child_instrument_id", sa.Integer(), nullable=True))
    op.add_column(
        "corporate_action",
        sa.Column("cost_share_percent", sa.Numeric(precision=7, scale=4), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_corporate_action_child_instrument_id_instrument"),
        "corporate_action",
        "instrument",
        ["child_instrument_id"],
        ["id"],
    )
    op.create_check_constraint(
        op.f("ck_corporate_action_only_demerger_has_child_and_cost_share"),
        "corporate_action",
        "(type = 'demerger') = (child_instrument_id IS NOT NULL) "
        "AND (type = 'demerger') = (cost_share_percent IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_corporate_action_child_is_another_instrument"),
        "corporate_action",
        "child_instrument_id <> instrument_id",
    )
    op.create_check_constraint(
        op.f("ck_corporate_action_cost_share_is_a_part"),
        "corporate_action",
        "cost_share_percent > 0 AND cost_share_percent < 100",
    )

    op.add_column("lot", sa.Column("available_from", sa.Date(), nullable=True))
    op.create_check_constraint(
        op.f("ck_lot_available_after_acquired"), "lot", "available_from > acquired_on"
    )
    # A demerger makes a lot in each of two instruments from one parent lot.
    op.drop_constraint(OLD_LOT_KEY, "lot", type_="unique")
    op.create_unique_constraint(
        NEW_LOT_KEY, "lot", ["instrument_id", "corporate_action_id", "parent_lot_id"]
    )


def downgrade() -> None:
    # Lots are rebuilt from the ledger, so those of every instrument a demerger names go with
    # it. The next change to one of those holdings makes its lots again without the demerger.
    named = (
        "SELECT instrument_id FROM corporate_action WHERE type = 'demerger' "
        "UNION SELECT child_instrument_id FROM corporate_action WHERE type = 'demerger'"
    )
    lots = f"SELECT id FROM lot WHERE instrument_id IN ({named})"  # noqa: S608
    op.execute(f"DELETE FROM lot_match WHERE lot_id IN ({lots})")  # noqa: S608
    op.execute(f"DELETE FROM lot WHERE instrument_id IN ({named})")  # noqa: S608
    op.execute("DELETE FROM corporate_action WHERE type = 'demerger'")
    op.drop_constraint(NEW_LOT_KEY, "lot", type_="unique")
    op.create_unique_constraint(OLD_LOT_KEY, "lot", ["corporate_action_id", "parent_lot_id"])
    op.drop_constraint(op.f("ck_lot_available_after_acquired"), "lot", type_="check")
    op.drop_column("lot", "available_from")
    for name in (
        "ck_corporate_action_cost_share_is_a_part",
        "ck_corporate_action_child_is_another_instrument",
        "ck_corporate_action_only_demerger_has_child_and_cost_share",
    ):
        op.drop_constraint(op.f(name), "corporate_action", type_="check")
    op.drop_constraint(
        op.f("fk_corporate_action_child_instrument_id_instrument"),
        "corporate_action",
        type_="foreignkey",
    )
    op.drop_column("corporate_action", "cost_share_percent")
    op.drop_column("corporate_action", "child_instrument_id")
    _types(NEW_TYPES, OLD_TYPES)
