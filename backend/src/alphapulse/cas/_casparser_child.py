"""Reads one CAMS or KFintech CAS with casparser, alone in its own process. The only importer
of casparser, which Ruff enforces.

`statement.read_cas` starts it as `python -I -m alphapulse.cas._casparser_child LIMITS PID`
with an empty environment. Standard input is the password's length in UTF-8 bytes as 4
big-endian bytes, the password, then the PDF. It writes one JSON object to standard output,
the statement with every personal detail dropped (`normalise`) or `{"refused": reason}`, and
exits 0. Anything else is a failure the parent reports. Nothing it writes holds the password,
and casparser's own messages are never passed on, since they can quote the file.
"""

import io
import json
import re
import struct
import sys
from collections.abc import Sequence
from datetime import datetime
from importlib import metadata
from typing import Any

from alphapulse.cas.statement import POLICY, CasLimits, CasRefusal
from alphapulse.documents import sandbox

# casparser classifies a row by its description and the sign of its units, and calls a row
# with units added a purchase whatever it says, so a reversed redemption reads as a purchase.
_REVERSAL_WORDS = re.compile(
    r"reversal|reversed|rejection|rejected|dishonou?red|mismatch|insufficient\s+balance|"
    r"payment\s+not\s+received",
    re.IGNORECASE,
)
_ADVISOR = re.compile(r"(?i)ARN-?\d{1,10}|INA\d{9}|DIRECT|INZ\d{9}")
# What could identify the holder if casparser quotes it in a warning: a PAN, an email
# address, and any run of 8 or more digits, such as a phone or folio number.
_PERSONAL = re.compile(
    r"[A-Z]{5}[0-9]{4}[A-Z]|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\d[\d ]{6,}\d", re.IGNORECASE
)
_WARNING_CHARS = 300


def contain(argv: Sequence[str]) -> CasLimits:
    """Bounds this process before it reads the file or loads casparser."""
    limits = CasLimits(**json.loads(argv[0]))
    sandbox.contain(
        parent=int(argv[1]),
        seconds=limits.seconds,
        address_space_bytes=limits.address_space_bytes,
        max_output_bytes=limits.max_output_bytes,
    )
    return limits


def _iso_day(value: object) -> str | None:
    """casparser's dates are ISO dates or text such as 01-Jan-2000."""
    if not isinstance(value, str) or not value:
        return None
    for pattern in ("%Y-%m-%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(value, pattern).date().isoformat()  # noqa: DTZ007
        except ValueError:
            continue
    return None


def _plain(value: object) -> str | None:
    return None if value is None else str(value)


def _clean_warning(text: str) -> str:
    return _PERSONAL.sub("[REDACTED]", " ".join(text.split()))[:_WARNING_CHARS]


def _label(scheme: dict[str, Any]) -> str:
    # casparser starts each warning about a scheme with this label.
    return f"{scheme['scheme']!r} [{scheme['rta_code']}]"


def normalise(raw: dict[str, Any], parser: str) -> dict[str, Any]:
    """casparser's `CASData.model_dump(mode="json", by_alias=True)`, keeping only what the
    import reads. Drops investor_info, each folio's PAN, KYC flags and holder's name, each
    scheme's nominees, and each row's description and gift counterparty.
    """
    warnings = [str(item) for item in raw.get("parse_warnings") or []]
    claimed: set[int] = set()
    folios = []
    for folio in raw["folios"]:
        schemes = []
        for scheme in folio["schemes"]:
            label = _label(scheme)
            mine = [i for i, text in enumerate(warnings) if text.startswith(label)]
            claimed.update(mine)
            advisor = scheme.get("advisor") or ""
            found = _ADVISOR.search(advisor)
            valuation = scheme.get("valuation") or {}
            schemes.append(
                {
                    "name": " ".join(str(scheme["scheme"]).split()),
                    "isin": scheme.get("isin") or None,
                    "amfi": _plain(scheme.get("amfi")) or None,
                    "rta": str(scheme.get("rta") or ""),
                    "rta_code": str(scheme.get("rta_code") or ""),
                    "advisor": found.group(0).upper() if found else None,
                    "open": _plain(scheme["open"]),
                    "close": _plain(scheme["close"]),
                    "close_calculated": _plain(scheme["close_calculated"]),
                    "valuation": {
                        "date": _iso_day(valuation.get("date")),
                        "nav": _plain(valuation.get("nav")),
                        "value": _plain(valuation.get("value")),
                    },
                    "warnings": [_clean_warning(warnings[i]) for i in mine],
                    "transactions": [
                        {
                            "date": _iso_day(row["date"]),
                            "type": str(row["type"]),
                            "amount": _plain(row.get("amount")),
                            "units": _plain(row.get("units")),
                            "nav": _plain(row.get("nav")),
                            "balance": _plain(row.get("balance")),
                            "reversal_words": bool(
                                _REVERSAL_WORDS.search(str(row.get("description") or ""))
                            ),
                        }
                        for row in scheme["transactions"]
                    ],
                }
            )
        folios.append(
            {
                "folio": "".join(str(folio["folio"]).split()),
                "amc": " ".join(str(folio["amc"]).split()),
                "schemes": schemes,
            }
        )
    period = raw.get("statement_period") or {}
    return {
        "parser": parser,
        "file_type": str(raw.get("file_type")),
        "statement": {"from": _iso_day(period.get("from")), "to": _iso_day(period.get("to"))},
        "folios": folios,
        "warnings": [_clean_warning(text) for i, text in enumerate(warnings) if i not in claimed],
    }


def read(content: bytes, password: str) -> dict[str, Any]:
    import casparser
    from casparser.exceptions import CASParseError, IncorrectPasswordError, ParserException
    from casparser.types import CASData

    try:
        data = casparser.read_cas_pdf(io.BytesIO(content), password, sort_transactions=False)
    except IncorrectPasswordError:
        return {"refused": CasRefusal.WRONG_PASSWORD}
    except CASParseError as error:
        if "identify the CAS issuer" in str(error):
            return {"refused": CasRefusal.NOT_CAS}
        if "DETAILED or SUMMARY" in str(error):
            return {"refused": CasRefusal.NOT_DETAILED}
        return {"refused": CasRefusal.UNREADABLE}
    except ParserException:
        return {"refused": CasRefusal.UNREADABLE}
    if not isinstance(data, CASData) or data.cas_type != "DETAILED":
        return {"refused": CasRefusal.NOT_DETAILED}
    parser = (
        f"{POLICY}; casparser {casparser.__version__}; pypdfium2 {metadata.version('pypdfium2')}"
    )
    return normalise(data.model_dump(mode="json", by_alias=True), parser)


def main() -> None:
    contain(sys.argv[1:])
    frame = sys.stdin.buffer.read()
    try:
        (length,) = struct.unpack(">I", frame[:4])
        password = frame[4 : 4 + length].decode("utf-8")
        content = frame[4 + length :]
        del frame
        result = read(content, password)
        del password
    # An exception's text can quote the file, so none is passed on.
    except Exception:
        result = {"refused": CasRefusal.PARSER_FAILED}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode())
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
