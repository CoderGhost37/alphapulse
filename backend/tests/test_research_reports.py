"""Research reports over HTTP: entering one with a checked quote per figure, the rating
mapping, units, edits and deletes, and the consensus across reports.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.documents import library
from alphapulse.documents.pdf_text import PdfText
from alphapulse.models import AuditLog, Instrument, PriceBar, ReportFigure, ResearchReport
from alphapulse.models.enums import AssetClass, Timeframe
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

# 10:00 IST on 20 Nov 2026.
NOW = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)
ISIN, OTHER_ISIN = "INE000A01011", "INE000B01019"
BROKER_PAGES = (
    "Bharat Gears Ltd | Initiating coverage\r\nRating: BUY\r\n"
    "Target price: Rs 1,450 (12 months)\r\nWe like the order book.",
    # A number followed by a three-letter capital label such as EPS reads as a currency amount,
    # so the EPS row comes first.
    "Key estimates (Rs crore) FY27E FY28E\r\nEPS (Rs) 45.20 53.85\r\n"
    "Revenue 12,450.5 14,320.0\r\nEBITDA 2,105.2 2,480.9\r\nSource: company, broker estimates",
)
OTHER_PAGES = ("A different note. Rating: SELL\r\nTarget price: Rs 900 (12 months)",)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW, step=timedelta(0))


def add_document(
    engine: Engine, store: RawStore, name: str, pages: tuple[str, ...]
) -> tuple[int, int]:
    """A stored document with the given page texts: its id and its first parse's id."""
    with Session(engine) as session:
        added = library.add_document(
            session,
            store,
            file_name=f"{name}.pdf",
            content=f"%PDF-1.7 {name}".encode(),
            details=library.Details("Example Securities", name, None),
            clock=FakeClock(NOW),
            read=lambda _: PdfText("test-reader", pages),
        )
        session.commit()
        found = library.document(session, added.document_id)
        assert found is not None
        return found.id, found.parse.id


@pytest.fixture
def seed(clean_ops: Engine, tmp_path: Path) -> dict[str, int]:
    store = RawStore(tmp_path / "raw")
    document, parse = add_document(clean_ops, store, "Bharat Gears initiation", BROKER_PAGES)
    other_document, other_parse = add_document(clean_ops, store, "Another note", OTHER_PAGES)
    with Session(clean_ops) as session:
        session.add_all(
            [
                Instrument(
                    isin=ISIN, symbol="BHGR", name="Bharat Gears", asset_class=AssetClass.EQUITY
                ),
                Instrument(
                    isin=OTHER_ISIN, symbol="OTHR", name="Other", asset_class=AssetClass.EQUITY
                ),
            ]
        )
        session.commit()
    return {
        "parse": parse,
        "document": document,
        "other_parse": other_parse,
        "other_document": other_document,
    }


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with api_client(create_app(Settings(raw_data_dir=tmp_path / "raw"), clock=clock)) as client:
        yield client


def cite(parse_id: int, page: int, quote: str) -> dict[str, Any]:
    return {"parse_id": parse_id, "page_number": page, "quote": quote}


def report(seed: dict[str, int], **changes: Any) -> dict[str, Any]:
    parse = seed["parse"]
    table = {
        "revenue": ("Revenue 12,450.5 14,320.0", "12450.5", "14320.0"),
        "ebitda": ("EBITDA 2,105.2 2,480.9", "2105.2", "2480.9"),
        "eps": ("EPS (Rs) 45.20 53.85", "45.20", "53.85"),
    }
    body = {
        "document_id": seed["document"],
        "broker": "Example Securities",
        "report_date": "2026-11-18",
        "rating": {"word": "BUY", "citation": cite(parse, 1, "Rating: BUY")},
        "target": {
            "price": "1450",
            "horizon_months": 12,
            "citation": cite(parse, 1, "Target price: Rs 1,450 (12 months)"),
        },
        "estimates": [
            {
                "fiscal_year": year,
                "metric": metric,
                "value": values[index],
                "citation": cite(parse, 2, values[0]),
            }
            for metric, values in table.items()
            for index, year in ((1, 2027), (2, 2028))
        ],
    }
    return {**body, **changes}


def add_close(engine: Engine, isin: str, day: date, close: str) -> None:
    with Session(engine) as session:
        instrument_id = session.scalar(select(Instrument.id).where(Instrument.isin == isin))
        price = Decimal(close)
        session.add(
            PriceBar(
                instrument_id=instrument_id,
                timeframe=Timeframe.DAY,
                starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
                open=price,
                high=price,
                low=price,
                close=price,
                volume=1000,
            )
        )
        session.commit()


def counts(engine: Engine) -> tuple[int, int, int]:
    """Reports, figures and audit rows."""
    with Session(engine) as session:
        return tuple(  # type: ignore[return-value]
            session.scalar(select(func.count()).select_from(model)) or 0
            for model in (ResearchReport, ReportFigure, AuditLog)
        )


def audits(engine: Engine) -> list[AuditLog]:
    with Session(engine) as session:
        return list(session.scalars(select(AuditLog).order_by(AuditLog.id)))


def test_a_report_is_entered_with_every_figure_cited(
    client: TestClient, seed: dict[str, int], clean_ops: Engine
) -> None:
    response = client.post(f"/api/companies/{ISIN}/reports", json=report(seed))

    assert response.status_code == 201, response.text
    [entered] = response.json()["reports"]
    assert entered["broker"] == "Example Securities"
    assert (entered["rating"], entered["rating_text"]) == ("buy", "BUY")
    assert (Decimal(entered["target_price"]), entered["horizon_months"]) == (Decimal(1450), 12)
    assert entered["rating_citation"]["quote"] == "Rating: BUY"
    assert entered["rating_citation"]["policy"] == "quote-check/1"
    assert entered["target_citation"]["page_number"] == 1
    assert [(e["fiscal_year"], e["metric"], Decimal(e["value"])) for e in entered["estimates"]] == [
        (2027, "revenue", Decimal("12450.5")),
        (2027, "ebitda", Decimal("2105.2")),
        (2027, "eps", Decimal("45.20")),
        (2028, "revenue", Decimal("14320.0")),
        (2028, "ebitda", Decimal("2480.9")),
        (2028, "eps", Decimal("53.85")),
    ]
    # The span is where the quote sits in the stored page text.
    revenue = entered["estimates"][0]["citation"]
    page = BROKER_PAGES[1]
    assert page[revenue["start"] : revenue["end"]] == "Revenue 12,450.5 14,320.0"
    assert counts(clean_ops) == (1, 8, 1)
    [audit] = audits(clean_ops)
    assert (audit.action, audit.entity_type, audit.before) == (
        "add_research_report",
        "research_report",
        None,
    )
    assert audit.after is not None
    assert audit.after["isin"] == ISIN
    assert len(audit.after["figures"]) == 8


def test_units_follow_the_metric(client: TestClient, seed: dict[str, int]) -> None:
    body = client.post(f"/api/companies/{ISIN}/reports", json=report(seed)).json()

    units = {e["metric"]: e["unit"] for e in body["reports"][0]["estimates"]}
    assert units == {"revenue": "crore", "ebitda": "crore", "eps": "rupees"}


def test_an_eps_finer_than_a_price_column_is_refused(
    client: TestClient, seed: dict[str, int], clean_ops: Engine
) -> None:
    body = report(seed)
    body["estimates"][4]["value"] = "45.123456789"

    response = client.post(f"/api/companies/{ISIN}/reports", json=body)

    assert response.status_code == 422
    assert "FY27 EPS" in response.json()["detail"]
    assert counts(clean_ops) == (0, 0, 0)


@pytest.mark.parametrize(
    ("figure", "change"),
    [
        ("the rating", lambda body: body["rating"]["citation"].update(quote="Rating: SELL")),
        (
            "the target price",
            lambda body: body["target"]["citation"].update(quote="Target price: Rs 1,450"),
        ),
        ("FY28 EBITDA", lambda body: body["estimates"][3]["citation"].update(quote="EBITDA 2,105")),
    ],
)
def test_a_figure_whose_quote_fails_the_check_refuses_the_report(
    client: TestClient, seed: dict[str, int], clean_ops: Engine, figure: str, change: Any
) -> None:
    body = report(seed)
    change(body)

    response = client.post(f"/api/companies/{ISIN}/reports", json=body)

    assert response.status_code == 422
    assert f"The quote for {figure} was not verified" in response.json()["detail"]
    assert counts(clean_ops) == (0, 0, 0)


def test_a_quote_on_another_documents_page_is_refused(
    client: TestClient, seed: dict[str, int], clean_ops: Engine
) -> None:
    body = report(seed)
    # The quote is on the other document's page, word for word.
    body["rating"]["citation"] = cite(seed["other_parse"], 1, "Rating: SELL")

    response = client.post(f"/api/companies/{ISIN}/reports", json=body)

    assert response.status_code == 422
    assert "another document" in response.json()["detail"]
    assert counts(clean_ops) == (0, 0, 0)


@pytest.mark.parametrize(
    ("word", "bucket"),
    [
        ("BUY", "buy"),
        ("Strong-Buy", "buy"),
        ("Accumulate", "add"),
        ("ADD", "add"),
        ("Neutral", "hold"),
        ("reduce", "reduce"),
        ("SELL", "sell"),
        ("Not Rated", "not_rated"),
        ("NR", "not_rated"),
        ("Outperform", "buy"),
        ("OVERWEIGHT", "buy"),
        ("Market Perform", "hold"),
        ("Sector-perform", "hold"),
        ("Equal-weight", "hold"),
        ("Equalweight", "hold"),
        ("In-line", "hold"),
        ("Underperform", "sell"),
        ("Underweight", "sell"),
    ],
)
def test_a_brokers_word_maps_to_its_bucket_and_is_kept_as_typed(
    client: TestClient, seed: dict[str, int], word: str, bucket: str
) -> None:
    body = report(seed)
    body["rating"]["word"] = word

    response = client.post(f"/api/companies/{ISIN}/reports", json=body)

    assert response.status_code == 201, response.text
    entered = response.json()["reports"][0]
    assert (entered["rating"], entered["rating_text"]) == (bucket, word)


def test_a_word_that_is_not_mapped_needs_a_bucket(client: TestClient, seed: dict[str, int]) -> None:
    body = report(seed)
    body["rating"]["word"] = "Trading call"

    refused = client.post(f"/api/companies/{ISIN}/reports", json=body)
    body["rating"]["bucket"] = "add"
    chosen = client.post(f"/api/companies/{ISIN}/reports", json=body)

    assert refused.status_code == 422
    assert "Choose the bucket “Trading call” means" in refused.json()["detail"]
    assert chosen.status_code == 201
    entered = chosen.json()["reports"][0]
    assert (entered["rating"], entered["rating_text"]) == ("add", "Trading call")


def test_a_chosen_bucket_overrides_the_one_a_relative_word_is_read_as(
    client: TestClient, seed: dict[str, int]
) -> None:
    body = report(seed)
    # At CLSA outperform is the second step, below high-conviction outperform.
    body["rating"] |= {"word": "Outperform", "bucket": "add"}

    response = client.post(f"/api/companies/{ISIN}/reports", json=body)

    assert response.status_code == 201, response.text
    entered = response.json()["reports"][0]
    assert (entered["rating"], entered["rating_text"]) == ("add", "Outperform")


def test_one_report_per_document_and_company(
    client: TestClient, seed: dict[str, int], clean_ops: Engine
) -> None:
    first = client.post(f"/api/companies/{ISIN}/reports", json=report(seed))
    again = client.post(f"/api/companies/{ISIN}/reports", json=report(seed, broker="Changed"))
    # A sector note covers several companies: the same document on another company is a report.
    other = client.post(f"/api/companies/{OTHER_ISIN}/reports", json=report(seed))

    assert (first.status_code, again.status_code, other.status_code) == (201, 409, 201)
    assert counts(clean_ops)[0] == 2


def test_an_edit_is_audited_with_before_and_after_and_the_same_values_write_nothing(
    client: TestClient, seed: dict[str, int], clean_ops: Engine, clock: FakeClock
) -> None:
    client.post(f"/api/companies/{ISIN}/reports", json=report(seed))
    edited = report(seed, broker="Example Securities Ltd")
    edited.pop("document_id")
    edited["target"] = None
    url = f"/api/companies/{ISIN}/reports/{seed['document']}"
    clock.now = NOW + timedelta(hours=1)

    response = client.put(url, json=edited)
    again = client.put(url, json=edited)

    assert (response.status_code, again.status_code) == (200, 200)
    [entered] = again.json()["reports"]
    assert entered["broker"] == "Example Securities Ltd"
    assert (entered["target_price"], entered["target_citation"]) == (None, None)
    assert entered["changed_at"] > entered["entered_at"]
    assert counts(clean_ops) == (1, 7, 2)
    edit = audits(clean_ops)[-1]
    assert edit.action == "edit_research_report"
    assert edit.before is not None and edit.after is not None
    assert (edit.before["broker"], edit.after["broker"]) == (
        "Example Securities",
        "Example Securities Ltd",
    )
    assert (edit.before["target_price"], edit.after["target_price"]) == ("1450", None)


def test_a_delete_is_audited_and_the_report_is_gone(
    client: TestClient, seed: dict[str, int], clean_ops: Engine
) -> None:
    client.post(f"/api/companies/{ISIN}/reports", json=report(seed))
    url = f"/api/companies/{ISIN}/reports/{seed['document']}"

    deleted = client.delete(url)
    missing = client.delete(url)

    assert (deleted.status_code, missing.status_code) == (204, 404)
    assert client.get(f"/api/companies/{ISIN}/reports").json()["reports"] == []
    assert counts(clean_ops) == (0, 0, 2)
    gone = audits(clean_ops)[-1]
    assert (gone.action, gone.after) == ("delete_research_report", None)
    assert gone.before is not None and gone.before["rating_text"] == "BUY"


def test_an_unknown_company_or_report_is_404(client: TestClient, seed: dict[str, int]) -> None:
    edited = report(seed)
    edited.pop("document_id")

    assert client.get("/api/companies/INE999Z01019/reports").status_code == 404
    assert (
        client.put(f"/api/companies/{ISIN}/reports/{seed['document']}", json=edited).status_code
        == 404
    )


def test_a_report_dated_after_today_in_india_is_refused(
    client: TestClient, seed: dict[str, int]
) -> None:
    response = client.post(
        f"/api/companies/{ISIN}/reports", json=report(seed, report_date="2026-11-21")
    )

    assert response.status_code == 422
    assert "after today" in response.json()["detail"]


def enter(
    client: TestClient, seed: dict[str, int], isin: str, document: str, **changes: Any
) -> None:
    body = report(seed, **changes)
    body["document_id"] = seed[document]
    response = client.post(f"/api/companies/{isin}/reports", json=body)
    assert response.status_code == 201, response.text


def other_document(seed: dict[str, int], word: str, price: str) -> dict[str, Any]:
    """A second report on the company, cited on the other document's page."""
    parse = seed["other_parse"]
    return {
        "rating": {"word": word, "citation": cite(parse, 1, f"Rating: {word}")},
        "target": {
            "price": price,
            "citation": cite(parse, 1, "Target price: Rs 900 (12 months)"),
        },
        "estimates": [],
    }


def test_the_consensus_counts_current_reports_and_marks_the_older_stale(
    client: TestClient, seed: dict[str, int], clean_ops: Engine
) -> None:
    add_close(clean_ops, ISIN, date(2026, 11, 17), "1180")
    add_close(clean_ops, ISIN, date(2026, 11, 18), "1200")
    enter(client, seed, ISIN, "document", report_date="2026-05-20")
    enter(
        client,
        seed,
        ISIN,
        "other_document",
        report_date="2026-05-19",
        **other_document(seed, "SELL", "900"),
    )

    body = client.get(f"/api/companies/{ISIN}/reports").json()

    assert (body["today"], body["current_from"]) == ("2026-11-20", "2026-05-20")
    assert body["close"] == {"day": "2026-11-18", "price": "1200"}
    assert [(r["report_date"], r["stale"]) for r in body["reports"]] == [
        ("2026-05-20", False),
        ("2026-05-19", True),
    ]
    # 1450 over 1200 is 20.83% up.
    assert body["reports"][0]["upside"] == "20.83"
    summary = body["summary"]
    assert (summary["current"], summary["with_target"]) == (1, 1)
    assert {row["rating"]: row["count"] for row in summary["ratings"]} == {
        "buy": 1,
        "add": 0,
        "hold": 0,
        "reduce": 0,
        "sell": 0,
        "not_rated": 0,
    }
    assert (Decimal(summary["median_target"]), summary["upside"]) == (Decimal(1450), "20.83")


def test_stale_reads_the_day_in_india(
    client: TestClient, seed: dict[str, int], clock: FakeClock
) -> None:
    enter(client, seed, ISIN, "document", report_date="2026-05-19")
    # 01:30 IST on 20 Nov is still 19 Nov in UTC.
    clock.now = datetime(2026, 11, 19, 20, 0, tzinfo=UTC)

    body = client.get(f"/api/companies/{ISIN}/reports").json()

    assert body["today"] == "2026-11-20"
    assert body["reports"][0]["stale"] is True
    assert body["summary"]["current"] == 0


def test_the_median_target_of_two_current_reports_is_their_mean(
    client: TestClient, seed: dict[str, int], clean_ops: Engine
) -> None:
    add_close(clean_ops, ISIN, date(2026, 11, 18), "1000")
    enter(client, seed, ISIN, "document")
    enter(client, seed, ISIN, "other_document", **other_document(seed, "SELL", "900"))

    summary = client.get(f"/api/companies/{ISIN}/reports").json()["summary"]

    assert {row["rating"]: row["count"] for row in summary["ratings"]}["sell"] == 1
    assert {row["rating"]: row["count"] for row in summary["ratings"]}["buy"] == 1
    assert Decimal(summary["median_target"]) == Decimal(1175)
    assert summary["upside"] == "17.50"


def test_without_a_close_there_is_no_upside(client: TestClient, seed: dict[str, int]) -> None:
    enter(client, seed, ISIN, "document")

    body = client.get(f"/api/companies/{ISIN}/reports").json()

    assert body["close"] is None
    assert body["reports"][0]["upside"] is None
    assert Decimal(body["summary"]["median_target"]) == Decimal(1450)
    assert body["summary"]["upside"] is None


def test_documents_are_searched_by_title_or_publisher_in_any_case(
    client: TestClient, seed: dict[str, int]
) -> None:
    def titles(search: str) -> list[str]:
        response = client.get("/api/documents", params={"search": search})
        return [document["title"] for document in response.json()["documents"]]

    assert titles("bharat GEARS") == ["Bharat Gears initiation"]
    assert titles("example securities") == ["Another note", "Bharat Gears initiation"]
    assert titles("nothing like it") == []
