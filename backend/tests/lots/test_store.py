from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.lots.engine import IssueKind
from alphapulse.lots.periods import ELSS_LOCK_MONTHS
from alphapulse.lots.store import InstrumentHolding, SchemeHolding, rebuild_lots
from alphapulse.models import (
    Account,
    CorporateAction,
    Instrument,
    Lot,
    LotMatch,
    Scheme,
    Transaction,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    CorporateActionType,
    Source,
    TransactionType,
)

D = Decimal
CONFIRMED = datetime(2024, 5, 20, tzinfo=UTC)


@pytest.fixture
def account(session: Session) -> Account:
    account = Account(kind=AccountKind.DEMAT, institution="Groww", number="1208160000000001")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def instrument(session: Session) -> Instrument:
    instrument = Instrument(
        isin="INE002A01018", symbol="RELIANCE", name="Reliance", asset_class=AssetClass.EQUITY
    )
    session.add(instrument)
    session.flush()
    return instrument


def scheme(session: Session, amfi_code: int) -> Scheme:
    row = Scheme(amfi_code=amfi_code, name=f"Scheme {amfi_code}", amc="Test AMC")
    session.add(row)
    session.flush()
    return row


def trade(
    session: Session,
    account: Account,
    type: TransactionType,
    on: date,
    quantity: str,
    amount: str,
    fees: str = "0",
    *,
    instrument: Instrument | None = None,
    scheme: Scheme | None = None,
) -> Transaction:
    row = Transaction(
        account_id=account.id,
        instrument_id=instrument.id if instrument else None,
        scheme_id=scheme.id if scheme else None,
        type=type,
        trade_date=on,
        quantity=D(quantity),
        price=D(amount) / D(quantity),
        amount=D(amount),
        fees=D(fees),
        source=Source.MANUAL,
        source_ref=f"{type}-{on}-{quantity}-{amount}",
    )
    session.add(row)
    session.flush()
    return row


def action(
    session: Session,
    instrument: Instrument,
    type: CorporateActionType,
    ex_date: date,
    confirmed_at: datetime | None,
) -> CorporateAction:
    row = CorporateAction(
        instrument_id=instrument.id,
        type=type,
        ex_date=ex_date,
        ratio_from=1,
        ratio_to=2 if type is CorporateActionType.SPLIT else 1,
        confirmed_at=confirmed_at,
        source=Source.MANUAL,
    )
    session.add(row)
    session.flush()
    return row


LotState = tuple[int | None, int | None, int | None, Decimal, Decimal, Decimal, Decimal]


def stored(session: Session, account: Account) -> tuple[list[Lot], list[tuple[int, int, Decimal]]]:
    session.expire_all()
    lots = list(session.scalars(select(Lot).where(Lot.account_id == account.id).order_by(Lot.id)))
    matches = sorted(
        (row.sell_transaction_id, row.lot_id, row.quantity)
        for row in session.scalars(
            select(LotMatch)
            .join(Lot, LotMatch.lot_id == Lot.id)
            .where(Lot.account_id == account.id)
        )
    )
    return lots, matches


def lot_state(lot: Lot) -> LotState:
    return (
        lot.transaction_id,
        lot.corporate_action_id,
        lot.parent_lot_id,
        lot.original_quantity,
        lot.remaining_quantity,
        lot.unit_cost,
        lot.fees,
    )


@pytest.fixture
def stock_ledger(
    session: Session, account: Account, instrument: Instrument
) -> tuple[list[Transaction], CorporateAction]:
    rows = [
        trade(session, account, TransactionType.BUY, date(2024, 1, 10), "10", "1000", "10",
              instrument=instrument),
        trade(session, account, TransactionType.BUY, date(2024, 3, 10), "5", "600", "5",
              instrument=instrument),
        trade(session, account, TransactionType.SELL, date(2024, 4, 1), "4", "520", "4",
              instrument=instrument),
        trade(session, account, TransactionType.SELL, date(2024, 7, 1), "15", "1050", "15",
              instrument=instrument),
    ]  # fmt: skip
    split = action(session, instrument, CorporateActionType.SPLIT, date(2024, 6, 1), CONFIRMED)
    action(session, instrument, CorporateActionType.SPLIT, date(2023, 6, 1), CONFIRMED)
    action(session, instrument, CorporateActionType.BONUS, date(2024, 6, 20), None)
    return rows, split


def test_rebuild_writes_lots_and_matches_from_the_ledger(
    session: Session,
    account: Account,
    instrument: Instrument,
    stock_ledger: tuple[list[Transaction], CorporateAction],
) -> None:
    (buy1, buy2, sell1, sell2), split = stock_ledger

    book = rebuild_lots(session, InstrumentHolding(account.id, instrument.id))

    assert book.issues == ()
    lots, matches = stored(session, account)
    first, second = lots[0].id, lots[1].id
    assert [lot_state(lot) for lot in lots] == [
        (buy1.id, None, None, D(10), D(0), D(100), D(10)),
        (buy2.id, None, None, D(5), D(0), D(120), D(5)),
        (None, split.id, first, D(12), D(0), D(50), D(6)),
        (None, split.id, second, D(10), D(7), D(60), D(5)),
    ]
    assert [lot.acquired_on for lot in lots] == [date(2024, 1, 10), date(2024, 3, 10)] * 2
    assert matches == sorted(
        [(sell1.id, first, D(4)), (sell2.id, lots[2].id, D(12)), (sell2.id, lots[3].id, D(3))]
    )


def test_a_rerun_leaves_the_same_rows_and_keeps_columns_it_does_not_own(
    session: Session,
    account: Account,
    instrument: Instrument,
    stock_ledger: tuple[list[Transaction], CorporateAction],
) -> None:
    holding = InstrumentHolding(account.id, instrument.id)
    rebuild_lots(session, holding)
    lots, matches = stored(session, account)
    lots[0].fair_value_2018_01_31 = D("95.5")
    session.flush()
    before = [(lot.id, lot_state(lot), lot.acquired_on, lot.locked_until) for lot in lots]

    rebuild_lots(session, holding)

    lots, rerun_matches = stored(session, account)
    assert [(lot.id, lot_state(lot), lot.acquired_on, lot.locked_until) for lot in lots] == before
    assert rerun_matches == matches
    assert lots[0].fair_value_2018_01_31 == D("95.5")


def test_a_lot_takes_stt_paid_from_its_trade_a_split_from_its_parent_and_a_bonus_none(
    session: Session,
    account: Account,
    instrument: Instrument,
    stock_ledger: tuple[list[Transaction], CorporateAction],
) -> None:
    (buy1, buy2, _, _), split = stock_ledger
    buy1.stt_paid = True
    bonus = session.scalars(
        select(CorporateAction).where(CorporateAction.type == CorporateActionType.BONUS)
    ).one()
    bonus.confirmed_at = CONFIRMED
    session.flush()

    rebuild_lots(session, InstrumentHolding(account.id, instrument.id))

    lots, _ = stored(session, account)
    paid = {
        (lot.transaction_id, lot.corporate_action_id, lot.parent_lot_id): lot.stt_paid
        for lot in lots
    }
    first, second = lots[0].id, lots[1].id
    assert paid[(buy1.id, None, None)] and not paid[(buy2.id, None, None)]
    assert paid[(None, split.id, first)] and not paid[(None, split.id, second)]
    successor = next(
        lot for lot in lots if lot.corporate_action_id == split.id and lot.parent_lot_id == first
    )
    assert not paid[(None, bonus.id, successor.id)]


def test_unconfirming_a_split_removes_its_lots_and_rematches(
    session: Session,
    account: Account,
    instrument: Instrument,
    stock_ledger: tuple[list[Transaction], CorporateAction],
) -> None:
    (_, _, sell1, sell2), split = stock_ledger
    holding = InstrumentHolding(account.id, instrument.id)
    rebuild_lots(session, holding)
    first_ids = [lot.id for lot in stored(session, account)[0][:2]]

    split.confirmed_at = None
    session.flush()
    book = rebuild_lots(session, holding)

    lots, matches = stored(session, account)
    assert [lot.id for lot in lots] == first_ids
    assert [lot.remaining_quantity for lot in lots] == [D(0), D(0)]
    assert matches == sorted(
        [(sell1.id, first_ids[0], D(4)), (sell2.id, first_ids[0], D(6)),
         (sell2.id, first_ids[1], D(5))]
    )  # fmt: skip
    assert [(issue.kind, issue.event.id) for issue in book.issues] == [
        (IssueKind.OVERSELL, sell2.id)
    ]


def test_rebuilding_one_scheme_leaves_another_alone(session: Session, account: Account) -> None:
    elss, liquid = scheme(session, 120503), scheme(session, 119568)
    trade(session, account, TransactionType.BUY, date(2024, 2, 29), "41.234", "2000", scheme=elss)
    trade(
        session,
        account,
        TransactionType.DIVIDEND_REINVESTMENT,
        date(2024, 3, 28),
        "0.512",
        "25.13",
        scheme=elss,
    )
    trade(session, account, TransactionType.BUY, date(2024, 1, 2), "3.5", "10000",
          scheme=liquid)  # fmt: skip
    rebuild_lots(session, SchemeHolding(account.id, liquid.id))
    liquid_before = [lot_state(lot) for lot in stored(session, account)[0]]

    rebuild_lots(session, SchemeHolding(account.id, elss.id), lock_months=ELSS_LOCK_MONTHS)
    rebuild_lots(session, SchemeHolding(account.id, elss.id), lock_months=ELSS_LOCK_MONTHS)

    lots, _ = stored(session, account)
    assert [lot_state(lot) for lot in lots if lot.scheme_id == liquid.id] == liquid_before
    elss_lots = [lot for lot in lots if lot.scheme_id == elss.id]
    assert [(lot.original_quantity, lot.locked_until) for lot in elss_lots] == [
        (D("41.234"), date(2027, 2, 28)),
        (D("0.512"), date(2027, 3, 28)),
    ]
