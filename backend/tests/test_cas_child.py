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
from typing import Any

import pytest
from cas_model import (
    ADDRESS,
    EMAIL,
    GUESSED,
    INDEX,
    NAME,
    NOMINEE,
    PAN,
    PHONE,
    UNKNOWN_TO_CASPARSER,
)

from alphapulse.cas._casparser_child import PrintedIsins, event, normalise
from alphapulse.cas.statement import CasScheme, CasStatement, parse_statement

MODEL = Path(__file__).with_name("cas_model.py")
PARSER = "cas/2; casparser 1.4.1; pypdfium2 5.15.2"
# The ISIN each heading printed, as `PrintedIsins` notes it while casparser reads the file.
PRINTED = {
    (INDEX, "CAMS", "X1"): "INF000A01AA1",
    (GUESSED, "CAMS", "X2"): None,
    (UNKNOWN_TO_CASPARSER, "CAMS", "X2"): "INF000A01AE3",
}


@pytest.fixture(scope="module")
def answer() -> dict[str, Any]:
    built = subprocess.run(
        [sys.executable, "-I", str(MODEL)], capture_output=True, check=True, timeout=60
    )
    return normalise(json.loads(built.stdout), PARSER, PRINTED)


def read(answer: dict[str, Any]) -> tuple[CasStatement, dict[str, CasScheme]]:
    found = parse_statement(answer, "digest")
    (folio,) = found.folios
    return found, {scheme.name: scheme for scheme in folio.schemes}


def test_nothing_personal_survives_and_the_import_fields_do(answer: dict[str, Any]) -> None:
    text = json.dumps(answer, ensure_ascii=False)
    for personal in (
        PAN,
        NAME,
        "Testname",
        EMAIL,
        PHONE,
        ADDRESS,
        "Example Road",
        "560001",
        NOMINEE,
        "98765432",
    ):
        assert personal not in text
    found, schemes = read(answer)
    (folio,) = found.folios
    scheme = schemes[INDEX]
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


def test_a_row_casparser_took_for_a_purchase_or_sale_keeps_the_event_its_words_name(
    answer: dict[str, Any],
) -> None:
    _, schemes = read(answer)

    assert [
        (row.kind, row.units, row.reversal_words, row.event) for row in schemes[INDEX].rows
    ] == [
        ("PURCHASE_SIP", Decimal("10.000"), False, None),
        ("STAMP_DUTY_TAX", None, False, None),
        ("PURCHASE", Decimal("1.000"), True, None),
        ("GIFT_OUT", Decimal("-1.000"), False, "gift"),
        ("PURCHASE", Decimal("10.000"), False, "transmission"),
        ("REDEMPTION", Decimal("-10.000"), False, "transfer"),
        ("PURCHASE", Decimal("1.000"), False, "bonus"),
        ("PURCHASE", Decimal("1.000"), False, "merger"),
        ("REDEMPTION", Decimal("-2.000"), False, "segregation"),
        ("SWITCH_IN", Decimal("1.000"), False, None),
        ("SWITCH_OUT", Decimal("-1.000"), False, None),
    ]


@pytest.mark.parametrize(
    ("words", "code"),
    [
        ("Consolidation of Folio", "consolidation"),
        ("Dematerialisation of units", "demat"),
        ("Lien marked - pledge invocation", "pledge"),
        ("Unit split", "split"),
        ("Lateral Shift In", "transfer"),
        ("Systematic Transfer Plan Switch In", None),
        ("Switch-In - From Mirae Asset Emerging Bluechip Fund - Direct Plan", None),
        ("Switch Out - To Canara Robeco Emerging Equities", None),
        ("Units allotted on merger of schemes", "merger"),
        ("Switch In - Merged from Alpha Equity Fund", "merger"),
        ("SIP Purchase - Instalment 3/60", None),
    ],
)
def test_the_event_is_read_from_the_words_alone(words: str, code: str | None) -> None:
    assert event(words) == code


def test_casparser_s_warnings_leave_as_codes_with_numbers_and_never_their_words(
    answer: dict[str, Any],
) -> None:
    found, schemes = read(answer)

    assert schemes[INDEX].warnings == (
        "casparser found the rows stop adding up to the printed unit balance on 1 Feb 2026, 1 "
        "units apart, so a row may be missing or misread.",
        "casparser found the rows miss the printed closing balance by 0.5 units, so a row may "
        "be missing or misread.",
    )
    assert found.warnings == (
        "casparser could not read a scheme's heading on page 3, so that scheme and its rows "
        "are not in the statement it read.",
        "casparser found a scheme's heading with no opening balance before an AMC heading, so "
        "that scheme and its rows are not in the statement it read.",
        "casparser gave a warning the import does not recognise; its words are not kept.",
    )


def test_only_a_printed_isin_names_a_scheme(answer: dict[str, Any]) -> None:
    _, schemes = read(answer)

    # No ISIN was printed, so casparser's guess and its code go.
    assert (schemes[GUESSED].isin, schemes[GUESSED].amfi_code) == (None, None)
    # The printed ISIN stays; the code casparser found for another ISIN goes.
    assert (schemes[UNKNOWN_TO_CASPARSER].isin, schemes[UNKNOWN_TO_CASPARSER].amfi_code) == (
        "INF000A01AE3",
        None,
    )


def test_the_lookup_notes_the_printed_isin_and_nothing_when_two_headings_disagree() -> None:
    calls: list[tuple[str, str, str, str | None]] = []

    def search(name: str, rta: str, code: str, isin: str | None = None) -> tuple[Any, Any, Any]:
        calls.append((name, rta, code, isin))
        return ("INF000A01AA1", "900001", "EQUITY")

    lookup = PrintedIsins(search)

    assert lookup("Alpha", "CAMS", "X1", isin="INF000A01AA1") == (
        "INF000A01AA1",
        "900001",
        "EQUITY",
    )
    lookup("Beta", "CAMS", "Y1", isin="INF769K")
    lookup("Gamma", "CAMS", "Z1", isin="INF000A01AA1")
    lookup("Gamma", "CAMS", "Z1", isin="INF000B01BB2")

    assert lookup.printed == {
        ("Alpha", "CAMS", "X1"): "INF000A01AA1",
        # A truncated ISIN is no ISIN.
        ("Beta", "CAMS", "Y1"): None,
        ("Gamma", "CAMS", "Z1"): None,
    }
    assert calls[1] == ("Beta", "CAMS", "Y1", "INF769K")
