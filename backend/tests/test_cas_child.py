"""What the casparser child keeps from casparser's own model: the folios, codes, balances and
unit rows, and nothing that names or reaches the holder. The model is built by hand in its own
process, as casparser would build it from a statement; no real statement is used.
"""

import json
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from cas_model import ADDRESS, EMAIL, NAME, NOMINEE, PAN, PHONE

from alphapulse.cas._casparser_child import normalise
from alphapulse.cas.statement import parse_statement

MODEL = Path(__file__).with_name("cas_model.py")


def test_nothing_personal_survives_and_the_import_fields_do() -> None:
    built = subprocess.run(
        [sys.executable, "-I", str(MODEL)], capture_output=True, check=True, timeout=60
    )
    raw = json.loads(built.stdout)

    answer = normalise(raw, "cas/1; casparser 1.4.1; pypdfium2 5.15.2")

    text = json.dumps(answer)
    for personal in (PAN, NAME, "Testname", EMAIL, PHONE, ADDRESS, "560001", NOMINEE, "98765432"):
        assert personal not in text
    found = parse_statement(answer, "digest")
    (folio,) = found.folios
    (scheme,) = folio.schemes
    assert (found.period_from, found.period_to, found.file_type) == (
        date(2000, 1, 1),
        date(2026, 12, 4),
        "CAMS",
    )
    assert (folio.number, folio.amc) == ("1234567/89", "Alpha Mutual Fund")
    assert (scheme.isin, scheme.amfi_code, scheme.advisor, scheme.closing) == (
        "INF000A01AA1",
        900001,
        "INA000012345",
        Decimal("10.000"),
    )
    assert [(row.kind, row.units, row.reversal_words) for row in scheme.rows] == [
        ("PURCHASE_SIP", Decimal("10.000"), False),
        ("STAMP_DUTY_TAX", None, False),
        ("PURCHASE", Decimal("1.000"), True),
        ("GIFT_OUT", Decimal("-1.000"), False),
    ]
    assert scheme.warnings == (
        "'Alpha Nifty 50 Index Fund - Direct Plan - Growth' [X1]: unit-balance discontinuity",
    )
    assert found.warnings == (
        "scheme header region discarded at AMC boundary: 'PAN: [REDACTED] [REDACTED] +[REDACTED]'",
    )
