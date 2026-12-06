"""What Kushagra owns and how he came to own it.

Every ledger row about a holding names exactly one of an instrument or a scheme. The two
nullable foreign keys plus the `one_holding_target` check make "both" and "neither"
impossible while keeping real foreign keys to each table.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Money, Price, Quantity
from alphapulse.models.enums import CashFlowKind, CorporateActionType, Source, TransactionType

# A percent to 4 places, as a company's notice states the cost a demerger moves.
CostShare = Annotated[Decimal, mapped_column(Numeric(7, 4))]


class HoldingTarget:
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instrument.id"))
    scheme_id: Mapped[int | None] = mapped_column(ForeignKey("scheme.id"))


def one_holding_target() -> CheckConstraint:
    return CheckConstraint("num_nonnulls(instrument_id, scheme_id) = 1", name="one_holding_target")


class Transaction(HoldingTarget, Base):
    """A buy, sell, switch or reinvestment, as its source reported it.

    `(source, source_ref)` is the dedupe key. A broker trade's ref is the broker's trade ID.
    A CAS row has no ID, so its ref is a hash the importer derives from the row's own fields.
    """

    __tablename__ = "transaction"
    __table_args__ = (
        one_holding_target(),
        UniqueConstraint("source", "source_ref", name="uq_transaction_source_source_ref"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("price >= 0", name="price_not_negative"),
        CheckConstraint("amount >= 0", name="amount_not_negative"),
        CheckConstraint("fees >= 0", name="fees_not_negative"),
        CheckConstraint("char_length(note) <= 500", name="note_length"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    type: Mapped[TransactionType]
    trade_date: Mapped[date]
    # CAS rows carry a date only.
    executed_at: Mapped[datetime | None]
    quantity: Mapped[Quantity]
    price: Mapped[Price]
    amount: Mapped[Money]
    fees: Mapped[Money] = mapped_column(server_default="0")
    source: Mapped[Source]
    source_ref: Mapped[str]
    raw_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("raw_artifact.id"))
    # Securities transaction tax was paid on this trade, which section 112A asks of a listed
    # share or an equity-oriented fund unit. Its lots carry the flag.
    stt_paid: Mapped[bool] = mapped_column(server_default="false")
    note: Mapped[str | None]


class CorporateAction(Base):
    """A split, bonus or demerger. Lots change only after Kushagra confirms it.

    For every `ratio_from` shares held, a split leaves `ratio_to` shares in their place, a
    bonus adds `ratio_to` new shares, and a demerger allots `ratio_to` shares of
    `child_instrument_id`, the company that left, and moves `cost_share_percent` percent of
    each lot's unsold cost to them. Only a demerger has those two columns.
    """

    __tablename__ = "corporate_action"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "type", "ex_date", name="uq_corporate_action_instrument_type_ex_date"
        ),
        CheckConstraint("ratio_from > 0 AND ratio_to > 0", name="ratio_positive"),
        CheckConstraint(
            "(type = 'demerger') = (child_instrument_id IS NOT NULL) "
            "AND (type = 'demerger') = (cost_share_percent IS NOT NULL)",
            name="only_demerger_has_child_and_cost_share",
        ),
        CheckConstraint("child_instrument_id <> instrument_id", name="child_is_another_instrument"),
        CheckConstraint(
            "cost_share_percent > 0 AND cost_share_percent < 100", name="cost_share_is_a_part"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    type: Mapped[CorporateActionType]
    ex_date: Mapped[date]
    ratio_from: Mapped[int]
    ratio_to: Mapped[int]
    child_instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instrument.id"))
    cost_share_percent: Mapped[CostShare | None]
    confirmed_at: Mapped[datetime | None]
    source: Mapped[Source]
    raw_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("raw_artifact.id"))


class Lot(HoldingTarget, Base):
    """Units bought together, matched FIFO when sold.

    A lot comes from exactly one transaction, or from a corporate action applied to a parent
    lot. Each origin makes at most one lot in a holding, which is the key a rebuild upserts on.
    A demerger makes two lots from one parent lot: what is left of it, in the same instrument,
    and the shares allotted on it, in the company that left.
    """

    __tablename__ = "lot"
    __table_args__ = (
        one_holding_target(),
        CheckConstraint("num_nonnulls(transaction_id, corporate_action_id) = 1", name="one_origin"),
        CheckConstraint(
            "(corporate_action_id IS NULL) = (parent_lot_id IS NULL)",
            name="corporate_action_has_parent",
        ),
        UniqueConstraint("transaction_id", name="uq_lot_transaction_id"),
        UniqueConstraint(
            "instrument_id",
            "corporate_action_id",
            "parent_lot_id",
            name="uq_lot_instrument_corporate_action_parent_lot",
        ),
        CheckConstraint("original_quantity > 0", name="original_quantity_positive"),
        CheckConstraint(
            "remaining_quantity >= 0 AND remaining_quantity <= original_quantity",
            name="remaining_within_original",
        ),
        CheckConstraint("unit_cost >= 0", name="unit_cost_not_negative"),
        CheckConstraint("fees >= 0", name="fees_not_negative"),
        CheckConstraint("fair_value_2018_01_31 > 0", name="fair_value_positive"),
        CheckConstraint("available_from > acquired_on", name="available_after_acquired"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    # The date the holding period counts from.
    acquired_on: Mapped[date]
    # The first date the units existed to sell, when that is later: shares allotted in a
    # demerger keep the parent lot's acquisition date but exist only from the ex-date.
    available_from: Mapped[date | None]
    original_quantity: Mapped[Quantity]
    remaining_quantity: Mapped[Quantity]
    unit_cost: Mapped[Price]
    fees: Mapped[Money] = mapped_column(server_default="0")
    stt_paid: Mapped[bool] = mapped_column(server_default="false")
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transaction.id"))
    corporate_action_id: Mapped[int | None] = mapped_column(ForeignKey("corporate_action.id"))
    parent_lot_id: Mapped[int | None] = mapped_column(ForeignKey("lot.id"))
    # ELSS units cannot be sold before this date.
    locked_until: Mapped[date | None]
    # Grandfathered cost for equity bought before 1 Feb 2018.
    fair_value_2018_01_31: Mapped[Price | None]


class LotMatch(Base):
    """The quantity of one lot that one sell used up."""

    __tablename__ = "lot_match"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)

    sell_transaction_id: Mapped[int] = mapped_column(ForeignKey("transaction.id"), primary_key=True)
    lot_id: Mapped[int] = mapped_column(ForeignKey("lot.id"), primary_key=True)
    quantity: Mapped[Quantity]


class CashFlow(HoldingTarget, Base):
    """Money that moved without units moving, such as an IDCW payout or a demat charge.

    Buys and sells are transactions, so XIRR reads both tables. `amount` is always positive
    and `kind` gives the direction: a dividend is money in, a charge is money out. A dividend's
    amount is the gross payout declared on the units or shares held; `tds` is the tax deducted at
    source from it, so the money received is the amount less the TDS.
    """

    __tablename__ = "cash_flow"
    __table_args__ = (
        one_holding_target(),
        UniqueConstraint("source", "source_ref", name="uq_cash_flow_source_source_ref"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("tds >= 0 AND tds <= amount", name="tds_within_amount"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    kind: Mapped[CashFlowKind]
    paid_on: Mapped[date]
    amount: Mapped[Money]
    tds: Mapped[Money] = mapped_column(server_default="0")
    source: Mapped[Source]
    source_ref: Mapped[str]
    raw_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("raw_artifact.id"))


class HoldingSnapshot(HoldingTarget, Base):
    """A source's own view of a holding on an IST market date, used to reconcile lots.

    A later sync on the same date replaces the earlier one.
    """

    __tablename__ = "holding_snapshot"
    __table_args__ = (
        one_holding_target(),
        UniqueConstraint(
            "source",
            "account_id",
            "instrument_id",
            "scheme_id",
            "as_of",
            name="uq_holding_snapshot_source_account_holding_as_of",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("quantity >= 0", name="quantity_not_negative"),
        CheckConstraint("average_price >= 0", name="average_price_not_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[Source]
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    as_of: Mapped[date]
    quantity: Mapped[Quantity]
    average_price: Mapped[Price | None]
    fetched_at: Mapped[datetime] = mapped_column(server_default=func.now())
    raw_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("raw_artifact.id"))


class CasImport(Base):
    """One import of a CAMS and KFintech Detailed CAS. The statement itself is never kept.

    `details` lists each blocked scheme by AMC and name with its reasons, and the statement's
    warnings and notes. It holds no folio number and nothing personal.
    """

    __tablename__ = "cas_import"
    __table_args__ = (
        CheckConstraint(
            "folios >= 0 AND schemes >= 0 AND imported >= 0 AND already_imported >= 0 "
            "AND blocked >= 0 AND transactions_added >= 0 AND transactions_on_file >= 0",
            name="counts_not_negative",
        ),
        CheckConstraint("period_from IS NULL OR period_from <= period_to", name="period_in_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    imported_at: Mapped[datetime]
    # CAMS or KFINTECH, the RTA that issued the statement.
    file_type: Mapped[str]
    period_from: Mapped[date | None]
    period_to: Mapped[date]
    # The policy and the casparser and pypdfium2 versions.
    parser: Mapped[str]
    # SHA-256 of the statement as the reader returned it.
    digest: Mapped[str]
    folios: Mapped[int]
    schemes: Mapped[int]
    imported: Mapped[int]
    already_imported: Mapped[int]
    blocked: Mapped[int]
    transactions_added: Mapped[int]
    # Rows an earlier import had stored already.
    transactions_on_file: Mapped[int]
    details: Mapped[dict[str, Any]]
