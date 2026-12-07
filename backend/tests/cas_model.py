"""casparser's own model of a made-up statement, built by hand as casparser would build it
from a PDF. Run as a script, it prints the model as JSON. It runs in its own process, as the
casparser child does, because importing casparser loads pypdfium2, which the test process
itself must never import.
"""

import json
import sys
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from casparser.types import CASData


PAN = "ABCPK1234Q"
NAME = "Kushagra Testname"
EMAIL = "someone@example.com"
PHONE = "+919812345678"
ADDRESS = "12 Example Road, Testnagar 560001"
NOMINEE = "Nominee Testname"
INDEX = "Alpha Nifty 50 Index Fund - Direct Plan - Growth"
# A scheme whose heading printed no ISIN, so casparser guessed one from its name.
GUESSED = "Alpha Flexi Cap Fund - Direct Plan - Growth"
# A scheme whose printed ISIN casparser's table does not know, so it guessed another.
UNKNOWN_TO_CASPARSER = "Alpha Small Cap Fund - Direct Plan - Growth"


def cas() -> "CASData":
    # Imported here, so the test process can take the names above without loading casparser.
    from casparser.enums import CASFileType, FileType, TransactionType
    from casparser.types import (
        CASData,
        Folio,
        InvestorInfo,
        Scheme,
        SchemeValuation,
        StatementPeriod,
        TransactionData,
    )

    rows = [
        TransactionData(
            date=date(2026, 1, 5),
            description=f"SIP Purchase - Instalment 1/120 - via {NAME}",
            amount=Decimal("999.95"),
            units=Decimal("10.000"),
            nav=Decimal("99.995"),
            balance=Decimal("10.000"),
            type=TransactionType.PURCHASE_SIP,
        ),
        TransactionData(
            date=date(2026, 1, 5),
            description="*** Stamp Duty ***",
            amount=Decimal("0.05"),
            type=TransactionType.STAMP_DUTY_TAX,
        ),
        TransactionData(
            date=date(2026, 2, 1),
            description="Redemption Reversed - payment not received",
            amount=Decimal("100"),
            units=Decimal("1.000"),
            nav=Decimal("100"),
            balance=Decimal("11.000"),
            type=TransactionType.PURCHASE,
        ),
        TransactionData(
            date=date(2026, 3, 1),
            description=f"Gift to Folio No: 98765432 {NAME}",
            amount=Decimal("100"),
            units=Decimal("-1.000"),
            nav=Decimal("100"),
            balance=Decimal("10.000"),
            type=TransactionType.GIFT_OUT,
            gift_folio="98765432",
        ),
        # casparser has no kind for these, so it calls them purchases or redemptions.
        TransactionData(
            date=date(2026, 3, 2),
            description=f"Transmission In - from {NAME}",
            amount=Decimal("1000"),
            units=Decimal("10.000"),
            nav=Decimal("100"),
            balance=Decimal("20.000"),
            type=TransactionType.PURCHASE,
        ),
        TransactionData(
            date=date(2026, 3, 3),
            description="Transfer Out",
            amount=Decimal("-1000"),
            units=Decimal("-10.000"),
            nav=Decimal("100"),
            balance=Decimal("10.000"),
            type=TransactionType.REDEMPTION,
        ),
        TransactionData(
            date=date(2026, 3, 4),
            description="Bonus Units Allotted",
            units=Decimal("1.000"),
            balance=Decimal("11.000"),
            type=TransactionType.PURCHASE,
        ),
        TransactionData(
            date=date(2026, 3, 5),
            description="Units allotted on Merger",
            amount=Decimal("100"),
            units=Decimal("1.000"),
            nav=Decimal("100"),
            balance=Decimal("12.000"),
            type=TransactionType.PURCHASE,
        ),
        TransactionData(
            date=date(2026, 3, 6),
            description="Segregated Portfolio units extinguished",
            amount=Decimal("-100"),
            units=Decimal("-2.000"),
            nav=Decimal("50"),
            balance=Decimal("10.000"),
            type=TransactionType.REDEMPTION,
        ),
        # A systematic transfer is a switch, whichever way it is worded.
        TransactionData(
            date=date(2026, 3, 7),
            description="S T P In (from Alpha Liquid Fund)",
            amount=Decimal("100"),
            units=Decimal("1.000"),
            nav=Decimal("100"),
            balance=Decimal("11.000"),
            type=TransactionType.SWITCH_IN,
        ),
        TransactionData(
            date=date(2026, 3, 8),
            description="Systematic Transfer Plan Switch Out",
            amount=Decimal("-100"),
            units=Decimal("-1.000"),
            nav=Decimal("100"),
            balance=Decimal("10.000"),
            type=TransactionType.SWITCH_OUT,
        ),
    ]
    other = {
        "rta_code": "X2",
        "rta": "CAMS",
        "type": "EQUITY",
        "open": Decimal(0),
        "close": Decimal(0),
        "close_calculated": Decimal(0),
        "valuation": SchemeValuation(date=date(2026, 12, 4), nav=Decimal(0), value=Decimal(0)),
        "transactions": [],
    }
    guessed = Scheme(scheme=GUESSED, isin="INF000A01AC7", amfi="900005", **other)
    unknown = Scheme(scheme=UNKNOWN_TO_CASPARSER, isin="INF000A01AD5", amfi="900006", **other)
    scheme = Scheme(
        scheme=INDEX,
        advisor=f"INA000012345 {NAME}",
        rta_code="X1",
        rta="CAMS",
        type="EQUITY",
        isin="INF000A01AA1",
        amfi="900001",
        nominees=[NOMINEE],
        open=Decimal(0),
        close=Decimal("10.000"),
        close_calculated=Decimal("10.000"),
        valuation=SchemeValuation(
            date=date(2026, 12, 4), nav=Decimal("101"), value=Decimal("1010")
        ),
        transactions=rows,
    )
    return CASData(
        statement_period=StatementPeriod(from_="01-Jan-2000", to="04-Dec-2026"),
        folios=[
            Folio(
                folio="1234567 / 89",
                amc="Alpha   Mutual Fund",
                name=NAME,
                PAN=PAN,
                KYC="OK",
                PANKYC="OK",
                schemes=[scheme, guessed, unknown],
            )
        ],
        investor_info=InvestorInfo(name=NAME, email=EMAIL, address=ADDRESS, mobile=PHONE),
        cas_type=CASFileType.DETAILED,
        file_type=FileType.CAMS,
        # casparser 1.4.1's own wording, quoting the file as it does.
        parse_warnings=[
            f"'{INDEX}' [X1]: unit-balance discontinuity at 2026-02-01 (PURCHASE) \u2014 computed "
            "11.000 but statement printed 10.000 (\u0394=1.000); a transaction row may be "
            "missing or mis-parsed",
            f"'{INDEX}' [X1]: closing unit balance mismatch \u2014 computed 10.500 but statement "
            "printed 10.000 (\u0394=0.500); a transaction row may be missing or mis-parsed",
            "unparseable scheme header region before 'Opening Unit Balance' on page 3; the "
            f"scheme and its transactions were skipped: '{NAME} / {ADDRESS}'",
            "scheme header region discarded at AMC boundary without an 'Opening Unit Balance' "
            f"anchor; its scheme and transactions were skipped: 'PAN: {PAN} {EMAIL} {PHONE}'",
            f"Something new about {NAME} at {ADDRESS}",
        ],
    )


if __name__ == "__main__":
    sys.stdout.write(json.dumps(cas().model_dump(mode="json", by_alias=True)))
