"""Importing Groww's stocks trade export into the ledger: an instrument's trades go in only
when they account for the whole holding Groww reports. Every trade here is made up.
"""

import logging
import stat
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from ledger_seed import BUY, entry, instrument, trade
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from trade_workbook import CLIENT_CODE, HOLDER, Line, line, workbook
from upstox_listing import list_on_upstox

from alphapulse.clock import IST
from alphapulse.groww.sync import LoginResult, record
from alphapulse.groww.trade_import import (
    ARTIFACT_NAME,
    TradeImport,
    TradeImportRefusedError,
    Verdict,
    import_trades,
)
from alphapulse.holdings.broker import Reconciliation, checks
from alphapulse.ledger import accounts, actions
from alphapulse.models import (
    Account,
    AuditLog,
    HoldingSnapshot,
    Instrument,
    Lot,
    RawArtifact,
    Transaction,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    CorporateActionType,
    LoginStatus,
    Source,
    TransactionType,
)
from alphapulse.raw_store import RawStore
from alphapulse.tax.preview import preview

# Monday 23 Nov 2026, after the morning sync.
SYNCED = datetime(2026, 11, 23, 8, 50, tzinfo=IST)
NOW = SYNCED + timedelta(hours=2)
ALPHA = ("INE000A01011", "ALPHA")
BETA = ("INE000B01012", "BETA")
GAMMA = ("INE000C01013", "GAMMA")
GOLD = ("INF000G01014", "TESTGOLD")
UNLISTED = ("INE999Z01019", "NOWHERE")


class Desk:
    """A Groww demat with a holdings sync, and imports into it."""

    def __init__(self, session: Session, tmp_path: Path) -> None:
        self.session = session
        self.store = RawStore(tmp_path / "raw")
        self.account = accounts.create_account(
            session, AccountKind.DEMAT, "Groww", "Main", now=SYNCED
        )
        for isin, symbol in (ALPHA, BETA, GAMMA):
            list_on_upstox(session, isin, symbol, f"{symbol} Test Ltd")

    def sync(self, holdings: dict[tuple[str, str], str], at: datetime = SYNCED) -> None:
        """Groww's holdings as of `at`: its quantity of each name."""
        for (isin, symbol), quantity in holdings.items():
            row = self.session.scalars(
                select(Instrument).where(Instrument.isin == isin)
            ).one_or_none() or instrument(self.session, isin, symbol)
            self.session.add(
                HoldingSnapshot(
                    source=Source.GROWW,
                    account_id=self.account.id,
                    instrument_id=row.id,
                    as_of=at.astimezone(IST).date(),
                    quantity=Decimal(quantity),
                    average_price=Decimal(100),
                    fetched_at=at,
                )
            )
        result = LoginResult(LoginStatus.OK, at, None, at + timedelta(hours=20), 200)
        record(self.session, result, synced=len(holdings))
        self.session.flush()

    def load(self, *lines: Line, check_only: bool = False, now: datetime = NOW) -> TradeImport:
        return import_trades(
            self.session, self.store, content=workbook(lines), now=now, check_only=check_only
        )

    def transactions(self, stock: tuple[str, str]) -> list[Transaction]:
        return list(
            self.session.scalars(
                select(Transaction)
                .join(Instrument, Instrument.id == Transaction.instrument_id)
                .where(Instrument.isin == stock[0])
                .order_by(Transaction.executed_at, Transaction.id)
            )
        )

    def status(self, stock: tuple[str, str]) -> Reconciliation:
        id_ = self.session.scalars(select(Instrument.id).where(Instrument.isin == stock[0])).one()
        return checks(self.session)[id_].status

    def count(self, model: type) -> int:
        return self.session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def desk(session: Session, tmp_path: Path) -> Desk:
    return Desk(session, tmp_path)


def outcome(result: TradeImport, stock: tuple[str, str]) -> tuple[Verdict, int, str | None]:
    (found,) = [item for item in result.outcomes if item.isin == stock[0]]
    return found.verdict, found.added, found.reason


def test_trades_that_account_for_the_whole_holding_become_transactions_and_lots(
    desk: Desk,
) -> None:
    desk.sync({ALPHA: "7"})

    result = desk.load(
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(ALPHA, "BUY", "5.0", "620.5", "12-05-2026 02:15 PM", "1002", exchange="BSE"),
        line(ALPHA, "SELL", "3.0", "450.0", "03-08-2026 09:20 AM", "1003"),
    )

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 3, None)
    first, second, sold = desk.transactions(ALPHA)
    assert (first.type, first.quantity, first.amount, first.price) == (
        TransactionType.BUY,
        Decimal(5),
        Decimal("500"),
        Decimal("100"),
    )
    assert (first.source, first.source_ref) == (Source.GROWW, "NSE:1001:2026-04-06")
    assert (first.trade_date, first.executed_at) == (
        date(2026, 4, 6),
        datetime(2026, 4, 6, 4, 45, tzinfo=UTC),
    )
    assert (first.fees, first.stt_paid, first.account_id) == (Decimal(0), True, desk.account.id)
    assert (second.source_ref, second.price) == ("BSE:1002:2026-05-12", Decimal("124.1"))
    assert (sold.type, sold.amount) == (TransactionType.SELL, Decimal("450"))
    lots = desk.session.scalars(select(Lot).order_by(Lot.acquired_on)).all()
    assert [(lot.acquired_on, lot.remaining_quantity) for lot in lots] == [
        (date(2026, 4, 6), Decimal(2)),
        (date(2026, 5, 12), Decimal(5)),
    ]
    assert desk.status(ALPHA) is Reconciliation.RECONCILED


def test_an_imported_holding_gets_a_sell_preview(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})
    desk.load(line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"))

    found = preview(
        desk.session,
        account_id=desk.account.id,
        target_key=ALPHA[0],
        quantity=Decimal(2),
        sale_date=None,
        price=Decimal(150),
        now=NOW,
    )

    assert found is not None


def test_a_price_that_does_not_end_is_rounded_to_8_places_and_the_amount_stays_exact(
    desk: Desk,
) -> None:
    desk.sync({ALPHA: "3"})

    desk.load(line(ALPHA, "BUY", "3.0", "100.0", "06-04-2026 10:15 AM", "1001"))

    (row,) = desk.transactions(ALPHA)
    assert (row.amount, row.price) == (Decimal("100"), Decimal("33.33333333"))
    (lot,) = desk.session.scalars(select(Lot)).all()
    assert lot.unit_cost == Decimal("33.33333333")


def test_a_sell_of_shares_bought_before_the_file_leaves_the_instrument_untouched(
    desk: Desk,
) -> None:
    desk.sync({ALPHA: "5", BETA: "20"})

    result = desk.load(
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(BETA, "BUY", "10.0", "900.0", "08-04-2026 10:00 AM", "2001"),
        line(BETA, "SELL", "40.0", "4000.0", "15-04-2026 10:40 AM", "2002"),
    )

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 1, None)
    assert outcome(result, BETA) == (
        Verdict.SKIPPED,
        0,
        "The sell of 40 on 15 Apr 2026 is 30 more than the trades on file had bought by then, "
        "so earlier buys are missing: export the earlier years too.",
    )
    assert desk.transactions(BETA) == []
    assert desk.status(BETA) is Reconciliation.NO_LOTS


def test_trades_that_end_below_what_groww_holds_are_not_imported(desk: Desk) -> None:
    desk.sync({ALPHA: "30"})

    result = desk.load(
        line(ALPHA, "BUY", "10.0", "1000.0", "06-04-2026 10:15 AM", "1001"),
        line(ALPHA, "BUY", "4.0", "420.0", "09-06-2026 10:15 AM", "1002"),
    )

    verdict, added, reason = outcome(result, ALPHA)
    assert (verdict, added) == (Verdict.SKIPPED, 0)
    assert reason is not None
    assert reason.startswith(
        "The trades on file end at 14 but Groww holds 30: export the earlier years too."
    )
    assert (desk.transactions(ALPHA), desk.count(Lot)) == ([], 0)
    assert desk.status(ALPHA) is Reconciliation.NO_LOTS


def test_trades_that_end_above_what_groww_holds_are_not_imported(desk: Desk) -> None:
    desk.sync({ALPHA: "6"})

    result = desk.load(line(ALPHA, "BUY", "10.0", "1000.0", "06-04-2026 10:15 AM", "1001"))

    assert outcome(result, ALPHA) == (
        Verdict.SKIPPED,
        0,
        "The trades on file end at 10 but Groww holds 6, so a sell is missing: export up to today.",
    )


def test_a_name_groww_no_longer_lists_imports_only_when_its_trades_end_at_zero(
    desk: Desk,
) -> None:
    desk.sync({GAMMA: "1"})

    result = desk.load(
        line(ALPHA, "BUY", "4.0", "400.0", "06-04-2026 10:15 AM", "1001"),
        line(ALPHA, "SELL", "4.0", "480.0", "07-07-2026 10:15 AM", "1002"),
        line(BETA, "BUY", "4.0", "400.0", "06-04-2026 10:15 AM", "2001"),
        line(BETA, "SELL", "1.0", "120.0", "07-07-2026 10:15 AM", "2002"),
    )

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 2, None)
    assert outcome(result, BETA) == (
        Verdict.SKIPPED,
        0,
        "The trades on file end at 3 but Groww no longer lists it, so a sell is missing: "
        "export up to today.",
    )
    assert desk.status(ALPHA) is Reconciliation.RECONCILED


def test_a_buy_and_sell_on_one_day_do_not_read_as_a_short_sale(desk: Desk) -> None:
    desk.sync({ALPHA: "2"})

    result = desk.load(
        line(ALPHA, "SELL", "3.0", "330.0", "06-04-2026 10:00 AM", "1001"),
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 11:00 AM", "1002"),
    )

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 2, None)


def test_the_same_file_twice_adds_nothing(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})
    rows = [line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001")]
    desk.load(*rows)
    audited = desk.count(AuditLog)

    again = desk.load(*rows)

    assert outcome(again, ALPHA) == (Verdict.ALREADY_IMPORTED, 0, None)
    assert (len(desk.transactions(ALPHA)), desk.count(Lot)) == (1, 1)
    assert desk.count(AuditLog) == audited
    assert desk.count(RawArtifact) == 2  # the test catalogue and the one kept export


def test_the_same_trades_in_another_download_add_nothing(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})
    rows = [line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001")]
    desk.load(*rows)
    wider = workbook(rows, period="Order history for stocks from 01-01-2026 to 22-11-2026")

    again = import_trades(desk.session, desk.store, content=wider, now=NOW)

    assert (again.earlier_files, again.period_start) == (1, date(2026, 1, 1))
    assert outcome(again, ALPHA) == (Verdict.ALREADY_IMPORTED, 0, None)
    assert len(desk.transactions(ALPHA)) == 1


def test_a_kept_export_whose_file_is_gone_is_counted_and_the_import_goes_on(desk: Desk) -> None:
    desk.sync({ALPHA: "5", BETA: "4"})
    first = desk.load(line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"))
    kept = desk.session.get_one(RawArtifact, first.raw_artifact_id)
    desk.store.path(kept.sha256).unlink()

    result = desk.load(line(BETA, "BUY", "4.0", "400.0", "06-04-2026 10:15 AM", "2001"))

    assert (result.earlier_files, result.earlier_unreadable) == (0, 1)
    assert outcome(result, BETA) == (Verdict.IMPORTED, 1, None)
    assert len(desk.transactions(ALPHA)) == 1


def test_the_earlier_years_exported_later_complete_a_skipped_instrument(desk: Desk) -> None:
    desk.sync({ALPHA: "5", BETA: "8"})
    recent = [
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(BETA, "SELL", "2.0", "260.0", "15-04-2026 10:40 AM", "2002"),
    ]
    first = desk.load(*recent)
    assert outcome(first, BETA)[0] is Verdict.SKIPPED

    older = desk.load(line(BETA, "BUY", "10.0", "900.0", "12-01-2025 10:00 AM", "2001"))

    assert older.earlier_files == 1
    assert outcome(older, BETA) == (Verdict.IMPORTED, 2, None)
    assert outcome(older, ALPHA) == (Verdict.ALREADY_IMPORTED, 0, None)
    assert [row.trade_date for row in desk.transactions(BETA)] == [
        date(2025, 1, 12),
        date(2026, 4, 15),
    ]
    assert len(desk.transactions(ALPHA)) == 1
    assert desk.status(BETA) is Reconciliation.RECONCILED


def test_an_overlapping_file_adds_only_the_trades_not_yet_imported(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})
    bought = line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001")
    desk.load(bought)
    desk.sync({ALPHA: "3"}, at=SYNCED + timedelta(days=1))

    result = desk.load(
        bought,
        line(ALPHA, "SELL", "2.0", "260.0", "23-11-2026 10:40 AM", "1002"),
        now=NOW + timedelta(days=1),
    )

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 1, None)
    assert len(desk.transactions(ALPHA)) == 2
    assert desk.status(ALPHA) is Reconciliation.RECONCILED


def test_a_fuller_file_that_no_longer_adds_up_leaves_an_imported_instrument_as_it_was(
    desk: Desk,
) -> None:
    desk.sync({ALPHA: "5"})
    bought = line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001")
    desk.load(bought)

    result = desk.load(bought, line(ALPHA, "BUY", "2.0", "210.0", "09-04-2026 10:15 AM", "1002"))

    assert outcome(result, ALPHA) == (
        Verdict.SKIPPED,
        0,
        "The trades on file end at 7 but Groww holds 5, so a sell is missing: export up to today.",
    )
    assert len(desk.transactions(ALPHA)) == 1
    assert desk.status(ALPHA) is Reconciliation.RECONCILED


def test_an_imported_holding_that_drifted_from_groww_says_so(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})
    rows = [line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001")]
    desk.load(*rows)
    desk.sync({ALPHA: "1"}, at=SYNCED + timedelta(days=1))

    again = desk.load(*rows, now=NOW + timedelta(days=1))

    assert outcome(again, ALPHA) == (
        Verdict.ALREADY_IMPORTED,
        0,
        "Its lots hold 5 but Groww holds 1: export up to today and import again.",
    )


def test_checking_a_file_says_what_an_import_would_do_and_writes_nothing(
    desk: Desk, tmp_path: Path
) -> None:
    desk.sync({ALPHA: "5", BETA: "9"})
    before = (desk.count(Transaction), desk.count(RawArtifact), desk.count(AuditLog))

    result = desk.load(
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(BETA, "BUY", "1.0", "90.0", "06-04-2026 10:15 AM", "2001"),
        check_only=True,
    )

    assert (result.checked_only, result.raw_artifact_id) == (True, None)
    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 1, None)
    assert outcome(result, BETA)[0] is Verdict.SKIPPED
    assert (desk.count(Transaction), desk.count(RawArtifact), desk.count(AuditLog)) == before
    assert desk.count(Lot) == 0
    assert not (tmp_path / "raw").exists()
    assert desk.status(ALPHA) is Reconciliation.NO_LOTS


def test_a_row_that_did_not_execute_is_left_out_of_the_trades(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})

    result = desk.load(
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(ALPHA, "BUY", "9.0", "900.0", "08-04-2026 10:15 AM", "1002", status="Cancelled"),
    )

    assert (result.rows, result.executed, result.not_executed) == (2, 1, {"Cancelled": 1})
    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 1, None)


def test_an_instrument_with_an_unreadable_row_is_skipped_and_the_rest_imported(
    desk: Desk,
) -> None:
    desk.sync({ALPHA: "5", BETA: "4"})

    result = desk.load(
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(BETA, "BUY", "4.0", "400.0", "06-04-2026 10:15 AM", "2001"),
        line(BETA, "BUY", "1.5", "150.0", "08-04-2026 10:15 AM", "2002"),
    )

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 1, None)
    assert outcome(result, BETA) == (
        Verdict.SKIPPED,
        0,
        "Row 9 cannot be read: its quantity 1.5 is not a whole number of shares.",
    )
    assert desk.transactions(BETA) == []


def test_two_rows_with_one_exchange_id_on_one_day_skip_the_instrument(desk: Desk) -> None:
    desk.sync({ALPHA: "10"})

    result = desk.load(
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
    )

    assert outcome(result, ALPHA) == (
        Verdict.SKIPPED,
        0,
        "Rows 7 and 8 both carry NSE id 1001 on 6 Apr 2026, so they cannot be told apart from "
        "one trade stated twice.",
    )


def test_one_exchange_id_on_two_days_is_two_trades(desk: Desk) -> None:
    desk.sync({ALPHA: "10"})

    result = desk.load(
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(ALPHA, "BUY", "5.0", "500.0", "08-04-2026 10:15 AM", "1001"),
    )

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 2, None)


def test_a_trade_after_the_last_sync_waits_for_the_next_one(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})
    rows = [
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(ALPHA, "BUY", "2.0", "210.0", "23-11-2026 09:30 AM", "1002"),
    ]

    early = desk.load(*rows)

    assert outcome(early, ALPHA) == (
        Verdict.SKIPPED,
        0,
        "Its trade on 23 Nov 2026 is after Groww's holdings were last read, on 23 Nov 2026 at "
        "08:50 IST: run the Groww sync, then import again.",
    )
    desk.sync({ALPHA: "7"}, at=SYNCED + timedelta(days=1))
    later = desk.load(*rows, now=NOW + timedelta(days=1))
    assert outcome(later, ALPHA) == (Verdict.IMPORTED, 2, None)


def test_a_stored_split_is_applied_before_the_quantity_is_compared(desk: Desk) -> None:
    desk.sync({ALPHA: "20"})
    alpha = desk.session.scalars(select(Instrument).where(Instrument.isin == ALPHA[0])).one()
    actions.add_action(
        desk.session, alpha, CorporateActionType.SPLIT, date(2026, 6, 2), 1, 2, now=NOW
    )

    result = desk.load(line(ALPHA, "BUY", "10.0", "1000.0", "06-04-2026 10:15 AM", "1001"))

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 1, None)
    assert desk.status(ALPHA) is Reconciliation.RECONCILED


def demerge(desk: Desk, parent: tuple[str, str], child: tuple[str, str]) -> None:
    """Every 2 shares of `parent` held on 1 Jul 2026 got 1 of `child`, with 40% of the cost."""
    found = {
        row.isin: row
        for row in desk.session.scalars(
            select(Instrument).where(Instrument.isin.in_([parent[0], child[0]]))
        )
    }
    actions.add_action(
        desk.session,
        found[parent[0]],
        CorporateActionType.DEMERGER,
        date(2026, 7, 1),
        2,
        1,
        now=NOW,
        child=found[child[0]],
        cost_share_percent=Decimal(40),
    )


# ALPHA left BETA in a demerger: 10 BETA held gave 5 ALPHA, and 2 more ALPHA were bought.
BETA_BUY = line(BETA, "BUY", "10.0", "1000.0", "06-04-2026 10:15 AM", "3001")
ALPHA_BUY = line(ALPHA, "BUY", "2.0", "90.0", "03-08-2026 09:20 AM", "3002")


def test_shares_allotted_in_a_demerger_reconcile_once_it_is_confirmed_with_no_trade(
    desk: Desk,
) -> None:
    desk.sync({BETA: "10", ALPHA: "5"})
    result = desk.load(BETA_BUY)
    assert outcome(result, BETA) == (Verdict.IMPORTED, 1, None)
    assert desk.status(ALPHA) is Reconciliation.NO_LOTS

    demerge(desk, BETA, ALPHA)

    assert (desk.status(ALPHA), desk.status(BETA)) == (
        Reconciliation.RECONCILED,
        Reconciliation.RECONCILED,
    )
    assert desk.transactions(ALPHA) == []
    again = desk.load(BETA_BUY)
    assert [item.isin for item in again.outcomes] == [BETA[0]]
    assert outcome(again, BETA) == (Verdict.ALREADY_IMPORTED, 0, None)


def test_a_company_both_allotted_and_bought_imports_on_the_upload_after_the_demerger(
    desk: Desk,
) -> None:
    desk.sync({BETA: "10", ALPHA: "7"})

    first = desk.load(BETA_BUY, ALPHA_BUY)

    assert outcome(first, BETA) == (Verdict.IMPORTED, 1, None)
    verdict, added, reason = outcome(first, ALPHA)
    assert (verdict, added) == (Verdict.SKIPPED, 0)
    assert reason is not None and "end at 2 but Groww holds 7" in reason
    assert "a bonus, a split, a demerger or a transfer" in reason

    demerge(desk, BETA, ALPHA)
    assert desk.status(ALPHA) is Reconciliation.UNRECONCILED
    second = desk.load(BETA_BUY, ALPHA_BUY)

    assert outcome(second, ALPHA) == (Verdict.IMPORTED, 1, None)
    assert desk.status(ALPHA) is Reconciliation.RECONCILED
    lots = desk.session.scalars(
        select(Lot)
        .join(Instrument, Instrument.id == Lot.instrument_id)
        .where(Instrument.isin == ALPHA[0])
        .order_by(Lot.acquired_on)
    ).all()
    assert [
        (lot.acquired_on, lot.available_from, lot.remaining_quantity, lot.unit_cost) for lot in lots
    ] == [
        (date(2026, 4, 6), date(2026, 7, 1), Decimal(5), Decimal(80)),
        (date(2026, 8, 3), None, Decimal(2), Decimal(45)),
    ]


def test_a_company_that_left_another_is_settled_after_it_in_one_upload(desk: Desk) -> None:
    desk.sync({BETA: "10", ALPHA: "7"})
    demerge(desk, BETA, ALPHA)

    result = desk.load(ALPHA_BUY, BETA_BUY)

    assert [item.symbol for item in result.outcomes] == ["ALPHA", "BETA"]
    assert outcome(result, BETA) == (Verdict.IMPORTED, 1, None)
    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 1, None)
    assert (desk.status(ALPHA), desk.status(BETA)) == (
        Reconciliation.RECONCILED,
        Reconciliation.RECONCILED,
    )


def test_a_buy_entered_by_hand_counts_towards_the_whole_holding(desk: Desk) -> None:
    desk.sync({ALPHA: "8"})
    trade(desk.session, desk.account, ALPHA[0], entry(BUY, date(2024, 3, 1), "10", "80"))

    result = desk.load(line(ALPHA, "SELL", "2.0", "260.0", "15-04-2026 10:40 AM", "1001"))

    assert outcome(result, ALPHA) == (Verdict.IMPORTED, 1, None)
    assert desk.status(ALPHA) is Reconciliation.RECONCILED


def test_a_trade_also_entered_by_hand_is_not_imported_twice(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})
    trade(desk.session, desk.account, ALPHA[0], entry(BUY, date(2026, 4, 6), "5", "100"))

    result = desk.load(line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"))

    assert outcome(result, ALPHA) == (
        Verdict.SKIPPED,
        0,
        "The trades on file and the 1 transaction entered by hand end at 10 but Groww holds 5, "
        "so a sell is missing: export up to today.",
    )
    assert [row.source for row in desk.transactions(ALPHA)] == [Source.MANUAL]


def test_an_isin_neither_stored_nor_listed_is_skipped_with_the_reason(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})

    result = desk.load(
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"),
        line(UNLISTED, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "9001"),
    )

    verdict, added, reason = outcome(result, UNLISTED)
    assert (verdict, added) == (Verdict.SKIPPED, 0)
    assert reason is not None
    assert reason.startswith(f"No instrument has the ISIN {UNLISTED[0]}")
    assert outcome(result, ALPHA)[0] is Verdict.IMPORTED


def test_a_gold_etf_imports_without_the_stt_flag(desk: Desk) -> None:
    instrument(desk.session, *GOLD, AssetClass.GOLD)
    desk.sync({GOLD: "12"})

    result = desk.load(line(GOLD, "BUY", "12.0", "780.0", "06-04-2026 10:15 AM", "5001"))

    assert outcome(result, GOLD) == (Verdict.IMPORTED, 1, None)
    (row,) = desk.transactions(GOLD)
    assert row.stt_paid is False


def test_each_imported_transaction_is_audited(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})

    result = desk.load(line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"))

    (row,) = desk.transactions(ALPHA)
    (log,) = desk.session.scalars(
        select(AuditLog).where(AuditLog.action == "transaction_import")
    ).all()
    assert (log.actor, log.entity_type, log.entity_id, log.before) == (
        "user",
        "transaction",
        str(row.id),
        None,
    )
    assert log.after is not None
    assert {key: log.after[key] for key in ("isin", "type", "quantity", "amount", "source")} == {
        "isin": ALPHA[0],
        "type": "buy",
        "quantity": "5",
        "amount": "500",
        "source": "groww",
    }
    assert (log.after["source_ref"], log.after["raw_artifact_id"]) == (
        "NSE:1001:2026-04-06",
        result.raw_artifact_id,
    )


def test_the_file_is_kept_as_a_private_raw_artifact(desk: Desk) -> None:
    desk.sync({ALPHA: "5"})
    rows = [line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001")]

    result = desk.load(*rows)

    artifact = desk.session.get_one(RawArtifact, result.raw_artifact_id)
    assert (artifact.source, artifact.name) == (Source.GROWW, ARTIFACT_NAME)
    path = desk.store.path(artifact.sha256)
    assert path.read_bytes() == workbook(rows)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    (row,) = desk.transactions(ALPHA)
    assert row.raw_artifact_id == artifact.id


def test_a_skipped_file_is_still_kept_for_a_later_import(desk: Desk) -> None:
    desk.sync({ALPHA: "50"})

    result = desk.load(line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001"))

    assert outcome(result, ALPHA)[0] is Verdict.SKIPPED
    assert result.raw_artifact_id is not None


def test_the_logs_carry_counts_and_symbols_and_nothing_else_from_the_file(
    desk: Desk, caplog: pytest.LogCaptureFixture
) -> None:
    desk.sync({ALPHA: "5", BETA: "70"})

    with caplog.at_level(logging.DEBUG):
        desk.load(
            line(ALPHA, "BUY", "5.0", "512.25", "06-04-2026 10:15 AM", "880011"),
            line(BETA, "BUY", "3.0", "341.75", "06-04-2026 10:15 AM", "880022"),
        )

    (record_,) = [r for r in caplog.records if r.name == "alphapulse.groww.trade_import"]
    assert (record_.imported, record_.skipped, record_.transactions_added) == (  # type: ignore[attr-defined]
        ["ALPHA"],
        ["BETA"],
        1,
    )
    logged = " ".join(f"{r.getMessage()} {vars(r)}" for r in caplog.records)
    for private in (HOLDER, CLIENT_CODE, "512.25", "341.75", "880011", "880022", ALPHA[0]):
        assert private not in logged


def test_no_holdings_sync_refuses_the_import_before_anything_is_kept(
    session: Session, tmp_path: Path
) -> None:
    store = RawStore(tmp_path / "raw")
    content = workbook([line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1001")])

    with pytest.raises(TradeImportRefusedError, match="Groww's holdings have not been read"):
        import_trades(session, store, content=content, now=NOW)

    assert session.scalar(select(func.count()).select_from(Account)) == 0
    assert not (tmp_path / "raw").exists()
