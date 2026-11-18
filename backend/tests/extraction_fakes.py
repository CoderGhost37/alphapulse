"""A fake OpenAI for extraction tests, and a document to extract from."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
from conftest import FakeClock
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.documents import library
from alphapulse.documents.pdf_text import PdfText
from alphapulse.raw_store import RawStore

# 10:00 IST on 18 Nov 2026.
NOW = datetime(2026, 11, 18, 4, 30, tzinfo=UTC)
PAGES = (
    "Oil prices are projected to fall\r\nby 12 percent in 2027.",
    "Revenue Deficit 564296 523846\r\n15. Fiscal Deficit 1568936",
)
OIL = "Oil prices are projected to fall by 12 percent"
TABLE = "Revenue Deficit 564296 523846"


def add_document(
    engine: Engine, tmp_path: Path, *, may_send: bool = True, content: bytes = b"%PDF-1.7 weo"
) -> int:
    with Session(engine) as session:
        added = library.add_document(
            session,
            RawStore(tmp_path / "raw"),
            file_name="weo.pdf",
            content=content,
            details=library.Details("International Monetary Fund", "World Economic Outlook", None),
            clock=FakeClock(NOW),
            read=lambda _: PdfText("test-reader", PAGES),
        )
        session.commit()
    if may_send:
        with Session(engine) as session:
            library.set_may_send(session, added.document_id, True, now=NOW)
            session.commit()
    return added.document_id


def theme(
    title: str = "Crude oil prices falling",
    quotes: list[tuple[int, str]] | None = None,
    sectors: list[tuple[str, str]] | None = None,
    *,
    ref: str,
) -> dict[str, Any]:
    return {
        "evidence": [
            {"document": ref, "page": page, "quote": quote} for page, quote in quotes or [(1, OIL)]
        ],
        "title": title,
        "geography": "global",
        "driver": "commodity",
        "direction": "down",
        "horizon": "6_to_18_months",
        "stage_hint": "emerging",
        "affected_sectors": [
            {"sector": code, "sign": sign, "reason": f"Inferred: {code} moves."}
            for code, sign in sectors or [("autos", "positive"), ("oil_gas", "negative")]
        ],
    }


def response(
    themes: list[dict[str, Any]] | None = None,
    *,
    input_tokens: int = 1_000,
    output_tokens: int = 500,
    status: str = "completed",
) -> dict[str, Any]:
    text = json.dumps({"themes": themes or []})
    return {
        "object": "response",
        "id": "resp_test",
        "status": status,
        "model": "gpt-6.2-sol",
        "service_tier": "default",
        "error": None,
        "incomplete_details": None,
        "output": [
            {
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            }
        ],
        "usage": {
            "input_tokens": input_tokens,
            "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
            "output_tokens": output_tokens,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": input_tokens + output_tokens,
        },
    }


Handler = Callable[[httpx2.Request], httpx2.Response]


@dataclass
class FakeOpenAI:
    """Answers the count and generation calls, and remembers what was sent."""

    counted: int = 1_000
    answer: Handler | dict[str, Any] = field(default_factory=response)
    requests: list[httpx2.Request] = field(default_factory=list)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.path == "/v1/responses/input_tokens":
            return httpx2.Response(
                200, json={"object": "response.input_tokens", "input_tokens": self.counted}
            )
        if callable(self.answer):
            return self.answer(request)
        return httpx2.Response(200, json=self.answer)

    @property
    def generations(self) -> list[httpx2.Request]:
        return [r for r in self.requests if r.url.path == "/v1/responses"]

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self))
