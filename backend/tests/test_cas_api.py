"""Uploading a CAS through the API: check, then import what was checked, behind the portfolio
lock, with the password never written anywhere. The child that reads the statement answers a
made-up statement, except where the real one reads a locked PDF.
"""

import hashlib
import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from cas_fixtures import (
    CasSchemeSpec,
    answering_child,
    buy,
    schemes,
    seen_by_child,
    stamp,
    statement_json,
)
from conftest import FakeClock, host_limit
from encrypted_pdf import encrypted_pdf
from fastapi.testclient import TestClient
from pdf_files import Page, lines, pdf
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.cas.statement import CHILD
from alphapulse.clock import IST
from alphapulse.models import AuditLog, CasImport, RawArtifact, Transaction
from alphapulse.settings import Settings

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=IST)
PASSWORD = "Tulip-Orbit-7319"
WRONG = "Tulip-Orbit-7318"
PLAIN = pdf([Page(lines("A statement stand-in."))])
CLI = str(Path(sys.executable).parent / "alphapulse")
ALPHA = ("Alpha Mutual Fund", "1234567/89")
SIPS = [buy("2026-01-05", "999.95", "10.000", "99.995"), stamp("2026-01-05", "0.05")]


@pytest.fixture
def app(clean_ops: Engine, tmp_path: Path) -> Any:
    with Session(clean_ops) as session, session.begin():
        schemes(session)
    app = create_app(
        Settings(raw_data_dir=tmp_path / "raw"), clock=FakeClock(NOW, step=timedelta(0))
    )
    app.state.cas_child = answering_child(
        tmp_path, statement_json({ALPHA: [CasSchemeSpec(rows=SIPS)]})
    )
    return app


@pytest.fixture
def client(app: Any) -> Iterator[TestClient]:
    with api_client(app) as client:
        yield client


def send(
    client: TestClient,
    *,
    check: bool = False,
    content: bytes = PLAIN,
    password: str | None = PASSWORD,
    digest: str | None = None,
) -> Any:
    data = {key: value for key, value in (("password", password), ("digest", digest)) if value}
    return client.post(
        "/api/cas/imports",
        params={"check": check},
        files={"file": ("statement.pdf", content, "application/pdf")},
        data=data,
    )


def count(engine: Engine, model: type) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


def test_a_check_writes_nothing_and_an_import_of_what_was_checked_writes_the_scheme(
    clean_ops: Engine, client: TestClient
) -> None:
    checked = send(client, check=True)

    assert checked.status_code == 200, checked.text
    body = checked.json()
    assert (body["checked_only"], body["imported"], body["transactions_added"]) == (True, 1, 1)
    assert body["schemes"][0]["verdict"] == "imported"
    assert [count(clean_ops, model) for model in (Transaction, CasImport)] == [0, 0]

    imported = send(client, digest=body["digest"])

    assert imported.status_code == 201, imported.text
    assert imported.json()["schemes"][0] | {"reasons": [], "notes": []} == {
        "amc": "Alpha Mutual Fund",
        "folio": "1234567/89",
        "name": "Alpha Nifty 50 Index Fund - Direct Plan - Growth",
        "isin": "INF000A01AA1",
        "amfi_code": 900001,
        "verdict": "imported",
        "rows": 1,
        "added": 1,
        "on_file": 0,
        "closing_units": "10",
        "held_units": "10",
        "reasons": [],
        "notes": [],
    }
    assert [count(clean_ops, model) for model in (Transaction, CasImport)] == [1, 1]
    listed = client.get("/api/cas/imports").json()
    assert [(row["schemes"], row["imported"], row["blocked"]) for row in listed] == [(1, 1, 0)]
    # Nothing of the upload is kept as a file.
    assert count(clean_ops, RawArtifact) == 0


def test_an_import_of_a_statement_that_reads_differently_from_the_check_is_refused(
    clean_ops: Engine, client: TestClient
) -> None:
    response = send(client, digest="0" * 64)

    assert response.status_code == 409
    assert count(clean_ops, Transaction) == 0


def test_an_import_refuses_when_the_book_changed_since_the_check(
    clean_ops: Engine, client: TestClient
) -> None:
    checked = send(client, check=True).json()
    assert send(client, digest=checked["digest"]).status_code == 201

    # The same check confirmed twice, as a second click would: the book now holds its rows.
    again = send(client, digest=checked["digest"])

    assert again.status_code == 409
    assert "Check it again" in again.json()["detail"]
    assert [count(clean_ops, model) for model in (Transaction, CasImport)] == [1, 1]


def test_a_statement_that_ends_before_it_starts_is_refused_by_the_check_and_the_import(
    clean_ops: Engine, app: Any, client: TestClient, tmp_path: Path
) -> None:
    app.state.cas_child = answering_child(
        tmp_path,
        statement_json({ALPHA: [CasSchemeSpec(rows=[])]}, start="2026-12-05", end="2026-12-04"),
    )

    checked = send(client, check=True)
    imported = send(client, digest="0" * 64)

    reason = (
        "The statement's period runs from 5 Dec 2026 to 4 Dec 2026, so it ends before it starts."
    )
    assert [(r.status_code, r.json()["detail"]) for r in (checked, imported)] == [
        (422, reason),
        (422, reason),
    ]
    assert [count(clean_ops, model) for model in (Transaction, CasImport)] == [0, 0]


def test_the_file_reaches_the_reader_byte_for_byte(client: TestClient, tmp_path: Path) -> None:
    content = PLAIN + b"\r\n--not-the-boundary\r\n\r\n\x00\xff\r"

    assert send(client, check=True, content=content).status_code == 200

    assert seen_by_child(tmp_path)["pdf_sha256"] == hashlib.sha256(content).hexdigest()


@pytest.mark.parametrize(
    ("password", "content", "status", "detail"),
    [
        (None, PLAIN, 422, "Give the password you chose when you requested the statement."),
        (PASSWORD, b"<html>", 422, "The file is not a PDF. It does not start with %PDF-."),
    ],
    ids=["no password", "not a pdf"],
)
def test_a_form_without_a_password_or_a_pdf_is_refused(
    client: TestClient, password: str | None, content: bytes, status: int, detail: str
) -> None:
    response = send(client, password=password, content=content)

    assert (response.status_code, response.json()) == (status, {"detail": detail})


def test_a_body_that_is_not_a_form_is_refused(client: TestClient) -> None:
    response = client.post(
        "/api/cas/imports", content=PLAIN, headers={"content-type": "application/pdf"}
    )

    assert response.status_code == 415


def test_a_wrong_password_is_refused_and_never_logged_or_echoed(
    clean_ops: Engine, app: Any, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    app.state.cas_child = CHILD
    caplog.set_level(logging.DEBUG)

    wrong = send(client, content=encrypted_pdf(PASSWORD), password=WRONG)
    right = send(client, content=encrypted_pdf(PASSWORD))

    assert (wrong.status_code, wrong.json()) == (
        422,
        {"detail": "The password does not open this PDF."},
    )
    assert right.status_code == 422
    assert "consolidated account statement" in right.json()["detail"]
    for text in (wrong.text, right.text, caplog.text):
        assert PASSWORD not in text
        assert WRONG not in text
    with Session(clean_ops) as session:
        audited = " ".join(str(row.after) for row in session.scalars(select(AuditLog)))
    assert PASSWORD not in audited


def test_the_import_is_hidden_behind_the_portfolio_lock(
    clean_ops: Engine, client: TestClient
) -> None:
    lock_portfolio(clean_ops)

    assert send(client, check=True).status_code == 423
    assert client.get("/api/cas/imports").status_code == 423


def test_the_command_reads_the_password_from_a_pipe_and_never_prints_it(tmp_path: Path) -> None:
    locked = tmp_path / "cas.pdf"
    locked.write_bytes(encrypted_pdf(PASSWORD))

    def run(*flags: str, password: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [CLI, "cas", "import", *flags, str(locked)],
            input=f"{password}\n",
            capture_output=True,
            text=True,
            timeout=host_limit(60),
            env={**os.environ, "RAW_DATA_DIR": str(tmp_path / "raw")},
        )

    wrong = run("--check", "--password-stdin", password=WRONG)
    unprompted = run("--check", password=PASSWORD)

    assert (wrong.returncode, wrong.stdout) == (1, "")
    assert wrong.stderr.endswith("cas.pdf: not read. The password does not open this PDF.\n")
    assert unprompted.returncode == 2
    assert "pipe the password with --password-stdin" in unprompted.stderr
    for result in (wrong, unprompted):
        assert PASSWORD not in result.stdout + result.stderr
        assert WRONG not in result.stdout + result.stderr
