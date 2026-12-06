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
    ]
    scheme = Scheme(
        scheme="Alpha Nifty 50 Index Fund - Direct Plan - Growth",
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
                schemes=[scheme],
            )
        ],
        investor_info=InvestorInfo(name=NAME, email=EMAIL, address=ADDRESS, mobile=PHONE),
        cas_type=CASFileType.DETAILED,
        file_type=FileType.CAMS,
        parse_warnings=[
            "'Alpha Nifty 50 Index Fund - Direct Plan - Growth' [X1]: unit-balance discontinuity",
            f"scheme header region discarded at AMC boundary: 'PAN: {PAN} {EMAIL} {PHONE}'",
        ],
    )


if __name__ == "__main__":
    sys.stdout.write(json.dumps(cas().model_dump(mode="json", by_alias=True)))
