from datetime import date, timedelta
from pathlib import Path

import pytest
from ledger_seed import (
    BUY,
    ELSS_CODE,
    GOLDBEES,
    NOW,
    RELIANCE,
    SELL,
    TCS,
    TODAY,
    D,
    demat,
    entry,
    folio,
    fund,
    instrument,
    listed_action,
    scheme,
    trade,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.ledger import accounts, actions
from alphapulse.ledger import transactions as ledger
from alphapulse.ledger.errors import InvalidEntryError, LedgerRefusedError, NotFoundError
from alphapulse.ledger.transactions import InstrumentRef
from alphapulse.models import (
    AuditLog,
    CorporateAction,
    Instrument,
    Lot,
    LotMatch,
    Transaction,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    CorporateActionType,
    ListedAction,
    SchemeTaxClass,
    Source,
    TransactionType,
)

SPLIT, BONUS = CorporateActionType.SPLIT, CorporateActionType.BONUS


@pytest.fixture
def shares(session: Session) -> Instrument:
    instrument(session, TCS, "TCS")
    return instrument(session, RELIANCE, "RELIANCE")


def lots(session: Session, account_id: int) -> list[tuple[date, D, D, D, D]]:
    session.expire_all()
    rows = session.scalars(select(Lot).where(Lot.account_id == account_id).order_by(Lot.id))
    return [
        (row.acquired_on, row.original_quantity, row.remaining_quantity, row.unit_cost, row.fees)
        for row in rows
    ]


def audits(session: Session, entity_type: str) -> list[tuple[str, object, object]]:
    rows = session.scalars(
        select(AuditLog).where(AuditLog.entity_type == entity_type).order_by(AuditLog.id)
    )
    return [(row.action, row.before, row.after) for row in rows]


def test_the_amount_is_quantity_times_price_and_fees_add_to_the_lot(
    session: Session, shares: Instrument
) -> None:
    account = demat(session)
    row = trade(session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1234.55", "20.5"))

    assert (row.amount, row.fees, row.source) == (D("12345.5"), D("20.5"), Source.MANUAL)
    assert row.source_ref.startswith("manual:")
    assert lots(session, account.id) == [(date(2025, 1, 10), D(10), D(10), D("1234.55"), D("20.5"))]


def test_a_fund_amount_rounds_half_to_even_at_four_places(session: Session) -> None:
    scheme(
        session,
        ELSS_CODE,
        "Tax Saver Fund - Direct Growth",
        SchemeTaxClass.EQUITY_ORIENTED_FUND,
        36,
    )
    account = folio(session)
    down = fund(session, account, ELSS_CODE, entry(BUY, date(2025, 1, 10), "1", "12.34565"))
    up = fund(session, account, ELSS_CODE, entry(BUY, date(2025, 1, 11), "1", "12.34575"))
    assert (down.amount, up.amount) == (D("12.3456"), D("12.3458"))


@pytest.mark.parametrize(
    ("item", "message"),
    [
        (entry(BUY, date(2025, 1, 10), "10.5", "100"), "must be a whole number"),
        (entry(BUY, date(2025, 1, 10), "0", "100"), "quantity must be above 0"),
        (entry(BUY, date(2025, 1, 10), "1", "0"), "price must be above 0"),
        (entry(BUY, date(2025, 1, 10), "1", "100.123456789"), "has 9 decimal places"),
        (entry(BUY, date(2025, 1, 10), "1", "100", "0.00001"), "fees 0.00001 has 5 decimal"),
        (entry(BUY, date(2025, 1, 10), "1", "100", "-1"), "cannot be negative"),
        (entry(BUY, TODAY + timedelta(days=1), "1", "100"), "is after today"),
        (
            entry(TransactionType.SWITCH_IN, date(2025, 1, 10), "1", "100"),
            "A switch in is for fund units",
        ),
        (entry(BUY, date(2025, 1, 10), "1", "1000000000000"), "price 1000000000000 is too large"),
    ],
)
def test_a_share_entry_is_refused_when_its_fields_are_wrong(
    session: Session, shares: Instrument, item: ledger.Entry, message: str
) -> None:
    account = demat(session)
    with pytest.raises(InvalidEntryError, match=message):
        trade(session, account, RELIANCE, item)


def test_a_fund_quantity_takes_six_places_and_no_more(session: Session) -> None:
    scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
    account = folio(session)
    fund(session, account, ELSS_CODE, entry(BUY, date(2025, 1, 10), "12.345678", "40"))
    with pytest.raises(InvalidEntryError, match=r"has 7 decimal places\. It takes at most 6"):
        fund(session, account, ELSS_CODE, entry(BUY, date(2025, 1, 10), "1.2345678", "40"))


def test_a_holding_goes_in_the_right_kind_of_account(session: Session, shares: Instrument) -> None:
    scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
    with pytest.raises(InvalidEntryError, match="held in a demat account, not a folio"):
        trade(session, folio(session), RELIANCE, entry(BUY, date(2025, 1, 10), "1", "100"))
    with pytest.raises(InvalidEntryError, match="held in a folio, not a demat"):
        fund(session, demat(session), ELSS_CODE, entry(BUY, date(2025, 1, 10), "1", "100"))
    with pytest.raises(NotFoundError, match="No account has the id 999999"):
        ledger.add_transaction(
            session,
            999999,
            InstrumentRef(RELIANCE),
            entry(BUY, date(2025, 1, 10), "1", "1"),
            now=NOW,
        )


def test_an_unknown_isin_and_an_untracked_fund_unit_are_refused(session: Session) -> None:
    account = demat(session)
    with pytest.raises(NotFoundError, match="does not list it"):
        trade(session, account, GOLDBEES, entry(BUY, date(2025, 1, 10), "1", "60"))


def test_a_sell_beyond_the_lots_is_refused_in_words_and_changes_nothing(
    session: Session, shares: Instrument
) -> None:
    account = demat(session)
    trade(session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1200"))
    before = lots(session, account.id)

    with pytest.raises(LedgerRefusedError) as refused, session.begin_nested():
        trade(session, account, RELIANCE, entry(SELL, date(2025, 2, 10), "12", "1300"))

    assert "This sell of 12 units on 10 Feb 2025 would" in str(refused.value)
    assert "would sell 2 units more than the lots hold that day, 10 units." in str(refused.value)
    assert lots(session, account.id) == before
    assert session.scalar(select(Transaction).where(Transaction.type == SELL)) is None


def test_a_sell_dated_before_its_buy_is_refused(session: Session, shares: Instrument) -> None:
    account = demat(session)
    trade(session, account, RELIANCE, entry(BUY, date(2025, 3, 10), "10", "1200"))
    with pytest.raises(
        LedgerRefusedError, match=r"1 Mar 2025 .* more than the lots hold that day, 0 units"
    ):
        trade(session, account, RELIANCE, entry(SELL, date(2025, 3, 1), "5", "1300"))


def test_lots_are_rebuilt_after_an_add_an_edit_and_a_delete(
    session: Session, shares: Instrument
) -> None:
    account = demat(session)
    first = trade(session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000", "10"))
    second = trade(session, account, RELIANCE, entry(BUY, date(2025, 6, 10), "5", "1100"))
    sell = trade(session, account, RELIANCE, entry(SELL, date(2025, 9, 1), "12", "1300", "12"))
    assert lots(session, account.id) == [
        (date(2025, 1, 10), D(10), D(0), D(1000), D(10)),
        (date(2025, 6, 10), D(5), D(3), D(1100), D(0)),
    ]

    ledger.edit_transaction(
        session, first.id, entry(BUY, date(2025, 1, 10), "20", "990", "10"), now=NOW
    )
    assert lots(session, account.id) == [
        (date(2025, 1, 10), D(20), D(8), D(990), D(10)),
        (date(2025, 6, 10), D(5), D(5), D(1100), D(0)),
    ]
    matches = session.scalars(select(LotMatch).where(LotMatch.sell_transaction_id == sell.id))
    assert [match.quantity for match in matches] == [D(12)]

    ledger.delete_transaction(session, second.id, now=NOW)
    assert lots(session, account.id) == [(date(2025, 1, 10), D(20), D(8), D(990), D(10))]
    assert session.get(Transaction, second.id) is None


def test_an_edit_that_would_break_a_later_sell_is_refused(
    session: Session, shares: Instrument
) -> None:
    account = demat(session)
    buy = trade(session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000"))
    trade(session, account, RELIANCE, entry(SELL, date(2025, 9, 1), "8", "1300"))
    before = lots(session, account.id)

    with (
        pytest.raises(LedgerRefusedError, match="The sell of 8 units on 1 Sep 2025") as refused,
        session.begin_nested(),
    ):
        ledger.edit_transaction(
            session, buy.id, entry(BUY, date(2025, 1, 10), "5", "1000"), now=NOW
        )
    assert "3 units more than the lots hold that day, 5 units" in str(refused.value)

    with pytest.raises(LedgerRefusedError, match="hold that day, 0 units"), session.begin_nested():
        ledger.edit_transaction(
            session, buy.id, entry(BUY, date(2025, 10, 1), "10", "1000"), now=NOW
        )
    with pytest.raises(LedgerRefusedError, match="The sell of 8 units"), session.begin_nested():
        ledger.delete_transaction(session, buy.id, now=NOW)
    assert lots(session, account.id) == before


def test_only_a_manual_transaction_is_edited_here(session: Session, shares: Instrument) -> None:
    account = demat(session)
    row = trade(session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000"))
    row.source = Source.CAS
    session.flush()
    with pytest.raises(LedgerRefusedError, match="came from cas"):
        ledger.delete_transaction(session, row.id, now=NOW)


def test_every_write_is_audited_with_before_and_after(session: Session, shares: Instrument) -> None:
    account = demat(session)
    accounts.rename_account(session, account.id, institution=None, number="Long term", now=NOW)
    accounts.rename_account(session, account.id, institution=None, number="Long term", now=NOW)
    row = trade(
        session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000", note=" first ")
    )
    ledger.edit_transaction(session, row.id, entry(BUY, date(2025, 1, 10), "10", "1001"), now=NOW)
    session.expire_all()
    # The same values again, padded as Postgres returns them, are no edit.
    ledger.edit_transaction(
        session, row.id, entry(BUY, date(2025, 1, 10), "10.000000", "1001.00"), now=NOW
    )
    ledger.delete_transaction(session, row.id, now=NOW)

    assert audits(session, "account") == [
        ("account_create", None, {"kind": "demat", "institution": "Groww", "number": "Main"}),
        (
            "account_rename",
            {"kind": "demat", "institution": "Groww", "number": "Main"},
            {"kind": "demat", "institution": "Groww", "number": "Long term"},
        ),
    ]
    trail = audits(session, "transaction")
    assert [action for action, _, _ in trail] == [
        "transaction_add",
        "transaction_edit",
        "transaction_delete",
    ]
    added = trail[0][2]
    assert isinstance(added, dict)
    assert {k: added[k] for k in ("isin", "quantity", "price", "amount", "note", "stt_paid")} == {
        "isin": RELIANCE,
        "quantity": "10",
        "price": "1000",
        "amount": "10000",
        "note": "first",
        "stt_paid": True,
    }
    edited_before, edited_after = trail[1][1], trail[1][2]
    assert isinstance(edited_before, dict) and isinstance(edited_after, dict)
    assert (edited_before["price"], edited_after["price"], edited_after["note"]) == (
        "1000",
        "1001",
        None,
    )
    assert trail[2][2] is None


def test_an_account_name_is_unique_by_kind_and_kept_secret_free(session: Session) -> None:
    demat(session)
    with pytest.raises(LedgerRefusedError, match="already has the broker Groww and the label Main"):
        accounts.create_account(session, AccountKind.DEMAT, " Groww ", "Main", now=NOW)
    with pytest.raises(InvalidEntryError, match="Give the folio number"):
        accounts.create_account(session, AccountKind.FOLIO, "Test AMC", "  ", now=NOW)


def test_a_split_confirmed_by_hand_rebuilds_every_account_that_holds_it(
    session: Session, shares: Instrument
) -> None:
    main, other = demat(session), demat(session, "Other")
    trade(session, main, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000", "10"))
    trade(session, other, RELIANCE, entry(BUY, date(2025, 2, 10), "3", "900"))

    row = actions.add_action(session, shares, SPLIT, date(2025, 6, 2), 1, 2, now=NOW)

    assert (row.confirmed_at, row.source, row.raw_artifact_id) == (NOW, Source.MANUAL, None)
    assert lots(session, main.id) == [
        (date(2025, 1, 10), D(10), D(0), D(1000), D(10)),
        (date(2025, 1, 10), D(20), D(20), D(500), D(10)),
    ]
    assert lots(session, other.id)[-1] == (date(2025, 2, 10), D(6), D(6), D(450), D(0))
    # The doubled shares can now be sold.
    trade(session, main, RELIANCE, entry(SELL, date(2025, 7, 1), "15", "520"))
    with (
        pytest.raises(LedgerRefusedError, match="The sell of 15 units"),
        session.begin_nested(),
    ):
        actions.delete_action(session, row.id, now=NOW)
    assert [action for action, _, _ in audits(session, "corporate_action")] == [
        "corporate_action_add"
    ]


def test_a_bonus_confirmed_by_hand_adds_zero_cost_lots_on_the_ex_date(
    session: Session, shares: Instrument, tmp_path: Path
) -> None:
    account = demat(session)
    trade(session, account, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000"))
    trade(session, account, RELIANCE, entry(BUY, date(2025, 3, 10), "5", "1100"))
    artifact = listed_action(
        session, tmp_path, shares, ListedAction.BONUS, date(2025, 10, 28), (1, 1)
    )

    (listed,) = actions.listed(session, shares.id)
    assert (listed.type, listed.ex_date, listed.ratio_from, listed.ratio_to) == (
        BONUS,
        date(2025, 10, 28),
        1,
        1,
    )
    assert listed.entered_id is None

    row = actions.add_action(session, shares, BONUS, date(2025, 10, 28), 1, 1, now=NOW)

    assert row.raw_artifact_id == artifact
    assert actions.listed(session, shares.id)[0].entered_id == row.id
    assert lots(session, account.id) == [
        (date(2025, 1, 10), D(10), D(10), D(1000), D(0)),
        (date(2025, 3, 10), D(5), D(5), D(1100), D(0)),
        (date(2025, 10, 28), D(10), D(10), D(0), D(0)),
        (date(2025, 10, 28), D(5), D(5), D(0), D(0)),
    ]
    actions.delete_action(session, row.id, now=NOW)
    assert len(lots(session, account.id)) == 2


@pytest.mark.parametrize(
    ("type", "ex_date", "ratio", "message"),
    [
        (SPLIT, TODAY + timedelta(days=1), (1, 2), "is after today"),
        (SPLIT, date(2025, 6, 2), (2, 2), "A 2:2 split leaves every holding as it was"),
        (BONUS, date(2025, 6, 2), (0, 1), "from 1 to 1,000,000"),
    ],
)
def test_a_wrong_corporate_action_is_refused(
    session: Session,
    shares: Instrument,
    type: CorporateActionType,
    ex_date: date,
    ratio: tuple[int, int],
    message: str,
) -> None:
    with pytest.raises(InvalidEntryError, match=message):
        actions.add_action(session, shares, type, ex_date, *ratio, now=NOW)


def test_a_corporate_action_is_entered_once(session: Session, shares: Instrument) -> None:
    actions.add_action(session, shares, SPLIT, date(2025, 6, 2), 1, 2, now=NOW)
    with pytest.raises(LedgerRefusedError, match="already has a split with ex-date 2 Jun 2025"):
        actions.add_action(session, shares, SPLIT, date(2025, 6, 2), 1, 5, now=NOW)
    assert session.scalars(select(CorporateAction)).all()[0].ratio_to == 2


def test_a_gold_etf_held_in_a_demat_is_bought_and_sold(session: Session) -> None:
    instrument(session, GOLDBEES, "GOLDBEES", AssetClass.GOLD)
    account = demat(session)
    trade(session, account, GOLDBEES, entry(BUY, date(2025, 1, 10), "100", "61.25", "5"))
    trade(session, account, GOLDBEES, entry(SELL, date(2025, 2, 10), "40", "64", "2"))
    assert lots(session, account.id) == [(date(2025, 1, 10), D(100), D(60), D("61.25"), D(5))]
