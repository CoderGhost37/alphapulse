"""A demerger confirmed by hand, and what the ledger, Holdings, the Groww checks and the sell
preview make of it. Every company, date and figure is made up.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple

import pytest
from ledger_seed import BUY, NOW, SELL, TODAY, D, close, demat, entry, instrument, trade
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.groww.sync import LoginResult, record
from alphapulse.holdings.broker import Reconciliation, checks
from alphapulse.holdings.lots import lot_sheet
from alphapulse.holdings.valuation import DEMERGER_NO_RATE, portfolio
from alphapulse.ledger import actions, payouts
from alphapulse.ledger import transactions as ledger
from alphapulse.ledger.errors import InvalidEntryError, LedgerRefusedError
from alphapulse.ledger.payouts import PayoutEntry
from alphapulse.ledger.rebuild import book_of, describe
from alphapulse.ledger.transactions import InstrumentRef
from alphapulse.lots.engine import IssueKind
from alphapulse.lots.store import InstrumentHolding, holdings, with_dependents
from alphapulse.models import (
    Account,
    AuditLog,
    CorporateAction,
    HoldingSnapshot,
    Instrument,
    Lot,
    LotMatch,
    Transaction,
)
from alphapulse.models.enums import CorporateActionType, LoginStatus, Source, TaxTerm
from alphapulse.tax.preview import preview
from alphapulse.tax.rules import stored_rules, sync_tax_rules

DEMERGER = CorporateActionType.DEMERGER
SPLIT, BONUS = CorporateActionType.SPLIT, CorporateActionType.BONUS
MOTHER, SPUN, TINY = "INE0D0A01010", "INE0D0B01018", "INE0D0C01016"
EX_DATE = date(2024, 1, 15)
BOUGHT_2021, BOUGHT_2023 = date(2021, 3, 10), date(2023, 6, 1)


class Firms(NamedTuple):
    mother: Instrument
    spun: Instrument
    tiny: Instrument


@pytest.fixture
def firms(session: Session) -> Firms:
    return Firms(
        instrument(session, MOTHER, "MOTHERCO"),
        instrument(session, SPUN, "SPUNCO"),
        instrument(session, TINY, "TINYCO"),
    )


def demerge(
    session: Session,
    parent: Instrument,
    child: Instrument,
    on: date = EX_DATE,
    ratio: tuple[int, int] = (1, 1),
    cost: str = "30",
) -> CorporateAction:
    return actions.add_action(
        session, parent, DEMERGER, on, *ratio, now=NOW, child=child, cost_share_percent=D(cost)
    )


OpenLot = tuple[date, date, Decimal, Decimal, Decimal]


def open_lots(session: Session, account: Account, row: Instrument) -> list[OpenLot]:
    """Acquired on, available from, quantity, cost and fees of each open lot, oldest first."""
    book = book_of(session, InstrumentHolding(account.id, row.id))
    assert book.issues == ()
    return [
        (
            lot.acquired_on,
            lot.available_from,
            lot.remaining_quantity,
            lot.remaining_cost,
            lot.remaining_fees,
        )
        for lot in sorted(book.lots, key=lambda lot: lot.acquired_on)
        if lot.remaining_quantity
    ]


def stored(session: Session) -> list[tuple[object, ...]]:
    """Every stored lot without its ids, and the number of matches."""
    session.expire_all()
    rows = sorted(
        (
            row.instrument_id,
            row.acquired_on,
            row.available_from,
            row.original_quantity,
            row.remaining_quantity,
            row.unit_cost,
            row.fees,
            row.stt_paid,
            row.transaction_id,
        )
        for row in session.scalars(select(Lot))
    )
    return [*rows, (session.scalar(select(func.count()).select_from(LotMatch)),)]


def two_lots(session: Session, account: Account) -> None:
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100", "10"))
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2023, "5", "201.01", stt_paid=False))


def test_a_demerger_moves_part_of_each_lots_cost_to_a_lot_of_the_company_that_left(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    two_lots(session, account)

    row = demerge(session, firms.mother, firms.spun)

    assert (row.confirmed_at, row.source, row.child_instrument_id, row.cost_share_percent) == (
        NOW,
        Source.MANUAL,
        firms.spun.id,
        D(30),
    )
    # 30% of 1,000 and of its 10 of fees, and 30% of 1,005.05.
    assert open_lots(session, account, firms.mother) == [
        (BOUGHT_2021, BOUGHT_2021, D(10), D(700), D(7)),
        (BOUGHT_2023, BOUGHT_2023, D(5), D("703.535"), D(0)),
    ]
    assert open_lots(session, account, firms.spun) == [
        (BOUGHT_2021, EX_DATE, D(10), D(300), D(3)),
        (BOUGHT_2023, EX_DATE, D(5), D("301.515"), D(0)),
    ]


def test_the_allotted_lots_are_stored_on_their_parent_lots_with_the_stt_flag_and_both_dates(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    two_lots(session, account)
    row = demerge(session, firms.mother, firms.spun)

    assert InstrumentHolding(account.id, firms.spun.id) in holdings(session)
    assert not session.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(Transaction.instrument_id == firms.spun.id)
    )
    allotted = session.scalars(
        select(Lot).where(Lot.instrument_id == firms.spun.id).order_by(Lot.acquired_on)
    ).all()
    parents = [session.get_one(Lot, lot.parent_lot_id) for lot in allotted]
    assert [
        (lot.acquired_on, lot.available_from, lot.remaining_quantity, lot.stt_paid)
        for lot in allotted
    ] == [(BOUGHT_2021, EX_DATE, D(10), True), (BOUGHT_2023, EX_DATE, D(5), False)]
    assert {lot.corporate_action_id for lot in allotted} == {row.id}
    assert [(lot.instrument_id, lot.acquired_on) for lot in parents] == [
        (firms.mother.id, BOUGHT_2021),
        (firms.mother.id, BOUGHT_2023),
    ]
    assert all(lot.transaction_id is not None for lot in parents)
    kept = session.scalars(
        select(Lot)
        .where(Lot.instrument_id == firms.mother.id, Lot.corporate_action_id == row.id)
        .order_by(Lot.acquired_on)
    ).all()
    assert [(lot.acquired_on, lot.available_from, lot.stt_paid) for lot in kept] == [
        (BOUGHT_2021, None, True),
        (BOUGHT_2023, None, False),
    ]


def test_deleting_a_demerger_restores_both_holdings_and_both_changes_are_audited(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    two_lots(session, account)
    trade(session, account, MOTHER, entry(SELL, date(2023, 8, 1), "4", "150"))
    trade(session, account, SPUN, entry(BUY, date(2024, 3, 1), "2", "40"))
    before = stored(session)

    row = demerge(session, firms.mother, firms.spun, cost="26.5")
    trade(session, account, MOTHER, entry(SELL, date(2024, 2, 1), "3", "90"))
    assert stored(session) != before
    actions.delete_action(session, row.id, now=NOW)

    late_sell = session.scalars(
        select(Transaction).where(Transaction.trade_date == date(2024, 2, 1))
    ).one()
    ledger.delete_transaction(session, late_sell.id, now=NOW)
    assert stored(session) == before
    assert open_lots(session, account, firms.spun) == [
        (date(2024, 3, 1), date(2024, 3, 1), D(2), D(80), D(0))
    ]
    audits = session.scalars(
        select(AuditLog).where(AuditLog.entity_type == "corporate_action").order_by(AuditLog.id)
    ).all()
    state = {
        "isin": MOTHER,
        "type": "demerger",
        "ex_date": "2024-01-15",
        "ratio_from": 1,
        "ratio_to": 1,
        "raw_artifact_id": None,
        "child_isin": SPUN,
        "cost_share_percent": "26.5",
    }
    assert [(log.action, log.before, log.after) for log in audits] == [
        ("corporate_action_add", None, state),
        ("corporate_action_delete", state, None),
    ]


def test_every_change_to_the_parent_holding_rebuilds_the_allotted_lots(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    demerge(session, firms.mother, firms.spun)
    assert open_lots(session, account, firms.spun) == [(BOUGHT_2021, EX_DATE, D(10), D(300), D(0))]

    second = trade(session, account, MOTHER, entry(BUY, date(2022, 2, 2), "4", "50"))
    assert open_lots(session, account, firms.spun)[1] == (
        date(2022, 2, 2),
        EX_DATE,
        D(4),
        D(60),
        D(0),
    )

    ledger.edit_transaction(session, second.id, entry(BUY, date(2022, 2, 2), "6", "50"), now=NOW)
    assert open_lots(session, account, firms.spun)[1][2:4] == (D(6), D(90))

    # A sell before the ex-date takes 3 of the first lot, so 7 are held when the company left.
    trade(session, account, MOTHER, entry(SELL, date(2023, 5, 5), "3", "120"))
    assert [lot[2:4] for lot in open_lots(session, account, firms.spun)] == [
        (D(7), D(210)),
        (D(6), D(90)),
    ]

    split = actions.add_action(session, firms.mother, SPLIT, date(2023, 12, 1), 1, 2, now=NOW)
    assert [lot[:4] for lot in open_lots(session, account, firms.spun)] == [
        (BOUGHT_2021, EX_DATE, D(14), D(210)),
        (date(2022, 2, 2), EX_DATE, D(12), D(90)),
    ]
    actions.delete_action(session, split.id, now=NOW)

    ledger.delete_transaction(session, second.id, now=NOW)
    assert open_lots(session, account, firms.spun) == [(BOUGHT_2021, EX_DATE, D(7), D(210), D(0))]

    # A buy after the ex-date was not held when the company left.
    trade(session, account, MOTHER, entry(BUY, date(2024, 2, 1), "5", "70"))
    assert open_lots(session, account, firms.spun) == [(BOUGHT_2021, EX_DATE, D(7), D(210), D(0))]
    assert (
        session.scalar(
            select(func.count()).select_from(Lot).where(Lot.instrument_id == firms.spun.id)
        )
        == 1
    )


def test_a_rebuild_keeps_an_allotted_lots_row_and_what_the_engine_does_not_own(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    demerge(session, firms.mother, firms.spun)
    row = session.scalars(select(Lot).where(Lot.instrument_id == firms.spun.id)).one()
    row.fair_value_2018_01_31 = D("12.5")
    session.flush()

    trade(session, account, MOTHER, entry(BUY, date(2022, 2, 2), "4", "50"))
    trade(session, account, SPUN, entry(BUY, date(2024, 3, 1), "1", "45"))

    session.expire_all()
    again = session.scalars(
        select(Lot).where(Lot.instrument_id == firms.spun.id, Lot.acquired_on == BOUGHT_2021)
    ).one()
    assert (again.id, again.fair_value_2018_01_31) == (row.id, D("12.5"))


def test_a_change_that_would_leave_a_sell_of_allotted_shares_without_a_lot_is_refused(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    first = trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    row = demerge(session, firms.mother, firms.spun)
    trade(session, account, SPUN, entry(SELL, date(2024, 3, 1), "10", "50"))
    before = stored(session)

    with (
        pytest.raises(LedgerRefusedError, match="The sell of 10 units on 1 Mar 2024"),
        session.begin_nested(),
    ):
        ledger.delete_transaction(session, first.id, now=NOW)
    with (
        pytest.raises(LedgerRefusedError, match="more than the lots hold that day, 4 units"),
        session.begin_nested(),
    ):
        ledger.edit_transaction(session, first.id, entry(BUY, BOUGHT_2021, "4", "100"), now=NOW)
    with (
        pytest.raises(LedgerRefusedError, match="The sell of 10 units on 1 Mar 2024"),
        session.begin_nested(),
    ):
        actions.delete_action(session, row.id, now=NOW)

    assert stored(session) == before


def test_allotted_shares_cannot_be_sold_before_the_ex_date(session: Session, firms: Firms) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    demerge(session, firms.mother, firms.spun)

    with (
        pytest.raises(LedgerRefusedError, match="more than the lots hold that day, 0 units"),
        session.begin_nested(),
    ):
        trade(session, account, SPUN, entry(SELL, EX_DATE - timedelta(days=1), "1", "50"))

    trade(session, account, SPUN, entry(SELL, EX_DATE, "1", "50"))
    assert open_lots(session, account, firms.spun) == [(BOUGHT_2021, EX_DATE, D(9), D(270), D(0))]


def test_allotted_and_bought_shares_of_one_company_sell_oldest_acquisition_first(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    two_lots(session, account)
    trade(session, account, SPUN, entry(BUY, date(2022, 5, 5), "2", "40"))
    demerge(session, firms.mother, firms.spun)
    trade(session, account, SPUN, entry(BUY, date(2024, 3, 1), "1", "45"))

    trade(session, account, SPUN, entry(SELL, date(2024, 6, 3), "13", "60"))

    book = book_of(session, InstrumentHolding(account.id, firms.spun.id))
    assert [(match.acquired_on, match.quantity, match.cost) for match in book.matches] == [
        (BOUGHT_2021, D(10), D(300)),
        (date(2022, 5, 5), D(2), D(80)),
        (BOUGHT_2023, D(1), D("60.303")),
    ]
    assert open_lots(session, account, firms.spun) == [
        (BOUGHT_2023, EX_DATE, D(4), D("241.212"), D(0)),
        (date(2024, 3, 1), date(2024, 3, 1), D(1), D(45), D(0)),
    ]


def test_a_chain_of_demergers_is_followed_in_whatever_order_it_is_entered(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    later = date(2025, 2, 3)

    demerge(session, firms.spun, firms.tiny, on=later, ratio=(2, 1), cost="50")
    assert open_lots(session, account, firms.tiny) == []
    demerge(session, firms.mother, firms.spun)

    assert open_lots(session, account, firms.spun) == [(BOUGHT_2021, EX_DATE, D(10), D(150), D(0))]
    assert open_lots(session, account, firms.tiny) == [(BOUGHT_2021, later, D(5), D(150), D(0))]
    assert with_dependents(session, [InstrumentHolding(account.id, firms.mother.id)]) == [
        InstrumentHolding(account.id, firms.mother.id),
        InstrumentHolding(account.id, firms.spun.id),
        InstrumentHolding(account.id, firms.tiny.id),
    ]

    # A change at the top reaches the bottom of the chain, stored rows included.
    trade(session, account, MOTHER, entry(BUY, date(2022, 2, 2), "4", "50"))
    assert open_lots(session, account, firms.tiny) == [
        (BOUGHT_2021, later, D(5), D(150), D(0)),
        (date(2022, 2, 2), later, D(2), D(30), D(0)),
    ]
    rows = session.scalars(
        select(Lot).where(Lot.instrument_id == firms.tiny.id).order_by(Lot.acquired_on)
    ).all()
    assert [(row.acquired_on, row.available_from, row.remaining_quantity) for row in rows] == [
        (BOUGHT_2021, later, D(5)),
        (date(2022, 2, 2), later, D(2)),
    ]
    assert [session.get_one(Lot, row.parent_lot_id).instrument_id for row in rows] == [
        firms.spun.id,
        firms.spun.id,
    ]


def test_a_demerger_that_would_close_a_loop_is_refused(session: Session, firms: Firms) -> None:
    demerge(session, firms.mother, firms.spun)
    demerge(session, firms.spun, firms.tiny, on=date(2025, 2, 3))

    with pytest.raises(LedgerRefusedError, match="SPUNCO already comes from MOTHERCO"):
        demerge(session, firms.spun, firms.mother, on=date(2025, 6, 2))
    with pytest.raises(LedgerRefusedError, match="TINYCO already comes from MOTHERCO"):
        demerge(session, firms.tiny, firms.mother, on=date(2025, 6, 2))


def test_an_action_on_the_day_a_demerger_allots_the_companys_shares_is_refused(
    session: Session, firms: Firms
) -> None:
    demerge(session, firms.mother, firms.spun)

    with pytest.raises(LedgerRefusedError, match="SPUNCO is allotted shares in a demerger"):
        actions.add_action(session, firms.spun, SPLIT, EX_DATE, 1, 2, now=NOW)
    with pytest.raises(LedgerRefusedError, match="SPUNCO is allotted shares in a demerger"):
        demerge(session, firms.spun, firms.tiny)

    actions.add_action(session, firms.tiny, BONUS, date(2025, 2, 3), 1, 1, now=NOW)
    with pytest.raises(LedgerRefusedError, match="TINYCO has a bonus of its own"):
        demerge(session, firms.spun, firms.tiny, on=date(2025, 2, 3))


@pytest.mark.parametrize(
    ("cost", "message"),
    [
        (None, "needs the percent of the cost"),
        ("0", "above 0% and below 100%"),
        ("100", "above 0% and below 100%"),
        ("12.34567", "at most 4 decimal places"),
    ],
)
def test_a_demerger_without_a_usable_cost_share_is_refused(
    session: Session, firms: Firms, cost: str | None, message: str
) -> None:
    with pytest.raises(InvalidEntryError, match=message):
        actions.add_action(
            session,
            firms.mother,
            DEMERGER,
            EX_DATE,
            1,
            1,
            now=NOW,
            child=firms.spun,
            cost_share_percent=None if cost is None else D(cost),
        )


def test_a_demerger_names_another_company_and_nothing_else_does(
    session: Session, firms: Firms
) -> None:
    with pytest.raises(InvalidEntryError, match="needs the share of the company that left"):
        actions.add_action(
            session, firms.mother, DEMERGER, EX_DATE, 1, 1, now=NOW, cost_share_percent=D(30)
        )
    with pytest.raises(InvalidEntryError, match="cannot be demerged from itself"):
        demerge(session, firms.mother, firms.mother)
    with pytest.raises(InvalidEntryError, match="Only a demerger names another share"):
        actions.add_action(session, firms.mother, SPLIT, EX_DATE, 1, 2, now=NOW, child=firms.spun)
    with pytest.raises(InvalidEntryError, match="is after today"):
        demerge(session, firms.mother, firms.spun, on=TODAY + timedelta(days=1))
    demerge(session, firms.mother, firms.spun)
    with pytest.raises(LedgerRefusedError, match="already has a demerger with ex-date"):
        demerge(session, firms.mother, firms.tiny)


def test_a_demerger_allots_nothing_where_nothing_was_held_and_each_account_gets_its_own(
    session: Session, firms: Firms
) -> None:
    main, other, late = demat(session), demat(session, "Other"), demat(session, "Late")
    trade(session, main, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    trade(session, other, MOTHER, entry(BUY, BOUGHT_2023, "4", "200"))
    trade(session, late, MOTHER, entry(BUY, date(2024, 2, 1), "5", "70"))

    demerge(session, firms.mother, firms.spun, ratio=(2, 1))

    assert open_lots(session, main, firms.spun) == [(BOUGHT_2021, EX_DATE, D(5), D(300), D(0))]
    assert open_lots(session, other, firms.spun) == [(BOUGHT_2023, EX_DATE, D(2), D(240), D(0))]
    assert open_lots(session, late, firms.mother) == [
        (date(2024, 2, 1), date(2024, 2, 1), D(5), D(350), D(0))
    ]
    assert InstrumentHolding(late.id, firms.spun.id) not in holdings(session)


def test_the_cash_for_a_fraction_of_a_share_is_entered_as_a_sell_of_the_fraction(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "5", "100"))
    demerge(session, firms.mother, firms.spun, ratio=(2, 1), cost="40")
    close(session, firms.spun, date(2026, 11, 19), "90")
    assert open_lots(session, account, firms.spun) == [
        (BOUGHT_2021, EX_DATE, D("2.5"), D(200), D(0))
    ]

    (group,) = portfolio(session, NOW).accounts
    (spun,) = [row for row in group.holdings if row.label == "SPUNCO"]
    assert spun.issues == (
        "The lots hold 2.5, and a demat holds whole shares. A bonus or demerger allotted the 0.5 "
        "of a share and the company paid cash for it: enter that on the Import screen as a sell "
        "of 0.5 on the day the cash came, at the cash divided by 0.5.",
    )

    with pytest.raises(InvalidEntryError, match="must be a whole number"):
        trade(session, account, SPUN, entry(BUY, date(2024, 2, 20), "0.5", "90"))
    with (
        pytest.raises(InvalidEntryError, match=r"this sell of 0.3 would leave 2.2"),
        session.begin_nested(),
    ):
        trade(session, account, SPUN, entry(SELL, date(2024, 2, 20), "0.3", "90"))

    trade(session, account, SPUN, entry(SELL, date(2024, 2, 20), "0.5", "90"))

    assert open_lots(session, account, firms.spun) == [(BOUGHT_2021, EX_DATE, D(2), D(160), D(0))]
    book = book_of(session, InstrumentHolding(account.id, firms.spun.id))
    assert [(m.quantity, m.proceeds, m.cost) for m in book.matches] == [(D("0.5"), D(45), D(40))]
    (group,) = portfolio(session, NOW).accounts
    assert [row.issues for row in group.holdings] == [(), ()]


def test_a_dividend_on_allotted_shares_is_taken_from_the_ex_date(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    demerge(session, firms.mother, firms.spun)

    with pytest.raises(LedgerRefusedError, match="before SPUNCO was first held"):
        payouts.add_payout(
            session,
            account.id,
            InstrumentRef(SPUN),
            PayoutEntry(EX_DATE - timedelta(days=1), D(50), D(0)),
            now=NOW,
        )
    row = payouts.add_payout(
        session,
        account.id,
        InstrumentRef(SPUN),
        PayoutEntry(date(2024, 8, 1), D(50), D(0)),
        now=NOW,
    )

    assert row.instrument_id == firms.spun.id


def sync(session: Session, account: Account, quantities: dict[Instrument, str]) -> None:
    """Groww's holdings as of this morning: its quantity of each company."""
    at = NOW - timedelta(hours=7)
    for row, quantity in quantities.items():
        session.add(
            HoldingSnapshot(
                source=Source.GROWW,
                account_id=account.id,
                instrument_id=row.id,
                as_of=at.astimezone(IST).date(),
                quantity=D(quantity),
                average_price=D(100),
                fetched_at=at,
            )
        )
    result = LoginResult(LoginStatus.OK, at, None, at + timedelta(hours=20), 200)
    record(session, result, synced=len(quantities))
    session.flush()


def test_confirming_the_demerger_alone_reconciles_a_holding_of_allotted_shares(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    sync(session, account, {firms.mother: "10", firms.spun: "10"})
    for row in (firms.mother, firms.spun):
        close(session, row, date(2026, 11, 19), "90")

    before = checks(session)
    assert before[firms.spun.id].status is Reconciliation.NO_LOTS
    assert [row.label for row in portfolio(session, NOW).without_lots] == ["SPUNCO"]

    demerge(session, firms.mother, firms.spun)

    after = checks(session)
    assert (after[firms.spun.id].status, after[firms.spun.id].held) == (
        Reconciliation.RECONCILED,
        D(10),
    )
    assert after[firms.mother.id].status is Reconciliation.RECONCILED
    book = portfolio(session, NOW)
    assert book.without_lots == []
    (group,) = book.accounts
    by_label = {row.label: row for row in group.holdings}
    spun, mother = by_label["SPUNCO"], by_label["MOTHERCO"]
    assert (spun.quantity, spun.cost, spun.value, spun.gain) == (D(10), D(300), D(900), D(600))
    assert (mother.quantity, mother.cost, mother.value) == (D(10), D(700), D(900))
    # No money moved, so neither holding has a rate of its own; the total has every flow.
    assert (spun.xirr.percent, spun.xirr.reason) == (None, DEMERGER_NO_RATE)
    assert (mother.xirr.percent, mother.xirr.reason) == (None, DEMERGER_NO_RATE)
    assert (book.totals.invested, book.totals.value) == (D(1000), D(1800))
    assert book.totals.xirr.percent is not None


def test_a_holding_whose_parent_ledger_does_not_add_up_is_marked(
    session: Session, firms: Firms
) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    demerge(session, firms.mother, firms.spun)
    # A sell with no lot, written past the ledger's own refusal, as a bad import could leave.
    session.add(
        Transaction(
            account_id=account.id,
            instrument_id=firms.mother.id,
            type=SELL,
            trade_date=date(2020, 1, 6),
            quantity=D(2),
            price=D(100),
            amount=D(200),
            source=Source.MANUAL,
            source_ref="made-up-oversell",
        )
    )
    session.flush()

    book = book_of(session, InstrumentHolding(account.id, firms.spun.id))

    assert [issue.kind for issue in book.issues] == [IssueKind.UNSETTLED_ALLOTMENT]
    assert describe(book.issues[0], book).startswith(
        "The shares allotted in the demerger with ex-date 15 Jan 2024 (corporate action "
    )
    assert "the holding it was demerged from has 1 issue of its own" in book.issues[0].message


@pytest.fixture
def rules(session: Session) -> None:
    sync_tax_rules(session, now=NOW)


def test_a_sell_preview_counts_the_holding_period_from_the_parent_lots_date(
    session: Session, firms: Firms, rules: None
) -> None:
    account = demat(session)
    recent = date(2026, 10, 1)
    trade(session, account, MOTHER, entry(BUY, BOUGHT_2021, "10", "100"))
    trade(session, account, MOTHER, entry(BUY, recent, "5", "200"))
    demerge(session, firms.mother, firms.spun, on=date(2026, 11, 2))
    close(session, firms.spun, date(2026, 11, 19), "80")

    found = preview(
        session,
        account_id=account.id,
        target_key=SPUN,
        quantity=D(12),
        sale_date=None,
        price=None,
        now=NOW,
    )

    assert [
        (
            lot.item.match.acquired_on,
            lot.item.match.quantity,
            lot.item.term.term,
            lot.item.gain,
            lot.item.cannot_estimate,
        )
        for lot in found.worked.lots
    ] == [
        (BOUGHT_2021, D(10), TaxTerm.LONG, D(500), None),
        (recent, D(2), TaxTerm.SHORT, D(40), None),
    ]
    assert found.worked.lots[0].item.origin == (
        "Demerger from MOTHERCO 1:1 on 2 Nov 2026, from buy on 10 Mar 2021 (transaction "
        f"{found.worked.lots[0].item.match.lot.parent.transaction})"  # type: ignore[union-attr]
    )
    sheet = lot_sheet(
        session,
        InstrumentHolding(account.id, firms.spun.id),
        firms.spun,
        stored_rules(session),
        TODAY,
    )
    assert [(lot.term.term, lot.stt_paid, lot.months_held) for lot in sheet.open_lots] == [
        (TaxTerm.LONG, True, 68),
        (TaxTerm.SHORT, True, 1),
    ]
    mother = lot_sheet(
        session,
        InstrumentHolding(account.id, firms.mother.id),
        firms.mother,
        stored_rules(session),
        TODAY,
    )
    assert mother.open_lots[0].origin.startswith("After the demerger of SPUNCO on 2 Nov 2026, from")


def test_a_lot_from_before_february_2018_that_went_through_a_demerger_is_not_estimated(
    session: Session, firms: Firms, rules: None
) -> None:
    account = demat(session)
    trade(session, account, MOTHER, entry(BUY, date(2017, 6, 1), "10", "100"))
    trade(session, account, MOTHER, entry(BUY, date(2018, 6, 1), "10", "100"))
    demerge(session, firms.mother, firms.spun)
    for row in (firms.mother, firms.spun):
        close(session, row, date(2026, 11, 19), "80")

    for key in (SPUN, MOTHER):
        found = preview(
            session,
            account_id=account.id,
            target_key=key,
            quantity=D(20),
            sale_date=None,
            price=None,
            now=NOW,
        )
        old, newer = found.worked.lots
        assert old.item.cannot_estimate is not None
        assert "before 1 Feb 2018, and a demerger apportioned its cost" in old.item.cannot_estimate
        assert (newer.item.term.term, newer.item.cannot_estimate) == (TaxTerm.LONG, None)
        assert found.worked.year.sale_tax is None
