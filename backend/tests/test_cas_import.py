"""Importing a CAMS and KFintech Detailed CAS into the ledger: a scheme goes in only when its rows
account for the whole holding the statement shows, and nothing is guessed. Every statement here
is made up.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest
from cas_fixtures import (
    INDEX_CODE,
    INDEX_ISIN,
    LIQUID_CODE,
    LIQUID_IDCW_CODE,
    LIQUID_ISIN,
    LIQUID_NAME,
    REGULAR_CODE,
    CasSchemeSpec,
    Row,
    buy,
    schemes,
    sell,
    stamp,
    statement,
    stt,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.cas.importer import (
    CasImportRefusedError,
    CasImportResult,
    Outcome,
    Verdict,
    import_statement,
)
from alphapulse.cas.statement import CasStatement
from alphapulse.clock import IST
from alphapulse.ledger import accounts
from alphapulse.ledger import transactions as ledger
from alphapulse.ledger.transactions import Entry, SchemeRef
from alphapulse.models import Account, AuditLog, CasImport, Lot, Scheme, Transaction
from alphapulse.models.enums import AccountKind, Source, TransactionType

D = Decimal
NOW = datetime(2026, 12, 7, 10, 0, tzinfo=IST)
ALPHA = ("Alpha Mutual Fund", "1234567/89")
BETA = ("Beta Mutual Fund", "7654321")
SIPS = [
    buy("2026-01-05", "999.95", "10.000", "99.995"),
    stamp("2026-01-05", "0.05"),
    buy("2026-02-05", "999.95", "9.500", "105.2579"),
    stamp("2026-02-05", "0.05"),
]


@pytest.fixture
def stored(session: Session) -> dict[int, Scheme]:
    return schemes(session)


def load(session: Session, cas: CasStatement, *, check_only: bool = False) -> CasImportResult:
    return import_statement(session, cas, now=NOW, check_only=check_only)


def one(result: CasImportResult, name_part: str = "Nifty") -> Outcome:
    found = [o for o in result.outcomes if name_part in o.name]
    assert len(found) == 1
    return found[0]


def rows(session: Session, amfi_code: int = INDEX_CODE) -> list[Transaction]:
    return list(
        session.scalars(
            select(Transaction)
            .join(Scheme, Scheme.id == Transaction.scheme_id)
            .where(Scheme.amfi_code == amfi_code)
            .order_by(Transaction.trade_date, Transaction.id)
        )
    )


def lots(session: Session, amfi_code: int = INDEX_CODE) -> list[tuple[date, Decimal, Decimal]]:
    return [
        (lot.acquired_on, lot.remaining_quantity, lot.unit_cost)
        for lot in session.scalars(
            select(Lot)
            .join(Scheme, Scheme.id == Lot.scheme_id)
            .where(Scheme.amfi_code == amfi_code)
            .order_by(Lot.acquired_on, Lot.id)
        )
    ]


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


# Importing


def test_a_whole_scheme_lands_in_its_folio_as_cas_transactions_with_fifo_lots(
    session: Session, stored: dict[int, Scheme]
) -> None:
    cas = statement(
        {
            ALPHA: [
                CasSchemeSpec(
                    rows=[
                        *SIPS,
                        sell("2026-06-10", "1100.00", "10.000", "110.00"),
                        stt("2026-06-10", "0.01"),
                    ]
                )
            ]
        }
    )

    result = load(session, cas)

    outcome = one(result)
    assert (outcome.verdict, outcome.added, outcome.held, outcome.reasons) == (
        Verdict.IMPORTED,
        3,
        D("9.5"),
        (),
    )
    account = session.scalars(select(Account)).one()
    assert (account.kind, account.institution, account.number) == (
        AccountKind.FOLIO,
        "Alpha Mutual Fund",
        "1234567/89",
    )
    assert [
        (row.type, row.trade_date, row.quantity, row.amount, row.fees, row.stt_paid, row.source)
        for row in rows(session)
    ] == [
        (TransactionType.BUY, date(2026, 1, 5), D(10), D("999.95"), D("0.05"), False, Source.CAS),
        (
            TransactionType.BUY,
            date(2026, 2, 5),
            D("9.5"),
            D("999.95"),
            D("0.05"),
            False,
            Source.CAS,
        ),
        (TransactionType.SELL, date(2026, 6, 10), D(10), D("1100"), D(0), True, Source.CAS),
    ]
    # The sell took the January lot whole, oldest first.
    assert lots(session) == [
        (date(2026, 1, 5), D(0), D("99.995")),
        (date(2026, 2, 5), D("9.5"), D("105.25789474")),
    ]
    stored_import = session.scalars(select(CasImport)).one()
    assert (
        stored_import.period_to,
        stored_import.imported,
        stored_import.blocked,
        stored_import.transactions_added,
        stored_import.parser,
    ) == (date(2026, 12, 4), 1, 0, 3, "cas/1; casparser 1.4.1; pypdfium2 5.15.2")
    imported = session.scalars(
        select(AuditLog).where(AuditLog.action == "transaction_import")
    ).all()
    assert len(imported) == 3
    assert all(entry.after and entry.after["source"] == "cas" for entry in imported)


def test_a_check_writes_nothing_and_says_what_an_import_would_do(
    session: Session, stored: dict[int, Scheme]
) -> None:
    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}), check_only=True)

    assert (result.checked_only, result.import_id, one(result).added) == (True, None, 2)
    assert [count(session, model) for model in (Account, Transaction, Lot, CasImport)] == [
        0,
        0,
        0,
        0,
    ]


def test_the_same_statement_again_adds_nothing(session: Session, stored: dict[int, Scheme]) -> None:
    cas = statement({ALPHA: [CasSchemeSpec(rows=SIPS)]})
    load(session, cas)

    again = load(session, cas)

    assert (one(again).verdict, one(again).added, one(again).on_file) == (
        Verdict.ALREADY_IMPORTED,
        0,
        2,
    )
    assert len(rows(session)) == 2
    assert count(session, CasImport) == 2


def test_an_overlapping_later_statement_adds_only_its_new_rows(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}, end="2026-02-28"))
    march = [buy("2026-03-05", "999.95", "9.000", "111.1056"), stamp("2026-03-05", "0.05")]
    # From 1 Feb, so it opens with January's 10 units and repeats February.
    later = statement(
        {ALPHA: [CasSchemeSpec(opening="10.000", rows=[*SIPS[2:], *march])]},
        start="2026-02-01",
        end="2026-03-31",
    )

    result = load(session, later)

    assert (one(result).verdict, one(result).added, one(result).on_file, one(result).held) == (
        Verdict.IMPORTED,
        1,
        1,
        D("28.5"),
    )
    assert [row.trade_date for row in rows(session)] == [
        date(2026, 1, 5),
        date(2026, 2, 5),
        date(2026, 3, 5),
    ]


def test_two_identical_purchases_on_one_day_both_count_and_are_not_doubled_again(
    session: Session, stored: dict[int, Scheme]
) -> None:
    twice = [
        buy("2026-04-01", "500.00", "5.000", "100.00", "PURCHASE"),
        buy("2026-04-01", "500.00", "5.000", "100.00", "PURCHASE"),
    ]
    cas = statement({ALPHA: [CasSchemeSpec(rows=twice)]})

    first = load(session, cas)
    second = load(session, cas)

    assert (one(first).added, one(first).held) == (2, D(10))
    assert (one(second).verdict, one(second).added) == (Verdict.ALREADY_IMPORTED, 0)
    assert len(rows(session)) == 2
    assert len({row.source_ref for row in rows(session)}) == 2


def test_a_scheme_is_named_by_its_amfi_code_when_no_stored_scheme_has_its_isin(
    session: Session, stored: dict[int, Scheme]
) -> None:
    stored[LIQUID_CODE].isin_payout_or_growth = None
    session.flush()
    liquid = CasSchemeSpec(
        name=LIQUID_NAME,
        isin=LIQUID_ISIN,
        amfi=str(LIQUID_CODE),
        rows=[buy("2026-05-02", "20000.00", "8.000", "2500.00", "PURCHASE")],
    )

    result = load(session, statement({BETA: [liquid]}))

    assert (one(result, "Liquid").verdict, one(result, "Liquid").amfi_code) == (
        Verdict.IMPORTED,
        LIQUID_CODE,
    )


def test_a_matched_reversal_cancels_its_purchase(
    session: Session, stored: dict[int, Scheme]
) -> None:
    bounced = [
        buy("2026-03-05", "999.95", "9.000", "111.1056"),
        Row("2026-03-09", "REVERSAL", "-999.95", "-9.000", "111.1056"),
    ]

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=[*SIPS, *bounced])]}))

    assert (one(result).verdict, one(result).added, one(result).held) == (
        Verdict.IMPORTED,
        2,
        D("19.5"),
    )


def test_a_reversed_purchase_takes_its_stamp_duty_with_it(
    session: Session, stored: dict[int, Scheme]
) -> None:
    bounced = [
        buy("2026-03-05", "999.95", "9.000", "111.1056"),
        stamp("2026-03-05", "0.05"),
        Row("2026-03-09", "REVERSAL", "-999.95", "-9.000", "111.1056"),
        stamp("2026-03-09", "-0.05"),
    ]

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=[*SIPS, *bounced])]}))

    assert (one(result).verdict, one(result).added) == (Verdict.IMPORTED, 2)
    assert [row.fees for row in rows(session)] == [D("0.05"), D("0.05")]


def test_a_refunded_stamp_duty_with_no_reversal_blocks_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    result = load(
        session, statement({ALPHA: [CasSchemeSpec(rows=[*SIPS, stamp("2026-03-09", "-0.05")])]})
    )

    assert one(result).verdict is Verdict.BLOCKED
    assert one(result).reasons == (
        "The stamp duty on 9 Mar 2026 is a refund of ₹0.05 with no reversal on that day.",
    )
    assert count(session, Account) == 0


def test_a_scheme_with_no_rows_and_no_units_writes_nothing(
    session: Session, stored: dict[int, Scheme]
) -> None:
    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=[])]}))

    assert (one(result).verdict, one(result).added) == (Verdict.ALREADY_IMPORTED, 0)
    assert count(session, Account) == 0


def test_a_cash_idcw_is_noted_and_not_stored(session: Session, stored: dict[int, Scheme]) -> None:
    payout = [
        buy("2026-01-10", "10000.00", "10.000", "1000.00", "PURCHASE"),
        Row("2026-03-31", "DIVIDEND_PAYOUT", "120.00", None),
        Row("2026-03-31", "TDS_TAX", "12.00", None),
    ]
    idcw = CasSchemeSpec(
        name="Beta Liquid Fund - Direct Plan - IDCW",
        isin=None,
        amfi=str(LIQUID_IDCW_CODE),
        rows=payout,
    )

    result = load(session, statement({BETA: [idcw]}))

    outcome = one(result, "IDCW")
    assert (outcome.verdict, outcome.added) == (Verdict.IMPORTED, 1)
    assert outcome.notes == (
        "A cash IDCW of ₹120 on 31 Mar 2026 is not recorded; units are unaffected.",
    )


# Blocking


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (
            Row("2026-03-01", "SEGREGATION", None, "5.000"),
            "The row on 1 Mar 2026 is a segregated portfolio, whose units and cost the ledger "
            "cannot split.",
        ),
        (
            Row("2026-03-01", "GIFT_IN", "500.00", "5.000"),
            "The row on 1 Mar 2026 is units gifted in, which arrive with no cost of their own.",
        ),
        (
            Row("2026-03-01", "SWITCH_IN_MERGER", "500.00", "5.000"),
            "The row on 1 Mar 2026 is units from a scheme merger, which keep the old units' cost "
            "and dates.",
        ),
        (
            Row("2026-03-01", "PURCHASE", None, "5.000"),
            "The 5 units on 1 Mar 2026 carry no amount, as a transfer or transmission does, so "
            "their cost is unknown.",
        ),
        (
            Row("2026-03-01", "REVERSAL", "-500.00", "-5.000"),
            "The reversal on 1 Mar 2026 matches no earlier purchase in this statement of the same "
            "units and amount.",
        ),
        (
            Row("2026-03-01", "PURCHASE", "500.00", "5.000", "100", reversal_words=True),
            "The row on 1 Mar 2026 reads as a reversal or rejection but adds or removes units as "
            "a purchase, so it cannot be told apart from a real one.",
        ),
    ],
    ids=["segregation", "gift", "merger", "transfer without cost", "unmatched reversal", "odd"],
)
def test_a_row_the_ledger_cannot_treat_safely_blocks_only_its_scheme(
    session: Session, stored: dict[int, Scheme], row: Row, reason: str
) -> None:
    liquid = CasSchemeSpec(
        name=LIQUID_NAME,
        isin=LIQUID_ISIN,
        amfi=str(LIQUID_CODE),
        rows=[buy("2026-05-02", "20000.00", "8.000", "2500.00", "PURCHASE")],
    )
    cas = statement({ALPHA: [CasSchemeSpec(rows=[*SIPS, row])], BETA: [liquid]})

    result = load(session, cas)

    assert (one(result).verdict, one(result).reasons, one(result).held) == (
        Verdict.BLOCKED,
        (reason,),
        None,
    )
    assert rows(session) == []
    assert one(result, "Liquid").verdict is Verdict.IMPORTED
    assert len(rows(session, LIQUID_CODE)) == 1
    blocked = session.scalars(select(CasImport)).one().details["blocked"]
    assert blocked == [{"amc": "Alpha Mutual Fund", "name": one(result).name, "reasons": [reason]}]


def test_units_that_do_not_reach_the_statements_closing_balance_block_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    short = CasSchemeSpec(rows=SIPS, closing="20.500", closing_calculated="20.500")

    result = load(session, statement({ALPHA: [short]}))

    assert (one(result).verdict, one(result).reasons) == (
        Verdict.BLOCKED,
        ("Its lots hold 19.5 units on 4 Dec 2026 but the statement closes at 20.5.",),
    )
    assert [count(session, model) for model in (Transaction, Lot)] == [0, 0]


def test_rows_that_casparser_could_not_add_up_block_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    misread = CasSchemeSpec(
        rows=SIPS,
        closing="20.500",
        closing_calculated="19.500",
        warnings=["'Alpha' [X1]: unit-balance discontinuity at 2026-02-05"],
    )

    result = load(session, statement({ALPHA: [misread]}))

    assert one(result).reasons == (
        "casparser: 'Alpha' [X1]: unit-balance discontinuity at 2026-02-05",
        "Its rows add up to 19.5 units but the statement closes at 20.5, so a row is missing or "
        "misread.",
    )
    assert rows(session) == []


def test_a_statement_that_opens_with_units_and_no_history_blocks_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    late = CasSchemeSpec(opening="10.000", rows=SIPS[2:])

    result = load(session, statement({ALPHA: [late]}, start="2026-02-01"))

    assert one(result).reasons == (
        "It opens with 10 units on 1 Feb 2026, and the ledger holds 0 before then, so earlier "
        "rows are missing: request the statement since inception.",
    )


@pytest.mark.parametrize(
    ("spec", "reason"),
    [
        (
            CasSchemeSpec(isin="INF999Z01ZZ9", amfi="999999"),
            "No stored AMFI scheme has its ISIN INF999Z01ZZ9, AMFI code 999999. The daily AMFI "
            "NAV job stores every open scheme; a closed or merged one is not in AMFI's file.",
        ),
        (
            CasSchemeSpec(amfi=str(REGULAR_CODE)),
            f"Its ISIN {INDEX_ISIN} is AMFI scheme {INDEX_CODE} but its AMFI code is "
            f"{REGULAR_CODE}, so which scheme it is cannot be told.",
        ),
        (
            CasSchemeSpec(name="Alpha Nifty 50 Index Fund - Regular Plan - Growth"),
            f"The statement calls it a regular plan but AMFI scheme {INDEX_CODE} is the direct "
            "plan.",
        ),
        (
            CasSchemeSpec(name="Alpha Nifty 50 Index Fund - Direct Plan - IDCW"),
            f"The statement calls it a idcw option but AMFI scheme {INDEX_CODE} is the growth "
            "option.",
        ),
    ],
    ids=["unknown", "isin and code disagree", "plan differs", "option differs"],
)
def test_a_scheme_that_cannot_be_named_safely_is_blocked(
    session: Session, stored: dict[int, Scheme], spec: CasSchemeSpec, reason: str
) -> None:
    spec.rows = SIPS

    result = load(session, statement({ALPHA: [spec]}))

    assert (one(result).verdict, one(result).reasons) == (Verdict.BLOCKED, (reason,))
    assert count(session, Account) == 0


def test_a_scheme_from_another_amc_is_blocked(session: Session, stored: dict[int, Scheme]) -> None:
    result = load(session, statement({BETA: [CasSchemeSpec(rows=SIPS)]}))

    assert one(result).reasons == (
        f"The statement's AMC is Beta Mutual Fund but AMFI scheme {INDEX_CODE} is Alpha Mutual "
        "Fund's.",
    )


def test_a_holding_entered_by_hand_is_never_merged(
    session: Session, stored: dict[int, Scheme]
) -> None:
    folio = accounts.create_account(session, AccountKind.FOLIO, *ALPHA, now=NOW)
    entry = Entry(TransactionType.BUY, date(2026, 1, 5), D(10), D("99.995"), D(0), False, None)
    ledger.add_transaction(session, folio.id, SchemeRef(INDEX_CODE), entry, now=NOW)

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))

    assert one(result).verdict is Verdict.BLOCKED
    assert (
        one(result)
        .reasons[0]
        .startswith("The folio holds 1 transaction(s) of this scheme entered by hand.")
    )
    assert [row.source for row in rows(session)] == [Source.MANUAL]


def test_a_blocked_scheme_leaves_what_an_earlier_statement_imported_untouched(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}, end="2026-02-28"))
    before = [(row.id, row.quantity, row.fees) for row in rows(session)]
    lots_before = lots(session)
    # The same February purchase now with other stamp duty: it reads differently.
    changed = [*SIPS[:3], stamp("2026-02-05", "0.07")]

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=changed)]}))

    assert one(result).reasons == (
        "The purchase_sip on 5 Feb 2026 differs from the row an earlier statement stored.",
    )
    assert [(row.id, row.quantity, row.fees) for row in rows(session)] == before
    assert lots(session) == lots_before


def test_a_statement_with_no_readable_period_or_one_ending_after_today_writes_nothing(
    session: Session, stored: dict[int, Scheme]
) -> None:
    with pytest.raises(CasImportRefusedError, match="after today"):
        load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}, end="2026-12-08"))
    assert [count(session, model) for model in (Account, Transaction, CasImport)] == [0, 0, 0]
