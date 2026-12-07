"""Reading a CAS in a child process: the password goes only down a pipe, the answer is checked
before it is trusted, and nothing personal or secret comes back or reaches a log. Every
statement here is made up.
"""

import hashlib
import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from cas_fixtures import (
    CasSchemeSpec,
    answering_child,
    buy,
    seen_by_child,
    statement_json,
)
from encrypted_pdf import encrypted_pdf
from pdf_files import Page, lines, pdf

from alphapulse.cas.statement import (
    CasLimits,
    CasReadError,
    CasRefusal,
    read_cas,
)

PASSWORD = "Tulip-Orbit-7319"
PLAIN = pdf([Page(lines("A page that is not a statement."))])
ONE = statement_json(
    {("Alpha Mutual Fund", "1234567/89"): [CasSchemeSpec(rows=[buy("2026-01-05", "1", "1", "1")])]}
)


def refusal(read: Callable[[], object]) -> CasRefusal:
    with pytest.raises(CasReadError) as raised:
        read()
    return raised.value.reason


def test_the_child_gets_the_password_on_its_input_only_and_the_pdf_intact(tmp_path: Path) -> None:
    child = answering_child(tmp_path, ONE)
    # Bytes a careless parser would mangle: line ends, NULs and a fake boundary.
    content = PLAIN + b"\r\n--boundary\r\n\x00\r\r\n"

    found = read_cas(content, PASSWORD, child=child)

    seen = seen_by_child(tmp_path)
    assert seen["password"] == PASSWORD
    assert seen["pdf_sha256"] == hashlib.sha256(content).hexdigest()
    assert PASSWORD not in json.dumps(seen["argv"])
    assert seen["env"] in ({}, {"LC_CTYPE": "C.UTF-8"})
    assert [(f.number, f.amc, len(f.schemes)) for f in found.folios] == [
        ("1234567/89", "Alpha Mutual Fund", 1)
    ]
    assert found.digest == hashlib.sha256(json.dumps(ONE).encode()).hexdigest()


@pytest.mark.parametrize(
    ("content", "password", "reason"),
    [
        (b"<html>", PASSWORD, CasRefusal.NOT_PDF),
        (b"%PDF-" + b"0" * 2048, PASSWORD, CasRefusal.TOO_LARGE),
        (PLAIN, "", CasRefusal.NO_PASSWORD),
        (PLAIN, "x" * 129, CasRefusal.PASSWORD_TOO_LONG),
    ],
    ids=["not a pdf", "too large", "no password", "password too long"],
)
def test_a_file_or_password_refused_up_front_starts_no_child(
    tmp_path: Path, content: bytes, password: str, reason: CasRefusal
) -> None:
    child = answering_child(tmp_path, ONE)

    found = refusal(
        lambda: read_cas(content, password, limits=CasLimits(max_bytes=1024), child=child)
    )

    assert found is reason
    assert not (tmp_path / "seen.json").exists()


def test_the_real_reader_refuses_a_wrong_password_and_opens_with_the_right_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    locked = encrypted_pdf(PASSWORD)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(CasReadError) as wrong:
        read_cas(locked, "Tulip-Orbit-7318")
    with pytest.raises(CasReadError) as right:
        read_cas(locked, PASSWORD)

    assert (wrong.value.reason, right.value.reason) == (
        CasRefusal.WRONG_PASSWORD,
        CasRefusal.NOT_CAS,
    )
    for text in (str(wrong.value), str(right.value), caplog.text):
        assert PASSWORD not in text
        assert "Tulip-Orbit-7318" not in text


@pytest.mark.parametrize(
    ("answer", "limits"),
    [
        (b"{", CasLimits()),
        (b'{"refused": "busy"}', CasLimits()),
        (json.dumps({**ONE, "parser": "other/1; x"}).encode(), CasLimits()),
        (json.dumps({**ONE, "file_type": "NSDL"}).encode(), CasLimits()),
        (json.dumps(ONE).replace('"PURCHASE_SIP"', '"BONUS"').encode(), CasLimits()),
        (json.dumps(ONE).replace('"1"', "1", 1).encode(), CasLimits()),
        (json.dumps({**ONE, "warnings": ["casparser's own words"]}).encode(), CasLimits()),
        (
            json.dumps({**ONE, "warnings": [{"code": "unrecognised", "text": "x"}]}).encode(),
            CasLimits(),
        ),
        (json.dumps(ONE).replace('"event": null', '"event": "Kushagra"').encode(), CasLimits()),
        (json.dumps(ONE).encode(), CasLimits(max_output_bytes=64)),
    ],
    ids=[
        "not json",
        "a refusal the child may not make",
        "another policy",
        "a depository statement",
        "an unknown row kind",
        "a number that is not a decimal string",
        "a warning in words",
        "a warning code with words",
        "an unknown row event",
        "too much output",
    ],
)
def test_an_answer_outside_the_protocol_is_a_failure(
    tmp_path: Path, answer: bytes, limits: CasLimits
) -> None:
    child = answering_child(tmp_path, answer)

    assert refusal(lambda: read_cas(PLAIN, PASSWORD, limits=limits, child=child)) is (
        CasRefusal.PARSER_FAILED
    )


def test_a_reader_that_hangs_is_killed_at_the_limit(tmp_path: Path) -> None:
    sleeper = (sys.executable, "-c", "import sys, time; sys.stdin.buffer.read(); time.sleep(30)")

    found = refusal(lambda: read_cas(PLAIN, PASSWORD, limits=CasLimits(seconds=1), child=sleeper))

    assert found is CasRefusal.TIMED_OUT


def test_a_reader_that_crashes_is_a_failure() -> None:
    crash = (sys.executable, "-c", "import os; os.abort()")

    assert refusal(lambda: read_cas(PLAIN, PASSWORD, child=crash)) is CasRefusal.PARSER_FAILED


def test_a_protocol_failure_logs_nothing_the_child_wrote(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    answer = json.dumps(ONE).replace('"2026-01-05"', '"Kushagra Testname, 12 Example Road"')
    child = answering_child(tmp_path, answer.encode())
    caplog.set_level(logging.DEBUG)

    assert refusal(lambda: read_cas(PLAIN, PASSWORD, child=child)) is CasRefusal.PARSER_FAILED
    assert "Testname" not in caplog.text
    assert "Example Road" not in caplog.text
    assert "does not follow the protocol (ValueError)" in caplog.text
