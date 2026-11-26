"""The Sources library over HTTP: uploads, repeats, page text, corrections, the stored file,
quote checks and what is refused.
"""

import contextlib
import hashlib
import json
import logging
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock, host_limit
from fastapi.testclient import TestClient
from pdf_files import Page, dense_page, lines, pdf
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.documents import library, quote_check
from alphapulse.documents.pdf_text import MIB, PdfReadError, PdfText, read_pdf
from alphapulse.documents_api import MAX_FILE_BYTES
from alphapulse.models import AuditLog, DocumentPage, RawArtifact, SourceDocument
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

NOW = datetime(2026, 11, 18, 4, 30, tzinfo=UTC)
PDF = {"content-type": "application/pdf"}
IMF = {"publisher": "International Monetary Fund", "title": "World Economic Outlook"}
REPORT = pdf(
    [
        Page(lines("Page one says this.")),
        Page(),
        Page(lines("The mani-", "festation went on.", "Range 1-", "2 crore.")),
    ]
)
OTHER = pdf([Page(lines("A different file."))])


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    clock = FakeClock(NOW, step=timedelta(minutes=1))
    with api_client(create_app(Settings(raw_data_dir=tmp_path / "raw"), clock=clock)) as client:
        yield client


def upload(
    client: TestClient,
    content: bytes,
    name: str = "weo-ch1.pdf",
    headers: dict[str, str] = PDF,
    details: dict[str, str] = IMF,
) -> tuple[int, dict[str, Any]]:
    response = client.post(
        "/api/documents",
        params={"file_name": name, **details},
        content=content,
        headers=headers,
    )
    return response.status_code, response.json()


def counts(engine: Engine) -> tuple[int, ...]:
    """Documents, pages, raw artifacts and audit rows, to show a refusal wrote nothing."""
    with Session(engine) as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model)) or 0
            for model in (SourceDocument, DocumentPage, RawArtifact, AuditLog)
        )


def test_an_upload_adds_a_document_and_names_its_parse(client: TestClient) -> None:
    status, body = upload(
        client,
        REPORT,
        details={
            "publisher": "  International Monetary Fund ",
            "title": " World Economic Outlook\t",
            "published_on": "2026-10-13",
        },
    )

    assert status == 201
    assert body["outcome"] == "added"
    document = body["document"]
    parse = document.pop("parse")
    assert document == {
        "id": document["id"],
        "publisher": "International Monetary Fund",
        "title": "World Economic Outlook",
        "published_on": "2026-10-13",
        "uploaded_at": "2026-11-18T10:00:00+05:30",
        "may_send": False,
        "file": {
            "name": "weo-ch1.pdf",
            "size_bytes": len(REPORT),
            "sha256": hashlib.sha256(REPORT).hexdigest(),
        },
    }
    assert parse["parser"].startswith("pdf-text/1; pypdfium2 5.15.2; PDFium ")
    assert (parse["parsed_at"], parse["page_count"], parse["pages_without_text"]) == (
        "2026-11-18T10:00:00+05:30",
        3,
        1,
    )
    assert client.get(f"/api/documents/{document['id']}").json()["parse"] == parse


def test_the_same_bytes_renamed_answer_200_and_change_nothing(
    client: TestClient, clean_ops: Engine
) -> None:
    _, first = upload(client, REPORT)
    before = counts(clean_ops)

    status, repeat = upload(
        client, REPORT, name="copy.pdf", details={"publisher": "Other", "title": "Other"}
    )

    assert status == 200
    assert repeat == {"outcome": "already_in_library", "document": first["document"]}
    assert counts(clean_ops) == before


def test_pages_are_read_exactly_by_their_parse_and_physical_number(client: TestClient) -> None:
    _, body = upload(client, REPORT)
    document, parse = body["document"]["id"], body["document"]["parse"]["id"]

    pages = [client.get(f"/api/document-parses/{parse}/pages/{n}") for n in (1, 2, 3, 4)]

    assert [page.status_code for page in pages] == [200, 200, 200, 404]
    assert pages[2].json() == {
        "parse_id": parse,
        "document_id": document,
        "number": 3,
        "text": "The mani\x02festation went on.\r\nRange 1-\r\n2 crore.",
    }
    assert pages[1].json()["text"] == ""
    assert client.get(f"/api/document-parses/{parse + 1}/pages/1").status_code == 404
    assert client.get(f"/api/document-parses/{parse}/pages/0").status_code == 404


def test_the_file_downloads_as_its_exact_bytes_and_the_raw_view_stays_redacted_text(
    client: TestClient,
) -> None:
    _, body = upload(client, REPORT, name="../My report (final).PDF")
    document = body["document"]

    download = client.get(f"/api/documents/{document['id']}/file")
    raw_id = client.get("/api/raw-artifacts").json()["artifacts"][0]["id"]
    raw = client.get(f"/api/raw-artifacts/{raw_id}/content")

    assert download.status_code == 200
    assert download.content == REPORT
    assert download.headers["content-type"] == "application/pdf"
    assert download.headers["content-disposition"] == (
        'attachment; filename="My_report__final_.PDF.pdf"'
    )
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["x-raw-sha256"] == document["file"]["sha256"]
    assert document["file"]["name"] == "My report (final).PDF"
    assert raw.headers["content-type"].startswith("text/plain")
    assert "content-disposition" not in raw.headers
    assert client.get(f"/api/documents/{document['id'] + 1}/file").status_code == 404


def test_a_correction_replaces_the_details_and_audits_them_once(
    client: TestClient, clean_ops: Engine
) -> None:
    _, body = upload(client, REPORT)
    document = body["document"]
    url = f"/api/documents/{document['id']}/details"
    corrected = {"publisher": "IMF", "title": "WEO, October 2026", "published_on": "2026-10-13"}

    first = client.put(url, json=corrected)
    again = client.put(url, json=corrected)
    cleared = client.put(url, json={**corrected, "published_on": None})

    assert first.status_code == again.status_code == cleared.status_code == 200
    assert first.json() == {**document, **corrected}
    assert again.json() == first.json()
    assert cleared.json()["published_on"] is None
    with Session(clean_ops) as session:
        rows = session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
    assert [(row.action, row.before, row.after) for row in rows] == [
        (
            "correct_document_details",
            {"publisher": IMF["publisher"], "title": IMF["title"], "published_on": None},
            corrected,
        ),
        ("correct_document_details", corrected, {**corrected, "published_on": None}),
    ]
    assert rows[0].occurred_at == NOW + timedelta(minutes=1)


@pytest.mark.parametrize(
    "details",
    [
        {"publisher": "IMF", "title": "   "},
        {"publisher": "", "title": "WEO"},
        {"publisher": "IMF", "title": "WEO\nOctober"},
        {"publisher": "IMF", "title": "x" * 301},
        {"publisher": "IMF", "title": "WEO", "published_on": "2026-02"},
    ],
    ids=["blank-title", "empty-publisher", "control", "long-title", "month-only"],
)
def test_details_must_be_text_with_a_full_date_if_any(
    client: TestClient, clean_ops: Engine, details: dict[str, str]
) -> None:
    _, body = upload(client, REPORT)
    before = counts(clean_ops)

    corrected = client.put(f"/api/documents/{body['document']['id']}/details", json=details)
    status, _ = upload(client, OTHER, details=details)

    assert (corrected.status_code, status) == (422, 422)
    assert counts(clean_ops) == before


def test_a_correction_of_an_unknown_document_is_404(client: TestClient) -> None:
    response = client.put("/api/documents/1/details", json={"publisher": "a", "title": "b"})

    assert response.status_code == 404


def test_the_library_lists_newest_first_and_pages_on(client: TestClient) -> None:
    ids = [upload(client, content)[1]["document"]["id"] for content in (REPORT, OTHER)]

    first = client.get("/api/documents", params={"limit": 1}).json()
    rest = client.get("/api/documents", params={"limit": 1, "before": first["next_before"]})

    assert [item["id"] for item in first["documents"]] == [ids[1]]
    assert first["next_before"] == ids[1]
    oldest = client.get(f"/api/documents/{ids[0]}").json()
    assert rest.json() == {"documents": [oldest], "next_before": None}
    assert client.get("/api/documents", params={"before": 99}).status_code == 404


@pytest.mark.parametrize(
    ("content", "headers", "status", "detail"),
    [
        (
            REPORT,
            {"content-type": "application/octet-stream"},
            415,
            "send the file as application/pdf",
        ),
        (b"%PDF-" + b"0" * MAX_FILE_BYTES, PDF, 413, "the file is larger than 16,777,216 bytes"),
        (b"<html>", PDF, 422, "The file is not a PDF. It does not start with %PDF-."),
        (
            pdf([Page(lines("Locked."))], encrypted=True),
            PDF,
            422,
            "The PDF needs a password to open. Upload a copy without one.",
        ),
        (b"%PDF-1.7\nbroken\n", PDF, 422, "PDFium could not open the file as a PDF."),
    ],
    ids=["media-type", "too-large", "not-pdf", "encrypted", "unreadable"],
)
def test_a_refused_upload_says_why_and_writes_nothing(
    client: TestClient,
    clean_ops: Engine,
    content: bytes,
    headers: dict[str, str],
    status: int,
    detail: str,
) -> None:
    assert upload(client, content, headers=headers) == (status, {"detail": detail})
    assert counts(clean_ops) == (0, 0, 0, 0)


def test_an_upload_while_another_pdf_is_read_is_refused_at_once(
    client: TestClient, clean_ops: Engine, tmp_path: Path
) -> None:
    started = tmp_path / "started"
    code = f"import pathlib, time; pathlib.Path({str(started)!r}).touch(); time.sleep(3)"
    slow = (sys.executable, "-I", "-c", code)
    reading = threading.Thread(target=lambda: _ignore_refusal(slow, tmp_path / "other"))
    # Taken first: the first call times a start-up, which the reader would outlast.
    limit = host_limit(10)
    reading.start()
    try:
        deadline = time.monotonic() + limit
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        asked = time.monotonic()
        response = client.post(
            "/api/documents", params={"file_name": "a.pdf", **IMF}, content=REPORT, headers=PDF
        )
        waited = time.monotonic() - asked
    finally:
        reading.join()

    assert response.status_code == 503
    assert response.json() == {"detail": "Another PDF is being read. Try again in a moment."}
    assert response.headers["retry-after"] == "5"
    assert waited < 1
    assert counts(clean_ops) == (0, 0, 0, 0)
    assert upload(client, REPORT)[0] == 201


def _ignore_refusal(child: tuple[str, ...], scratch: Path) -> None:
    with contextlib.suppress(PdfReadError):
        read_pdf(REPORT, scratch=scratch, child=child)


def test_a_300_page_file_of_exactly_16_mib_is_added(client: TestClient) -> None:
    content = pdf([dense_page(number) for number in range(1, 301)], size=16 * MIB)

    status, body = upload(client, content)

    assert status == 201
    assert len(content) == MAX_FILE_BYTES
    assert body["document"]["parse"]["page_count"] == 300
    page = client.get(f"/api/document-parses/{body['document']['parse']['id']}/pages/300").json()
    assert page["text"].startswith("Page 300 line 00 ")


QUOTE_PATH = "/api/document-parses/{parse}/pages/{number}/quote-check"
JSON = {"content-type": "application/json"}
BAD_QUOTE = {"detail": 'Send JSON of the form {"quote": "..."}, with the quote as text.'}


def check_quote(
    client: TestClient,
    parse: int,
    number: int,
    body: bytes | str,
    headers: dict[str, str] = JSON,
) -> tuple[int, dict[str, Any]]:
    response = client.post(
        QUOTE_PATH.format(parse=parse, number=number), content=body, headers=headers
    )
    return response.status_code, response.json()


def quote(text: str) -> str:
    return json.dumps({"quote": text})


def test_a_found_quote_names_the_parse_page_policy_and_stored_excerpt(
    client: TestClient,
) -> None:
    _, body = upload(client, REPORT)
    document, parse = body["document"]["id"], body["document"]["parse"]["id"]

    status, found = check_quote(client, parse, 3, quote("went on.  Range"))

    assert status == 200
    assert found == {
        "parse_id": parse,
        "document_id": document,
        "number": 3,
        "policy": "quote-check/1",
        "result": {
            "status": "found",
            "message": quote_check.FOUND_MESSAGE,
            "excerpt": {
                "start": 19,
                "end": 34,
                "before": "The mani\x02festation ",
                "match": "went on.\r\nRange",
                "after": " 1-\r\n2 crore.",
            },
        },
    }


def test_a_partial_quote_shows_the_stored_text_around_its_first_occurrence(
    client: TestClient,
) -> None:
    _, body = upload(client, REPORT)
    parse = body["document"]["parse"]["id"]

    _, partial = check_quote(client, parse, 3, quote("festation went on."))

    assert partial["result"] == {
        "status": "not_verified",
        "reason": "partial",
        "message": quote_check.message(
            quote_check.NotVerified(quote_check.Reason.PARTIAL, quote_check.Span(9, 27))
        ),
        "excerpt": {
            "start": 9,
            "end": 27,
            "before": "The mani\x02",
            "match": "festation went on.",
            "after": "\r\nRange 1-\r\n2 crore.",
        },
    }


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("The manifestation went on.", "not_found"),
        ("Page one says this.", "not_found"),
        (" \r\n\t", "empty"),
        ("x" * 2001, "too_long"),
        ("\N{BAR CHART}" * 2001, "too_long"),
    ],
    ids=["unhyphenated", "another-page", "blank", "too-long", "too-long-escaped"],
)
def test_a_quote_not_verified_is_an_answer_with_a_reason_and_no_excerpt(
    client: TestClient, text: str, reason: str
) -> None:
    _, body = upload(client, REPORT)
    parse = body["document"]["parse"]["id"]

    status, answer = check_quote(client, parse, 3, quote(text))

    assert status == 200
    assert answer["result"]["status"] == "not_verified"
    assert answer["result"]["reason"] == reason
    assert answer["result"]["excerpt"] is None
    assert answer["result"]["message"]


@pytest.mark.parametrize(
    "mark", ["\u00ad", "\u200b", "\u2060", "\u200d", "\ufeff", "\u034f", "\ufe0f", "\u180b"]
)
def test_a_page_with_format_characters_returns_an_explicit_refusal(
    client: TestClient, clean_ops: Engine, tmp_path: Path, mark: str
) -> None:
    text = f"Paid 5,{mark}000 crore"
    with Session(clean_ops) as db:
        added = library.add_document(
            db,
            RawStore(tmp_path / "raw"),
            file_name="format.pdf",
            content=REPORT,
            details=library.Details("Test", "Format characters", None),
            clock=lambda: NOW,
            read=lambda _: PdfText("test-reader", (text,)),
        )
        db.commit()
        document = library.document(db, added.document_id)
        assert document is not None
        parse = document.parse.id
    before = counts(clean_ops)
    for submitted in (f"{mark}000 crore", text):
        status, answer = check_quote(client, parse, 1, quote(submitted))
        assert status == 200
        assert answer["result"] == {
            "status": "not_verified",
            "reason": "unsupported_format",
            "message": quote_check.message(
                quote_check.NotVerified(quote_check.Reason.UNSUPPORTED_FORMAT)
            ),
            "excerpt": None,
        }
    assert counts(clean_ops) == before


def test_the_longest_quote_fits_the_body_limit_even_fully_escaped(client: TestClient) -> None:
    _, body = upload(client, REPORT)
    parse = body["document"]["parse"]["id"]
    longest = quote("\N{BAR CHART}" * 2000)

    status, answer = check_quote(client, parse, 3, longest)

    assert len(longest.encode()) > 24_000
    assert (status, answer["result"]["reason"]) == (200, "not_found")


def test_a_quote_is_checked_only_against_the_page_and_parse_named(client: TestClient) -> None:
    _, first = upload(client, REPORT)
    _, other = upload(client, OTHER)
    parse, other_parse = first["document"]["parse"]["id"], other["document"]["parse"]["id"]
    text = quote("A different file.")

    answers = [
        check_quote(client, parse, 1, text),
        check_quote(client, other_parse, 1, text),
    ]

    assert [(a["parse_id"], a["document_id"], a["number"]) for _, a in answers] == [
        (parse, first["document"]["id"], 1),
        (other_parse, other["document"]["id"], 1),
    ]
    assert [a["result"]["status"] for _, a in answers] == ["not_verified", "found"]


def test_a_quote_for_a_page_that_does_not_exist_is_404(client: TestClient) -> None:
    _, body = upload(client, REPORT)
    parse = body["document"]["parse"]["id"]
    text = quote("Page one says this.")

    assert check_quote(client, parse, 4, text) == (404, {"detail": f"parse {parse} has no page 4"})
    assert check_quote(client, parse, 0, text)[0] == 404
    assert check_quote(client, parse + 1, 1, text)[0] == 404


PRIVATE = "a private quote"


@pytest.mark.parametrize(
    "body",
    [
        '{"quote": "' + PRIVATE,
        b'{"quote": "' + PRIVATE.encode() + b'\xff"}',
        '{"quote": "' + PRIVATE + '\\ud800"}',
        '{"quote": "\\ud800\\ud800 ' + PRIVATE + '"}',
        json.dumps({"quote": [PRIVATE]}),
        json.dumps({"quote": 5}),
        json.dumps({"quote": None}),
        json.dumps({"text": PRIVATE}),
        json.dumps({"quote": "ok", "note": PRIVATE}),
        json.dumps([PRIVATE]),
        "",
    ],
    ids=[
        "not-json",
        "not-utf-8",
        "lone-surrogate",
        "surrogates-first",
        "list",
        "number",
        "null",
        "other-field",
        "extra-field",
        "array",
        "empty-body",
    ],
)
def test_a_malformed_body_gets_one_fixed_answer_that_repeats_nothing(
    client: TestClient, caplog: pytest.LogCaptureFixture, body: bytes | str
) -> None:
    caplog.set_level(logging.DEBUG)
    _, added = upload(client, REPORT)
    parse = added["document"]["parse"]["id"]

    response = client.post(QUOTE_PATH.format(parse=parse, number=3), content=body, headers=JSON)

    assert (response.status_code, response.json()) == (422, BAD_QUOTE)
    assert PRIVATE not in response.text
    assert PRIVATE not in caplog.text


def test_a_body_over_the_limit_is_refused_before_it_is_read(client: TestClient) -> None:
    _, added = upload(client, REPORT)
    path = QUOTE_PATH.format(parse=added["document"]["parse"]["id"], number=3)
    limit = 12 * quote_check.MAX_QUOTE_CHARS + 1024
    too_large = {"detail": f"the request body is larger than {limit:,} bytes"}

    declared = client.post(
        path, content=quote("short"), headers={**JSON, "content-length": str(limit + 1)}
    )
    streamed = client.post(path, content=iter([b'{"quote": "', b"x" * limit, b'"}']), headers=JSON)

    assert (declared.status_code, declared.json()) == (413, too_large)
    assert "content-length" not in streamed.request.headers
    assert (streamed.status_code, streamed.json()) == (413, too_large)


def test_a_quote_sent_as_another_media_type_is_refused(client: TestClient) -> None:
    _, added = upload(client, REPORT)
    parse = added["document"]["parse"]["id"]

    refused = check_quote(
        client, parse, 3, quote("went on."), headers={"content-type": "text/plain"}
    )

    assert refused == (415, {"detail": "send the request body as application/json"})


def test_checking_quotes_writes_nothing_and_logs_no_quote(
    client: TestClient, clean_ops: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _, added = upload(client, REPORT)
    parse = added["document"]["parse"]["id"]
    before = counts(clean_ops)

    answers = [
        check_quote(client, parse, 3, quote(text))[1]["result"]["status"]
        for text in (f"went on. {PRIVATE}", "went on. Range", PRIVATE)
    ]

    assert answers == ["not_verified", "found", "not_verified"]
    assert counts(clean_ops) == before
    assert PRIVATE not in caplog.text
