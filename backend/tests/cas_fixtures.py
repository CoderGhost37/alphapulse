"""Made-up CAS statements as the casparser child answers them, a child that answers one, and
the stored schemes they name. No real statement is used: casparser has not yet been run on
Kushagra's own.
"""

import hashlib
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from alphapulse.cas.statement import POLICY, CasStatement, parse_statement
from alphapulse.models import Scheme, SchemeTaxClassification
from alphapulse.models.enums import SchemePlan, SchemeTaxClass

PARSER = f"{POLICY}; casparser 1.4.1; pypdfium2 5.15.2"
INDEX_ISIN = "INF000A01AA1"
INDEX_CODE = 900001
LIQUID_ISIN = "INF000B01BB2"
LIQUID_CODE = 900002
LIQUID_IDCW_ISIN = "INF000B01BC0"
LIQUID_IDCW_CODE = 900003
REGULAR_ISIN = "INF000A01AB9"
REGULAR_CODE = 900004
INDEX_NAME = "Alpha Nifty 50 Index Fund - Direct Plan - Growth"
LIQUID_NAME = "Beta Liquid Fund - Direct Plan - Growth"


@dataclass
class Row:
    on: str
    kind: str
    amount: str | None
    units: str | None
    nav: str | None = None
    reversal_words: bool = False
    event: str | None = None


def buy(on: str, amount: str, units: str, nav: str, kind: str = "PURCHASE_SIP") -> Row:
    return Row(on, kind, amount, units, nav)


def sell(on: str, amount: str, units: str, nav: str, kind: str = "REDEMPTION") -> Row:
    return Row(on, kind, f"-{amount}", f"-{units}", nav)


def stamp(on: str, amount: str) -> Row:
    return Row(on, "STAMP_DUTY_TAX", amount, None)


def stt(on: str, amount: str) -> Row:
    return Row(on, "STT_TAX", amount, None)


@dataclass
class CasSchemeSpec:
    name: str = INDEX_NAME
    isin: str | None = INDEX_ISIN
    amfi: str | None = str(INDEX_CODE)
    rows: list[Row] = field(default_factory=list)
    opening: str = "0"
    # The statement's closing units. None adds up the rows.
    closing: str | None = None
    closing_calculated: str | None = None
    # Warning codes as the child writes them.
    warnings: list[dict[str, Any]] = field(default_factory=list)
    # The registrar's code for the scheme. None makes one from the name, so two schemes of one
    # folio carry two codes.
    rta_code: str | None = None
    rta: str = "CAMS"

    def as_json(self, valued_on: str) -> dict[str, Any]:
        balance = Decimal(self.opening)
        transactions = []
        for row in self.rows:
            if row.units is not None:
                balance += Decimal(row.units)
            transactions.append(
                {
                    "date": row.on,
                    "type": row.kind,
                    "amount": row.amount,
                    "units": row.units,
                    "nav": row.nav,
                    "balance": None if row.units is None else str(balance),
                    "reversal_words": row.reversal_words,
                    "event": row.event,
                }
            )
        return {
            "name": self.name,
            "isin": self.isin,
            "amfi": self.amfi,
            "rta": self.rta,
            "rta_code": self.rta_code
            or "X" + hashlib.sha256(self.name.encode()).hexdigest()[:6].upper(),
            "advisor": "DIRECT",
            "open": self.opening,
            "close": self.closing if self.closing is not None else str(balance),
            "close_calculated": self.closing_calculated or str(balance),
            "valuation": {"date": valued_on, "nav": "10", "value": "100"},
            "warnings": self.warnings,
            "transactions": transactions,
        }


def statement_json(
    folios: dict[tuple[str, str], list[CasSchemeSpec]],
    *,
    start: str | None = "2020-01-01",
    end: str = "2026-12-04",
    warnings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """`folios` maps (AMC, folio number) to the folio's schemes."""
    return {
        "parser": PARSER,
        "file_type": "CAMS",
        "statement": {"from": start, "to": end},
        "folios": [
            {"folio": number, "amc": amc, "schemes": [s.as_json(end) for s in schemes]}
            for (amc, number), schemes in folios.items()
        ],
        "warnings": warnings or [],
    }


def statement(
    folios: dict[tuple[str, str], list[CasSchemeSpec]],
    *,
    start: str | None = "2020-01-01",
    end: str = "2026-12-04",
    warnings: list[dict[str, Any]] | None = None,
) -> CasStatement:
    message = statement_json(folios, start=start, end=end, warnings=warnings)
    encoded = json.dumps(message).encode()
    return parse_statement(message, hashlib.sha256(encoded).hexdigest())


def answering_child(tmp_path: Path, message: dict[str, Any] | bytes) -> tuple[str, ...]:
    """A child that reads its whole input and answers `message`. It records the password it
    was given, its arguments and its environment in `tmp_path`, so a test can say where the
    password went.
    """
    answer = tmp_path / "answer.json"
    answer.write_bytes(message if isinstance(message, bytes) else json.dumps(message).encode())
    seen = tmp_path / "seen.json"
    script = "\n".join(
        [
            "import hashlib, json, os, struct, sys",
            "frame = sys.stdin.buffer.read()",
            "(n,) = struct.unpack('>I', frame[:4])",
            "pdf = hashlib.sha256(frame[4 + n:]).hexdigest()",
            "seen = {'password': frame[4:4 + n].decode(), 'argv': sys.argv,",
            "        'env': dict(os.environ), 'pdf_sha256': pdf}",
            f"open({str(seen)!r}, 'w').write(json.dumps(seen))",
            f"sys.stdout.buffer.write(open({str(answer)!r}, 'rb').read())",
        ]
    )
    return (sys.executable, "-c", script)


def seen_by_child(tmp_path: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((tmp_path / "seen.json").read_text())
    return found


def schemes(session: Session) -> dict[int, Scheme]:
    """The stored AMFI schemes the statements name."""
    rows = [
        Scheme(
            amfi_code=INDEX_CODE,
            isin_payout_or_growth=INDEX_ISIN,
            name=INDEX_NAME,
            plan=SchemePlan.DIRECT,
            option="Growth",
            amc="Alpha Mutual Fund",
            category="Other Scheme - Index Funds",
        ),
        Scheme(
            amfi_code=REGULAR_CODE,
            isin_payout_or_growth=REGULAR_ISIN,
            name="Alpha Nifty 50 Index Fund - Regular Plan - Growth",
            plan=SchemePlan.REGULAR,
            option="Growth",
            amc="Alpha Mutual Fund",
            category="Other Scheme - Index Funds",
        ),
        Scheme(
            amfi_code=LIQUID_CODE,
            isin_payout_or_growth=LIQUID_ISIN,
            name=LIQUID_NAME,
            plan=SchemePlan.DIRECT,
            option="Growth",
            amc="Beta Mutual Fund",
            category="Debt Scheme - Liquid Fund",
        ),
        Scheme(
            amfi_code=LIQUID_IDCW_CODE,
            isin_payout_or_growth=LIQUID_IDCW_ISIN,
            name="Beta Liquid Fund - Direct Plan - IDCW",
            plan=SchemePlan.DIRECT,
            option="IDCW",
            amc="Beta Mutual Fund",
            category="Debt Scheme - Liquid Fund",
        ),
    ]
    session.add_all(rows)
    session.flush()
    for row in rows:
        session.add(
            SchemeTaxClassification(
                scheme_id=row.id,
                derived_class=SchemeTaxClass.EQUITY_ORIENTED_FUND
                if "Index" in row.name
                else SchemeTaxClass.SPECIFIED_DEBT_FUND,
                basis=row.category or "",
                derived_reason="Seeded for a test.",
                lock_in_months=None,
                classified_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
        )
    session.flush()
    return {row.amfi_code: row for row in rows}
