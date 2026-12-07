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
    LIQUID_IDCW_ISIN,
    LIQUID_ISIN,
    LIQUID_NAME,
    REGULAR_CODE,
    REGULAR_ISIN,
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
    CasPlanChangedError,
    Outcome,
    Verdict,
    import_statement,
)
from alphapulse.cas.statement import CasStatement
from alphapulse.cas.status import CasState, cas_book
from alphapulse.clock import IST
from alphapulse.ledger import accounts
from alphapulse.ledger import transactions as ledger
from alphapulse.ledger.transactions import Entry, SchemeRef
from alphapulse.models import Account, AuditLog, CasImport, Lot, Scheme, Transaction
from alphapulse.models.enums import AccountKind, SchemePlan, Source, TransactionType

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
    ) == (date(2026, 12, 4), 1, 0, 3, "cas/2; casparser 1.4.1; pypdfium2 5.15.2")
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
    # Nor does the record name the folio account the savepoint made and dropped.
    assert session.scalars(select(CasImport)).one().details["reconciled"] == []


def test_a_cash_idcw_is_noted_and_not_stored(session: Session, stored: dict[int, Scheme]) -> None:
    payout = [
        buy("2026-01-10", "10000.00", "10.000", "1000.00", "PURCHASE"),
        Row("2026-03-31", "DIVIDEND_PAYOUT", "120.00", None),
        Row("2026-03-31", "TDS_TAX", "12.00", None),
    ]
    idcw = CasSchemeSpec(
        name="Beta Liquid Fund - Direct Plan - IDCW",
        isin=LIQUID_IDCW_ISIN,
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
        # casparser calls a transmission with an amount a purchase, from its units alone.
        (
            Row("2026-03-01", "PURCHASE", "500.00", "5.000", "100", event="transmission"),
            "The row on 1 Mar 2026 is a transmission, whose units keep the earlier holder's cost "
            "and dates.",
        ),
        (
            Row("2026-03-01", "REDEMPTION", "-500.00", "-5.000", "100", event="transfer"),
            "The row on 1 Mar 2026 is a transfer of units, which is not a purchase or a sale.",
        ),
        (
            Row("2026-03-01", "PURCHASE", "-500.00", "5.000", "100"),
            "The purchase on 1 Mar 2026 has an amount whose sign disagrees with its units.",
        ),
        (
            Row("2026-03-01", "MISC", None, "5.000"),
            "The row on 1 Mar 2026 moves 5 units, and casparser could not classify it.",
        ),
        (
            Row("2026-12-05", "PURCHASE", "500.00", "5.000", "100"),
            "The row on 5 Dec 2026 falls outside the statement's period, from 1 Jan 2020 to 4 Dec "
            "2026.",
        ),
    ],
    ids=[
        "segregation",
        "gift",
        "merger",
        "transfer without cost",
        "unmatched reversal",
        "odd",
        "transmission",
        "transfer out",
        "amount sign",
        "misc with units",
        "after the period",
    ],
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
    # The folio is new, so no account is stored for the blocked scheme to name.
    assert blocked == [
        {
            "amc": "Alpha Mutual Fund",
            "name": one(result).name,
            "reasons": [reason],
            "account_ids": [],
            "amfi_code": INDEX_CODE,
        }
    ]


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
        warnings=[{"code": "balance_break", "on": "2026-02-05", "units": "-1.000"}],
    )

    result = load(session, statement({ALPHA: [misread]}))

    assert one(result).reasons == (
        "casparser found the rows stop adding up to the printed unit balance on 5 Feb 2026, 1 "
        "units apart, so a row may be missing or misread.",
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


@pytest.mark.parametrize("changed_first", [False, True], ids=["changed-second", "changed-first"])
def test_two_sections_of_one_holding_that_differ_block_it_whatever_their_order(
    session: Session, stored: dict[int, Scheme], changed_first: bool
) -> None:
    # One section prints the February stamp duty as 0.05 and the other as 0.07.
    sections = [
        CasSchemeSpec(rows=SIPS),
        CasSchemeSpec(rows=[*SIPS[:3], stamp("2026-02-05", "0.07")]),
    ]
    if changed_first:
        sections.reverse()

    result = load(session, statement({ALPHA: sections}))

    assert [(o.verdict, o.reasons) for o in result.outcomes] == [
        (
            Verdict.BLOCKED,
            (
                "The statement lists this scheme 2 times in folio 1234567/89, and the lists "
                "differ, so which one is right cannot be told. Nothing of it is written.",
            ),
        )
    ] * 2
    assert rows(session) == []
    assert lots(session) == []


@pytest.mark.parametrize("unnamed_first", [False, True], ids=["unnamed-second", "unnamed-first"])
def test_a_section_that_cannot_be_checked_blocks_its_siblings_of_one_holding(
    session: Session, stored: dict[int, Scheme], unnamed_first: bool
) -> None:
    # The second heading calls the direct plan regular and prints another February stamp duty,
    # with the same ISIN and AMFI code.
    sections = [
        CasSchemeSpec(rows=SIPS),
        CasSchemeSpec(
            name="Alpha Nifty 50 Index Fund - Regular Plan - Growth",
            rows=[*SIPS[:3], stamp("2026-02-05", "0.07")],
        ),
    ]
    if unnamed_first:
        sections.reverse()
    repeated = (
        "The statement lists this scheme 2 times in folio 1234567/89, and one of them cannot be "
        "checked, so which one is right cannot be told. Nothing of it is written."
    )

    result = load(session, statement({ALPHA: sections}))

    assert sorted(o.reasons for o in result.outcomes) == [
        (
            f"The statement calls it a regular plan but AMFI scheme {INDEX_CODE} is the direct "
            "plan.",
            repeated,
        ),
        (repeated,),
    ]
    assert {o.verdict for o in result.outcomes} == {Verdict.BLOCKED}
    assert rows(session) == []
    assert lots(session) == []


@pytest.mark.parametrize("unnamed_first", [False, True], ids=["unnamed-second", "unnamed-first"])
def test_a_section_with_no_isin_blocks_a_sibling_with_its_registrar_code(
    session: Session, stored: dict[int, Scheme], unnamed_first: bool
) -> None:
    # Both headings carry CAMS code X1. The second prints no ISIN, spells "direct" in lower
    # case and prints another February stamp duty.
    sections = [
        CasSchemeSpec(rows=SIPS, rta_code="X1"),
        CasSchemeSpec(
            name="Alpha Nifty 50 Index Fund - direct Plan - Growth",
            isin=None,
            amfi=None,
            rows=[*SIPS[:3], stamp("2026-02-05", "0.07")],
            rta_code="X1",
        ),
    ]
    if unnamed_first:
        sections.reverse()
    repeated = (
        "The statement lists this scheme 2 times in folio 1234567/89, and one of them cannot be "
        "checked, so which one is right cannot be told. Nothing of it is written."
    )

    result = load(session, statement({ALPHA: sections}))

    assert sorted(o.reasons for o in result.outcomes) == [
        (repeated,),
        (
            "The statement prints no ISIN for it, so which scheme it is cannot be told; "
            "casparser's guess from its name is not used.",
            repeated,
        ),
    ]
    assert {o.verdict for o in result.outcomes} == {Verdict.BLOCKED}
    assert rows(session) == []
    assert lots(session) == []


def test_plans_that_share_a_registrar_code_and_print_their_own_isins_both_import(
    session: Session, stored: dict[int, Scheme]
) -> None:
    # A registrar may give a scheme's options one code, as CAMS gives INFRA to ICICI Prudential
    # Infrastructure Fund's growth and IDCW reinvestment options.
    growth = CasSchemeSpec(
        name=LIQUID_NAME,
        isin=LIQUID_ISIN,
        amfi=str(LIQUID_CODE),
        rows=[buy("2026-01-10", "1000.00", "1.000", "1000.00", "PURCHASE")],
        rta_code="INFRA",
    )
    idcw = CasSchemeSpec(
        name="Beta Liquid Fund - Direct Plan - IDCW",
        isin=LIQUID_IDCW_ISIN,
        amfi=str(LIQUID_IDCW_CODE),
        rows=[buy("2026-01-10", "2000.00", "2.000", "1000.00", "PURCHASE")],
        rta_code="INFRA",
    )

    result = load(session, statement({BETA: [growth, idcw]}))

    assert {(o.verdict, o.held) for o in result.outcomes} == {
        (Verdict.IMPORTED, D("1.000")),
        (Verdict.IMPORTED, D("2.000")),
    }
    assert lots(session, LIQUID_CODE) == [(date(2026, 1, 10), D("1.000"), D(1000))]
    assert lots(session, LIQUID_IDCW_CODE) == [(date(2026, 1, 10), D("2.000"), D(1000))]


@pytest.mark.parametrize(
    ("amcs", "registrars"),
    [
        (("Alpha Mutual Fund", "Alpha MF"), ("CAMS", "CAMS")),
        (("Alpha Mutual Fund", "Alpha Mutual Fund"), ("KFINTECH", "KARVY")),
    ],
    ids=["amc-alias", "registrar-alias"],
)
def test_a_section_with_no_isin_blocks_a_sibling_under_another_name_for_its_amc_or_registrar(
    session: Session,
    stored: dict[int, Scheme],
    amcs: tuple[str, str],
    registrars: tuple[str, str],
) -> None:
    named = CasSchemeSpec(rows=SIPS, rta_code="X1", rta=registrars[0])
    unnamed = CasSchemeSpec(
        isin=None,
        amfi=None,
        rows=[*SIPS[:3], stamp("2026-02-05", "0.07")],
        rta_code="X1",
        rta=registrars[1],
    )
    if amcs[0] == amcs[1]:
        folios = {(amcs[0], ALPHA[1]): [named, unnamed]}
    else:
        folios = {(amcs[0], ALPHA[1]): [named], (amcs[1], ALPHA[1]): [unnamed]}

    result = load(session, statement(folios))

    assert [o.verdict for o in result.outcomes] == [Verdict.BLOCKED] * 2
    assert all(
        "The statement lists this scheme 2 times in folio 1234567/89, and one of them cannot be "
        "checked, so which one is right cannot be told. Nothing of it is written." in o.reasons
        for o in result.outcomes
    )
    assert rows(session) == []
    assert lots(session) == []


@pytest.mark.parametrize("third_first", [False, True], ids=["third-last", "third-first"])
def test_a_section_tied_through_a_third_is_blocked_with_the_rest_of_its_holding(
    session: Session, stored: dict[int, Scheme], third_first: bool
) -> None:
    # The first two carry code X1 and the second prints no ISIN and other stamp duty. The third
    # repeats the first exactly under code X2, so only its ISIN ties it to the other two.
    sections = [
        CasSchemeSpec(rows=SIPS, rta_code="X1"),
        CasSchemeSpec(
            isin=None, amfi=None, rows=[*SIPS[:3], stamp("2026-02-05", "0.07")], rta_code="X1"
        ),
        CasSchemeSpec(rows=SIPS, rta_code="X2"),
    ]
    if third_first:
        sections.reverse()

    result = load(session, statement({ALPHA: sections}))

    assert [o.verdict for o in result.outcomes] == [Verdict.BLOCKED] * 3
    assert all(
        "The statement lists this scheme 3 times in folio 1234567/89, and one of them cannot be "
        "checked, so which one is right cannot be told. Nothing of it is written." in o.reasons
        for o in result.outcomes
    )
    assert rows(session) == []
    assert lots(session) == []


def stored_scheme(
    session: Session,
    amfi_code: int,
    isin: str,
    name: str,
    amc: str,
    *,
    reinvestment: str | None = None,
    option: str = "Growth",
) -> Scheme:
    row = Scheme(
        amfi_code=amfi_code,
        isin_payout_or_growth=isin,
        isin_reinvestment=reinvestment,
        name=name,
        plan=SchemePlan.DIRECT,
        option=option,
        amc=amc,
        category="Debt Scheme - Credit Risk Fund",
    )
    session.add(row)
    session.flush()
    return row


@pytest.mark.parametrize("failed_first", [False, True], ids=["failed-second", "failed-first"])
def test_a_heading_that_fails_its_checks_still_ties_by_the_other_isin_of_its_siblings_scheme(
    session: Session, stored: dict[int, Scheme], failed_first: bool
) -> None:
    # One AMFI scheme lists a payout and a reinvestment ISIN, as AMFI 119086 does. casparser's
    # table knows only the payout ISIN, so the reinvestment heading carries no AMFI code, and
    # both carry CAMS code D751. The reinvestment heading calls the direct plan regular and
    # prints another February stamp duty.
    stored_scheme(
        session,
        900005,
        "INF000C01CA1",
        "Alpha Credit Risk Fund - Direct Plan - Weekly IDCW",
        "Alpha Mutual Fund",
        reinvestment="INF000C01CB9",
        option="IDCW",
    )
    sections = [
        CasSchemeSpec(
            name="Alpha Credit Risk Fund - Direct Plan - Weekly IDCW",
            isin="INF000C01CA1",
            amfi="900005",
            rows=SIPS,
            rta_code="D751",
        ),
        CasSchemeSpec(
            name="Alpha Credit Risk Fund - Regular Plan - Weekly IDCW Reinvestment",
            isin="INF000C01CB9",
            amfi=None,
            rows=[*SIPS[:3], stamp("2026-02-05", "0.07")],
            rta_code="D751",
        ),
    ]
    if failed_first:
        sections.reverse()
    repeated = (
        "The statement lists this scheme 2 times in folio 1234567/89, and one of them cannot be "
        "checked, so which one is right cannot be told. Nothing of it is written."
    )

    result = load(session, statement({ALPHA: sections}))

    assert sorted(o.reasons for o in result.outcomes) == [
        (
            "The statement calls it a regular plan but AMFI scheme 900005 is the direct plan.",
            repeated,
        ),
        (repeated,),
    ]
    assert {o.verdict for o in result.outcomes} == {Verdict.BLOCKED}
    assert rows(session, 900005) == []
    assert lots(session, 900005) == []


@pytest.mark.parametrize("failed_first", [False, True], ids=["failed-second", "failed-first"])
@pytest.mark.parametrize("printed", ["INF000C01CA1", "INF000C01CB9"], ids=["same", "other"])
def test_a_failed_heading_under_an_amc_that_may_be_the_same_ties_by_either_isin_of_the_scheme(
    session: Session, stored: dict[int, Scheme], failed_first: bool, printed: str
) -> None:
    # As above, but the failed heading sits under a name that may or may not be the stored
    # scheme's fund house, as "DSP Investment Managers" may be "DSP". It prints the valid
    # section's ISIN or the scheme's other ISIN, and no AMFI code.
    stored_scheme(
        session,
        900005,
        "INF000C01CA1",
        "Alpha Credit Risk Fund - Direct Plan - Weekly IDCW",
        "Alpha Mutual Fund",
        reinvestment="INF000C01CB9",
        option="IDCW",
    )
    folios = {
        ALPHA: [
            CasSchemeSpec(
                name="Alpha Credit Risk Fund - Direct Plan - Weekly IDCW",
                isin="INF000C01CA1",
                amfi="900005",
                rows=SIPS,
                rta_code="D751",
            )
        ],
        ("Alpha Investment", ALPHA[1]): [
            CasSchemeSpec(
                name="Alpha Credit Risk Fund - Regular Plan - Weekly IDCW Reinvestment",
                isin=printed,
                amfi=None,
                rows=[*SIPS[:3], stamp("2026-02-05", "0.07")],
                rta_code="D751",
            )
        ],
    }
    if failed_first:
        folios = dict(reversed(folios.items()))

    result = load(session, statement(folios))

    assert {o.verdict for o in result.outcomes} == {Verdict.BLOCKED}
    assert all(
        any("lists this scheme 2 times in folio 1234567/89" in r for r in o.reasons)
        for o in result.outcomes
    )
    assert rows(session, 900005) == []
    assert lots(session, 900005) == []


def test_an_amc_that_may_be_either_of_two_does_not_tie_their_folios(
    session: Session, stored: dict[int, Scheme]
) -> None:
    # Two fund houses' folios share a number and a registrar code. A third heading, under a name
    # that may be either fund house, prints no ISIN.
    stored_scheme(
        session, 900006, "INF000D01DA1", "Alpha Equity Fund - Direct Plan - Growth", "Alpha Equity"
    )
    stored_scheme(
        session,
        900007,
        "INF000E01EA1",
        "Alpha Savings Fund - Direct Plan - Growth",
        "Alpha Savings",
    )
    folios = {
        ("Alpha Equity Mutual Fund", ALPHA[1]): [
            CasSchemeSpec(
                name="Alpha Equity Fund - Direct Plan - Growth",
                isin="INF000D01DA1",
                amfi="900006",
                rows=SIPS,
                rta_code="X1",
            )
        ],
        ("Alpha Savings Mutual Fund", ALPHA[1]): [
            CasSchemeSpec(
                name="Alpha Savings Fund - Direct Plan - Growth",
                isin="INF000E01EA1",
                amfi="900007",
                rows=[buy("2026-01-10", "1000.00", "1.000", "1000.00", "PURCHASE")],
                rta_code="X1",
            )
        ],
        ("Alpha Mutual Fund", ALPHA[1]): [
            CasSchemeSpec(
                name="Alpha Fund - Direct Plan - Growth",
                isin=None,
                amfi=None,
                rows=SIPS,
                rta_code="X1",
            )
        ],
    }

    result = load(session, statement(folios))

    assert {o.name: (o.verdict, o.held, o.reasons) for o in result.outcomes} == {
        "Alpha Equity Fund - Direct Plan - Growth": (Verdict.IMPORTED, D("19.5"), ()),
        "Alpha Savings Fund - Direct Plan - Growth": (Verdict.IMPORTED, D("1.000"), ()),
        "Alpha Fund - Direct Plan - Growth": (
            Verdict.BLOCKED,
            None,
            (
                "The statement prints no ISIN for it, so which scheme it is cannot be told; "
                "casparser's guess from its name is not used.",
            ),
        ),
    }
    assert sum(row.quantity for row in rows(session, 900006)) == D("19.5")
    assert [row.quantity for row in rows(session, 900007)] == [D(1)]


@pytest.mark.parametrize(
    "ambiguous_first", [False, True], ids=["ambiguous-last", "ambiguous-first"]
)
@pytest.mark.parametrize("shared", ["payout", "reinvestment"])
def test_an_isin_two_fund_houses_list_does_not_tie_their_folios_through_an_unclear_amc(
    session: Session, stored: dict[int, Scheme], shared: str, ambiguous_first: bool
) -> None:
    # As above, but AMFI lists one ISIN under a scheme of each fund house, as it lists
    # INF204KB1XN0 under two codes, and the heading that may be either prints it.
    both = "INF000F01FA1"
    if shared == "payout":
        own = {900006: both, 900007: both}
        reinvestment = None
    else:
        own = {900006: "INF000D01DA1", 900007: "INF000E01EA1"}
        reinvestment = both
    stored_scheme(
        session,
        900006,
        own[900006],
        "Alpha Equity Fund - Direct Plan - Growth",
        "Alpha Equity",
        reinvestment=reinvestment,
    )
    stored_scheme(
        session,
        900007,
        own[900007],
        "Alpha Savings Fund - Direct Plan - Growth",
        "Alpha Savings",
        reinvestment=reinvestment,
    )
    folios = {
        ("Alpha Equity Mutual Fund", ALPHA[1]): [
            CasSchemeSpec(
                name="Alpha Equity Fund - Direct Plan - Growth",
                isin=own[900006],
                amfi="900006",
                rows=SIPS,
            )
        ],
        ("Alpha Savings Mutual Fund", ALPHA[1]): [
            CasSchemeSpec(
                name="Alpha Savings Fund - Direct Plan - Growth",
                isin=own[900007],
                amfi="900007",
                rows=[buy("2026-01-10", "1000.00", "1.000", "1000.00", "PURCHASE")],
            )
        ],
        ("Alpha Mutual Fund", ALPHA[1]): [
            CasSchemeSpec(name="Alpha Fund - Direct Plan - Growth", isin=both, amfi=None, rows=SIPS)
        ],
    }
    if ambiguous_first:
        folios = dict(reversed(folios.items()))

    result = load(session, statement(folios))

    assert {o.name: (o.verdict, o.held) for o in result.outcomes} == {
        "Alpha Equity Fund - Direct Plan - Growth": (Verdict.IMPORTED, D("19.5")),
        "Alpha Savings Fund - Direct Plan - Growth": (Verdict.IMPORTED, D("1.000")),
        "Alpha Fund - Direct Plan - Growth": (Verdict.BLOCKED, None),
    }
    assert sum(row.quantity for row in rows(session, 900006)) == D("19.5")
    assert [row.quantity for row in rows(session, 900007)] == [D(1)]


@pytest.mark.parametrize("failed_first", [False, True], ids=["failed-second", "failed-first"])
@pytest.mark.parametrize("amfi", [None, "900006"], ids=["no-code", "code"])
def test_a_fund_house_the_heading_rules_out_does_not_untie_an_isin(
    session: Session, stored: dict[int, Scheme], failed_first: bool, amfi: str | None
) -> None:
    # The scheme's reinvestment ISIN is also listed under Beta Savings, which "Alpha Mutual
    # Fund" cannot be, so the ISIN still ties the failed heading to its Alpha Equity sibling,
    # and the disputed February stamp duty blocks both.
    stored_scheme(
        session,
        900006,
        "INF000D01DA1",
        "Alpha Equity Fund - Direct Plan - Growth",
        "Alpha Equity",
        reinvestment="INF000F01FA1",
    )
    stored_scheme(
        session,
        900008,
        "INF000G01GA1",
        "Beta Savings Fund - Direct Plan - Growth",
        "Beta Savings",
        reinvestment="INF000F01FA1",
    )
    folios = {
        ("Alpha Equity Mutual Fund", ALPHA[1]): [
            CasSchemeSpec(
                name="Alpha Equity Fund - Direct Plan - Growth",
                isin="INF000D01DA1",
                amfi="900006",
                rows=SIPS,
                rta_code="D751",
            )
        ],
        ("Alpha Mutual Fund", ALPHA[1]): [
            CasSchemeSpec(
                name="Alpha Equity Fund - Regular Plan - IDCW Reinvestment",
                isin="INF000F01FA1",
                amfi=amfi,
                rows=[*SIPS[:3], stamp("2026-02-05", "0.07")],
                rta_code="D751",
            )
        ],
    }
    if failed_first:
        folios = dict(reversed(folios.items()))

    result = load(session, statement(folios))

    assert {o.verdict for o in result.outcomes} == {Verdict.BLOCKED}
    assert all(
        any("lists this scheme 2 times in folio 1234567/89" in r for r in o.reasons)
        for o in result.outcomes
    )
    assert rows(session, 900006) == []
    assert lots(session, 900006) == []


def test_sections_that_name_one_stored_scheme_are_one_holding_under_two_amc_headings(
    session: Session, stored: dict[int, Scheme]
) -> None:
    # Each heading may be the stored scheme's Alpha Mutual Fund, but the two are told apart, as
    # Mirae Asset Global and Mirae Asset Investment are. The second prints another February
    # stamp duty.
    folios = {
        ("Alpha Global", ALPHA[1]): [CasSchemeSpec(rows=SIPS)],
        ("Alpha Investment", ALPHA[1]): [
            CasSchemeSpec(rows=[*SIPS[:3], stamp("2026-02-05", "0.07")])
        ],
    }

    result = load(session, statement(folios))

    assert [o.verdict for o in result.outcomes] == [Verdict.BLOCKED] * 2
    assert all(
        o.reasons
        == (
            "The statement lists this scheme 2 times in folio 1234567/89, and the lists differ, "
            "so which one is right cannot be told. Nothing of it is written.",
        )
        for o in result.outcomes
    )
    assert rows(session) == []
    assert count(session, Account) == 0


def test_two_identical_sections_of_one_holding_import_it_once(
    session: Session, stored: dict[int, Scheme]
) -> None:
    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS), CasSchemeSpec(rows=SIPS)]}))

    assert sorted((o.verdict, o.added) for o in result.outcomes) == [
        (Verdict.ALREADY_IMPORTED, 0),
        (Verdict.IMPORTED, 2),
    ]
    assert len(rows(session)) == 2


def test_a_statement_with_no_readable_period_or_one_ending_after_today_writes_nothing(
    session: Session, stored: dict[int, Scheme]
) -> None:
    with pytest.raises(CasImportRefusedError, match="after today"):
        load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}, end="2026-12-08"))
    assert [count(session, model) for model in (Account, Transaction, CasImport)] == [0, 0, 0]


def test_a_reversal_that_matches_more_than_one_purchase_blocks_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    # Two purchases alike but for their dates: cancelling either would leave a lot dated wrong.
    alike = [
        buy("2026-03-05", "1000.00", "10.000", "100.00", "PURCHASE"),
        buy("2026-03-06", "1000.00", "10.000", "100.00", "PURCHASE"),
        Row("2026-03-09", "REVERSAL", "-1000.00", "-10.000", "100.00"),
    ]

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=alike)]}))

    assert one(result).reasons == (
        "The reversal on 9 Mar 2026 matches 2 earlier purchases of the same units and amount, "
        "so which one it cancels cannot be told.",
    )
    assert rows(session) == []


def test_a_statement_that_corrects_a_stored_round_trip_blocks_instead_of_adding_a_second(
    session: Session, stored: dict[int, Scheme]
) -> None:
    trip = [
        buy("2026-04-01", "200.00", "10.000", "20.00", "PURCHASE"),
        sell("2026-05-01", "240.00", "10.000", "24.00"),
    ]
    load(session, statement({ALPHA: [CasSchemeSpec(rows=trip)]}, end="2026-06-30"))
    # The same months again, with both amounts corrected: every key differs.
    corrected = [
        buy("2026-04-01", "210.00", "10.000", "21.00", "PURCHASE"),
        sell("2026-05-01", "245.00", "10.000", "24.50"),
    ]

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=corrected)]}))

    assert one(result).reasons == (
        "2 row(s) an earlier statement stored between 1 Jan 2020 and 4 Dec 2026 are not in this "
        "one, the first a buy on 1 Apr 2026. The statement corrects or reverses a stored row, "
        "which needs review: the import cannot change a stored row.",
    )
    assert [row.amount for row in rows(session)] == [D(200), D(240)]


def test_a_purchase_reversed_in_a_later_statement_blocks_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    bounced = buy("2026-12-03", "999.95", "9.000", "111.1056")
    load(session, statement({ALPHA: [CasSchemeSpec(rows=[*SIPS, bounced])]}, end="2026-12-03"))
    reversal = Row("2026-12-04", "REVERSAL", "-999.95", "-9.000", "111.1056")

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=[*SIPS, bounced, reversal])]}))

    assert one(result).verdict is Verdict.BLOCKED
    reason = one(result).reasons[0]
    assert reason.startswith(
        "1 row(s) an earlier statement stored between 1 Jan 2020 and 4 Dec 2026 are not in "
        "this one, the first a buy on 3 Dec 2026."
    )
    assert len(rows(session)) == 3


def test_a_reversal_never_cancels_a_switch_in(session: Session, stored: dict[int, Scheme]) -> None:
    april = buy("2026-04-06", "1000.00", "10.000", "100.00")
    load(session, statement({ALPHA: [CasSchemeSpec(rows=[april])]}, end="2026-04-30"))
    # May opens with April's 10 units, adds a real switch in alike to April's SIP, and
    # reverses April's SIP, which lies before the statement starts.
    may = [
        Row("2026-05-05", "SWITCH_IN", "1000.00", "10.000", "100.00"),
        Row("2026-05-08", "REVERSAL", "-1000.00", "-10.000", "100.00"),
    ]

    result = load(
        session,
        statement({ALPHA: [CasSchemeSpec(opening="10.000", rows=may)]}, start="2026-05-01"),
    )

    assert one(result).reasons == (
        "The reversal on 8 May 2026 matches no earlier purchase in this statement of the same "
        "units and amount.",
    )
    assert [row.type for row in rows(session)] == [TransactionType.BUY]


def test_a_reversal_that_may_cancel_a_purchase_stored_before_the_statement_blocks_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    april = buy("2026-04-06", "1000.00", "10.000", "100.00", "PURCHASE")
    load(session, statement({ALPHA: [CasSchemeSpec(rows=[april])]}, end="2026-04-30"))
    may = [
        buy("2026-05-05", "1000.00", "10.000", "100.00", "PURCHASE"),
        Row("2026-05-08", "REVERSAL", "-1000.00", "-10.000", "100.00"),
    ]

    result = load(
        session,
        statement({ALPHA: [CasSchemeSpec(opening="10.000", rows=may)]}, start="2026-05-01"),
    )

    assert one(result).reasons == (
        "The reversal on 8 May 2026 matches a purchase in this statement and one an earlier "
        "statement stored before 1 May 2026, so which one it cancels cannot be told.",
    )
    assert [row.trade_date for row in rows(session)] == [date(2026, 4, 6)]


REORDERED = (
    "The statement lists the units bought on 1 Apr 2026 in another order than the ledger would "
    "hold them, and they cost different amounts per unit, so a later sale would take other "
    "units. This needs review: the import cannot reorder stored rows."
)
CHEAP = buy("2026-04-01", "1000.00", "10.000", "100.00", "PURCHASE")
DEAR = buy("2026-04-01", "2000.00", "10.000", "200.00", "PURCHASE")


def test_a_statement_that_lists_one_days_purchases_in_another_order_blocks_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    redeemed = sell("2026-04-02", "1500.00", "10.000", "150.00")
    load(session, statement({ALPHA: [CasSchemeSpec(rows=[CHEAP, DEAR, redeemed])]}))
    lots_before = lots(session)

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=[DEAR, CHEAP, redeemed])]}))

    assert one(result).reasons == (REORDERED,)
    # The sale still takes the cheaper units the first statement listed first.
    assert lots(session) == lots_before
    assert lots_before == [(date(2026, 4, 1), D(0), D(100)), (date(2026, 4, 1), D(10), D(200))]


def test_a_new_purchase_listed_ahead_of_a_stored_one_on_its_day_blocks_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=[DEAR])]}, end="2026-04-01"))

    ahead = load(session, statement({ALPHA: [CasSchemeSpec(rows=[CHEAP, DEAR])]}))
    behind = load(session, statement({ALPHA: [CasSchemeSpec(rows=[DEAR, CHEAP])]}))

    assert one(ahead).reasons == (REORDERED,)
    assert (one(behind).verdict, one(behind).added) == (Verdict.IMPORTED, 1)


@pytest.mark.parametrize("check_only", [True, False], ids=["check", "import"])
def test_a_statement_that_ends_before_it_starts_writes_nothing(
    session: Session, stored: dict[int, Scheme], check_only: bool
) -> None:
    inverted = statement({ALPHA: [CasSchemeSpec(rows=[])]}, start="2026-12-05", end="2026-12-04")

    with pytest.raises(CasImportRefusedError) as refused:
        load(session, inverted, check_only=check_only)

    assert str(refused.value) == (
        "The statement's period runs from 5 Dec 2026 to 4 Dec 2026, so it ends before it starts."
    )
    assert [count(session, model) for model in (Account, Transaction, CasImport)] == [0, 0, 0]


def test_a_scheme_whose_heading_printed_no_isin_is_blocked(
    session: Session, stored: dict[int, Scheme]
) -> None:
    result = load(session, statement({ALPHA: [CasSchemeSpec(isin=None, rows=SIPS)]}))

    assert one(result).reasons == (
        "The statement prints no ISIN for it, so which scheme it is cannot be told; casparser's "
        "guess from its name is not used.",
    )


def test_a_folio_entered_by_hand_under_a_shorter_amc_name_is_the_same_folio(
    session: Session, stored: dict[int, Scheme]
) -> None:
    folio = accounts.create_account(session, AccountKind.FOLIO, "Alpha", "1234567 / 89", now=NOW)
    entry = Entry(TransactionType.BUY, date(2026, 1, 5), D(10), D("99.995"), D(0), False, None)
    ledger.add_transaction(session, folio.id, SchemeRef(REGULAR_CODE), entry, now=NOW)
    regular = CasSchemeSpec(
        name="Alpha Nifty 50 Index Fund - Regular Plan - Growth",
        isin=REGULAR_ISIN,
        amfi=str(REGULAR_CODE),
        rows=[buy("2026-01-05", "999.95", "10.000", "99.995", "PURCHASE")],
    )
    cas = statement({("Alpha Mutual Fund", "1234567/89"): [CasSchemeSpec(rows=SIPS), regular]})

    result = load(session, cas)

    # The direct plan joins the folio on file. The regular plan entered there by hand is never
    # merged with the statement's rows.
    assert one(result, "Direct").verdict is Verdict.IMPORTED
    reason = one(result, "Regular").reasons[0]
    assert reason.startswith("The folio holds 1 transaction(s) of this scheme entered by hand.")
    assert session.scalars(select(Account)).all() == [folio]
    assert {row.account_id for row in rows(session)} == {folio.id}


def test_a_folio_of_the_same_number_under_an_amc_that_may_be_another_blocks_the_scheme(
    session: Session, stored: dict[int, Scheme]
) -> None:
    accounts.create_account(session, AccountKind.FOLIO, "Alpha Capital", "1234567/89", now=NOW)

    result = load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))

    assert one(result).reasons == (
        "A folio numbered 1234567/89 is on file under Alpha Capital, which may or may not be "
        "Alpha Mutual Fund. Rename its AMC on Portfolio to the statement's, or to another fund "
        "house's, to import the statement.",
    )
    assert rows(session) == []


def test_a_renamed_amc_is_the_same_fund_house(session: Session, stored: dict[int, Scheme]) -> None:
    stored[INDEX_CODE].amc = "Bandhan Mutual Fund"
    session.flush()

    result = load(
        session, statement({("IDFC Mutual Fund", "1234567/89"): [CasSchemeSpec(rows=SIPS)]})
    )

    assert (one(result).verdict, one(result).added) == (Verdict.IMPORTED, 2)


def test_the_same_row_worded_differently_by_the_other_registrar_is_not_stored_twice(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))
    # KFintech calls the SIP instalments plain purchases.
    reworded = [
        Row(
            row.on,
            "PURCHASE" if row.kind == "PURCHASE_SIP" else row.kind,
            row.amount,
            row.units,
            row.nav,
        )
        for row in SIPS
    ]

    again = load(session, statement({ALPHA: [CasSchemeSpec(rows=reworded)]}))

    assert (one(again).verdict, one(again).added) == (Verdict.ALREADY_IMPORTED, 0)
    assert len(rows(session)) == 2


def test_tds_on_a_reinvested_idcw_is_noted_and_the_scheme_imports(
    session: Session, stored: dict[int, Scheme]
) -> None:
    reinvested = [
        buy("2026-01-10", "10000.00", "10.000", "1000.00", "PURCHASE"),
        Row("2026-03-31", "DIVIDEND_REINVEST", "108.00", "0.108", "1000.00"),
        Row("2026-03-31", "TDS_TAX", "12.00", None),
    ]
    idcw = CasSchemeSpec(
        name="Beta Liquid Fund - Direct Plan - IDCW",
        isin=LIQUID_IDCW_ISIN,
        amfi=str(LIQUID_IDCW_CODE),
        rows=reinvested,
    )

    result = load(session, statement({BETA: [idcw]}))

    outcome = one(result, "IDCW")
    assert (outcome.verdict, outcome.added, outcome.held) == (Verdict.IMPORTED, 2, D("10.108"))
    assert outcome.notes == (
        "TDS of ₹12 on the IDCW reinvested on 31 Mar 2026 is not recorded; the new units cost "
        "the amount reinvested.",
    )
    assert [row.amount for row in rows(session, LIQUID_IDCW_CODE)] == [D(10000), D(108)]


def test_an_import_held_to_a_check_writes_nothing_when_the_book_changed_since(
    session: Session, stored: dict[int, Scheme]
) -> None:
    cas = statement({ALPHA: [CasSchemeSpec(rows=SIPS)]})
    checked = load(session, cas, check_only=True)
    # The book changes between the check and the import: a folio of that number by hand.
    accounts.create_account(session, AccountKind.FOLIO, "Alpha Capital", "1234567/89", now=NOW)

    with pytest.raises(CasPlanChangedError, match="Check it again"):
        import_statement(session, cas, now=NOW, expected=checked.plan_digest)

    assert [count(session, model) for model in (Transaction, CasImport)] == [0, 0]
    unchanged = load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}), check_only=True)
    assert unchanged.plan_digest != checked.plan_digest


# What the fund advice reads


def test_each_import_records_the_holdings_it_reconciled_and_blocked_for_the_advice(
    session: Session, stored: dict[int, Scheme]
) -> None:
    liquid = CasSchemeSpec(name=LIQUID_NAME, isin=LIQUID_ISIN, amfi=str(LIQUID_CODE), rows=SIPS)
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)], BETA: [liquid]}, end="2026-02-28"))
    alpha, beta = (
        session.scalars(select(Account.id).where(Account.number == number)).one()
        for _, number in (ALPHA, BETA)
    )
    # A folio entered by hand that no statement names.
    by_hand = accounts.create_account(
        session, AccountKind.FOLIO, "Gamma Mutual Fund", "55", now=NOW
    )
    entry = Entry(TransactionType.BUY, date(2026, 1, 5), D(10), D("99.995"), D(0), False, None)
    ledger.add_transaction(session, by_hand.id, SchemeRef(INDEX_CODE), entry, now=NOW)
    index, liquid_id = stored[INDEX_CODE].id, stored[LIQUID_CODE].id
    held = [(alpha, index), (beta, liquid_id), (by_hand.id, index)]

    first = cas_book(session, held)

    assert first.statement_date == date(2026, 2, 28)
    assert first.check(alpha, index) == first.check(beta, liquid_id)
    assert first.check(alpha, index).state is CasState.RECONCILED  # type: ignore[union-attr]
    assert first.check(by_hand.id, index) is None

    # A newer statement reads the index fund's February stamp duty differently, and prints no
    # ISIN for the liquid fund, so neither is imported and the ledger keeps February's units.
    changed = [*SIPS[:3], stamp("2026-02-05", "0.07")]
    unnamed = CasSchemeSpec(name=LIQUID_NAME, isin=None, amfi=None, rows=SIPS)
    load(session, statement({ALPHA: [CasSchemeSpec(rows=changed)], BETA: [unnamed]}))
    details = session.scalars(select(CasImport).order_by(CasImport.id.desc())).first().details  # type: ignore[union-attr]
    assert [(b["account_ids"], b["amfi_code"]) for b in details["blocked"]] == [
        ([alpha], INDEX_CODE),
        ([beta], None),
    ]
    assert details["reconciled"] == []

    second = cas_book(session, held)

    assert second.statement_date == date(2026, 12, 4)
    blocked = second.check(alpha, index)
    assert blocked is not None and blocked.state is CasState.BLOCKED
    assert blocked.reasons == (
        "The purchase_sip on 5 Feb 2026 differs from the row an earlier statement stored.",
    )
    assert blocked.statement_date == date(2026, 12, 4)
    unread = second.check(beta, liquid_id)
    assert unread is not None and unread.state is CasState.UNNAMED
    assert unread.reasons[0].startswith("The statement prints no ISIN for it")
    assert second.check(by_hand.id, index) is None

    # A statement that leaves the liquid fund out entirely cannot confirm its units either.
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))

    third = cas_book(session, held)

    assert third.check(alpha, index).state is CasState.RECONCILED  # type: ignore[union-attr]
    assert third.check(beta, liquid_id).state is CasState.UNLISTED  # type: ignore[union-attr]
    assert third.check(by_hand.id, index) is None


def test_an_older_statement_imported_again_cannot_clear_a_newer_block(
    session: Session, stored: dict[int, Scheme]
) -> None:
    february = statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}, end="2026-02-28")
    load(session, february)
    load(
        session, statement({ALPHA: [CasSchemeSpec(rows=[*SIPS[:3], stamp("2026-02-05", "0.07")])]})
    )
    alpha = session.scalars(select(Account.id)).one()
    held = [(alpha, stored[INDEX_CODE].id)]

    again = load(session, february)

    assert one(again).verdict is Verdict.ALREADY_IMPORTED
    found = cas_book(session, held)
    assert found.statement_date == date(2026, 12, 4)
    assert found.check(*held[0]).state is CasState.BLOCKED  # type: ignore[union-attr]


def test_confirmed_units_changed_since_the_import_are_no_longer_confirmed(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))
    alpha = session.scalars(select(Account.id)).one()
    held = [(alpha, stored[INDEX_CODE].id)]
    assert cas_book(session, held).check(*held[0]).state is CasState.RECONCILED  # type: ignore[union-attr]

    # A redemption entered by hand before the statement's last day.
    entry = Entry(TransactionType.SELL, date(2026, 3, 2), D(1), D(110), D(0), False, None)
    ledger.add_transaction(session, alpha, SchemeRef(INDEX_CODE), entry, now=NOW)

    assert cas_book(session, held).check(*held[0]).state is CasState.CHANGED  # type: ignore[union-attr]


def test_a_fund_entered_by_hand_in_a_folio_the_statement_covers_but_does_not_list_is_unlisted(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))
    alpha = session.scalars(select(Account.id)).one()
    entry = Entry(TransactionType.BUY, date(2026, 3, 2), D(8), D(2500), D(0), False, None)
    ledger.add_transaction(session, alpha, SchemeRef(LIQUID_CODE), entry, now=NOW)

    found = cas_book(session, [(alpha, stored[LIQUID_CODE].id)])

    # A Detailed CAS lists every scheme with units in a folio it covers: the registrar has none.
    assert found.check(alpha, stored[LIQUID_CODE].id).state is CasState.UNLISTED  # type: ignore[union-attr]


def test_a_folio_listed_with_only_an_empty_scheme_is_still_covered(
    session: Session, stored: dict[int, Scheme]
) -> None:
    alpha = accounts.create_account(session, AccountKind.FOLIO, *ALPHA, now=NOW).id
    entry = Entry(TransactionType.BUY, date(2026, 3, 2), D(8), D(2500), D(0), False, None)
    ledger.add_transaction(session, alpha, SchemeRef(LIQUID_CODE), entry, now=NOW)

    # The statement lists the folio, but only a scheme that holds nothing and moved nothing.
    load(session, statement({ALPHA: [CasSchemeSpec(rows=[])]}))

    details = session.scalars(select(CasImport)).one().details
    assert (details["reconciled"], details["folios"]) == ([], [alpha])
    found = cas_book(session, [(alpha, stored[LIQUID_CODE].id)])
    assert found.check(alpha, stored[LIQUID_CODE].id).state is CasState.UNLISTED  # type: ignore[union-attr]


def test_a_covered_folio_whose_account_is_made_after_the_import_is_still_covered(
    session: Session, stored: dict[int, Scheme]
) -> None:
    # The statement lists the folio with only an empty scheme, and no account is on file yet.
    load(session, statement({ALPHA: [CasSchemeSpec(rows=[])]}))
    assert session.scalars(select(Account.id)).all() == []
    # He then makes the folio by hand, spaced and named another way, and enters a purchase from
    # before the statement's last day.
    alpha = accounts.create_account(session, AccountKind.FOLIO, "Alpha", "1234567 / 89", now=NOW).id
    entry = Entry(TransactionType.BUY, date(2026, 3, 2), D(100), D(25), D(0), False, None)
    ledger.add_transaction(session, alpha, SchemeRef(LIQUID_CODE), entry, now=NOW)

    found = cas_book(session, [(alpha, stored[LIQUID_CODE].id)])

    # The registrar showed no units of it in that folio on the statement's last day.
    assert found.check(alpha, stored[LIQUID_CODE].id).state is CasState.UNLISTED  # type: ignore[union-attr]


def test_a_fund_entered_by_hand_after_the_statements_last_day_is_not_withheld(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))
    alpha = session.scalars(select(Account.id)).one()
    # Bought in the same folio the day after the statement ends.
    entry = Entry(TransactionType.BUY, date(2026, 12, 5), D(8), D(2500), D(0), False, None)
    ledger.add_transaction(session, alpha, SchemeRef(LIQUID_CODE), entry, now=NOW)

    found = cas_book(session, [(alpha, stored[LIQUID_CODE].id)])

    assert found.check(alpha, stored[LIQUID_CODE].id) is None


def record(session: Session, details: dict[str, object]) -> None:
    session.add(
        CasImport(
            imported_at=NOW,
            file_type="CAMS",
            period_from=date(2020, 1, 1),
            period_to=date(2026, 12, 4),
            parser="cas/2; casparser 1.4.1; pypdfium2 5.15.2",
            digest="0" * 64,
            folios=1,
            schemes=1,
            imported=1,
            already_imported=0,
            blocked=0,
            transactions_added=0,
            transactions_on_file=0,
            details=details,
        )
    )
    session.flush()


def test_a_holding_both_confirmed_and_blocked_by_one_statement_is_blocked(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))
    alpha = session.scalars(select(Account.id)).one()
    blocked = {"amc": "Alpha", "name": "x", "reasons": ["Why."], "account_ids": [alpha]}
    record(
        session,
        {
            "blocked": [blocked | {"amfi_code": INDEX_CODE}],
            "reconciled": [{"account_id": alpha, "amfi_code": INDEX_CODE, "units": "19.5"}],
            "notes": [],
            "warnings": [],
        },
    )

    found = cas_book(session, [(alpha, stored[INDEX_CODE].id)])

    assert found.check(alpha, stored[INDEX_CODE].id).state is CasState.BLOCKED  # type: ignore[union-attr]


def test_an_import_recorded_before_it_named_what_it_confirmed_asks_for_the_statement_again(
    session: Session, stored: dict[int, Scheme]
) -> None:
    load(session, statement({ALPHA: [CasSchemeSpec(rows=SIPS)]}))
    alpha = session.scalars(select(Account.id)).one()
    by_hand = accounts.create_account(session, AccountKind.FOLIO, "Gamma", "55", now=NOW)
    entry = Entry(TransactionType.BUY, date(2026, 1, 5), D(10), D("99.995"), D(0), False, None)
    ledger.add_transaction(session, by_hand.id, SchemeRef(INDEX_CODE), entry, now=NOW)
    record(session, {"blocked": [], "notes": [], "warnings": []})
    index = stored[INDEX_CODE].id

    found = cas_book(session, [(alpha, index), (by_hand.id, index)])

    assert found.check(alpha, index).state is CasState.NOT_RECORDED  # type: ignore[union-attr]
    assert found.check(by_hand.id, index) is None
