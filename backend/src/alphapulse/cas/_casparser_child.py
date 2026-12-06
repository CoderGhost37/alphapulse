"""Reads one CAMS or KFintech CAS with casparser, alone in its own process. The only importer
of casparser, which Ruff enforces.

`statement.read_cas` starts it as `python -I -m alphapulse.cas._casparser_child LIMITS PID`
with an empty environment. Standard input is the password's length in UTF-8 bytes as 4
big-endian bytes, the password, then the PDF. It writes one JSON object to standard output,
the statement with every personal detail dropped (`normalise`) or `{"refused": reason}`, and
exits 0. Anything else is a failure the parent reports. Nothing it writes holds the password,
and no text of casparser's or of the file is passed on: a row's description becomes an event
code and a warning a warning code, since either can quote the file.
"""

import io
import json
import re
import struct
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation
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
# The same test casparser makes for a systematic transfer, which it treats as a switch.
_STP = re.compile(r"\bs\s*t\s*p\b|systematic\s+transfer", re.IGNORECASE)
# Events casparser has no kind for, or classifies only in some wordings, so it calls the row a
# purchase or a redemption from the sign of its units. The first that matches names the row.
_EVENTS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (code, re.compile(pattern, re.IGNORECASE))
    for code, pattern in (
        ("transmission", r"transmission"),
        ("merger", r"\bmerg(?:er|ed|ing)|\bamalgamat"),
        ("consolidation", r"consolidat"),
        ("bonus", r"\bbonus"),
        ("segregation", r"segregat"),
        ("gift", r"\bgift"),
        ("demat", r"\b(?:de|re)mat\b|\b(?:de|re)materiali[sz]"),
        ("pledge", r"\bpledge|\blien\b|\binvoc"),
        ("split", r"\bsplit"),
        ("transfer", r"transfer|\btrf\b|lateral\s+shift"),
    )
)
_ADVISOR = re.compile(r"(?i)ARN-?\d{1,10}|INA\d{9}|DIRECT|INZ\d{9}")
_FULL_ISIN = re.compile(r"INF[0-9A-Z]{8}[0-9]")
# casparser 1.4.1's warnings, after the scheme's label where it has one. Only the groups named
# here leave the child; the rest of the text can quote the holder's name and address.
_WARNINGS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "balance_break",
        re.compile(
            r"unit-balance discontinuity at (?P<on>\d{4}-\d{2}-\d{2}) .*?"
            r"\(\u0394=(?P<units>-?\d+(?:\.\d+)?)\)"
        ),
    ),
    (
        "closing_mismatch",
        re.compile(r"closing unit balance mismatch .*?\(\u0394=(?P<units>-?\d+(?:\.\d+)?)\)"),
    ),
    (
        "heading_unreadable",
        re.compile(
            r"unparseable scheme header region before 'Opening Unit Balance' on page "
            r"(?P<page>\d{1,5});"
        ),
    ),
    (
        "heading_dropped",
        re.compile(
            r"scheme header region discarded at (?P<at>AMC boundary|folio boundary|"
            r"end of document) "
        ),
    ),
)
_HEADING_PLACES = {"AMC boundary": "amc", "folio boundary": "folio", "end of document": "end"}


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


def coded(text: str) -> dict[str, Any]:
    """casparser's warning as a code and the numbers it gave, never its words."""
    for code, pattern in _WARNINGS:
        found = pattern.search(text)
        if found is None:
            continue
        fields = found.groupdict()
        if "units" in fields:
            try:
                fields["units"] = str(Decimal(fields["units"]))
            except InvalidOperation:
                break
        if "page" in fields:
            fields["page"] = int(fields["page"])
        if "at" in fields:
            fields["at"] = _HEADING_PLACES[fields["at"]]
        return {"code": code, **fields}
    return {"code": "unrecognised"}


def event(description: object) -> str | None:
    """The event a row's description names that casparser may have taken for a purchase or a
    redemption, or None. A systematic transfer is a switch, not a transfer.
    """
    text = " ".join(str(description or "").split())
    for code, pattern in _EVENTS:
        if pattern.search(text) and not (code == "transfer" and _STP.search(text)):
            return code
    return None


def _label(scheme: dict[str, Any]) -> str:
    # casparser starts each warning about a scheme with this label.
    return f"{scheme['scheme']!r} [{scheme['rta_code']}]"


Heading = tuple[str, str, str]


class PrintedIsins:
    """Stands in for casparser's ISIN lookup to note the ISIN each scheme's heading printed,
    by the scheme's name, registrar and code. casparser passes the printed one in and, when it
    is missing or unknown to its table, returns a guess from the name and code instead.
    """

    def __init__(self, search: Callable[..., tuple[Any, Any, Any]]) -> None:
        self.search = search
        self.printed: dict[Heading, str | None] = {}

    def __call__(
        self, scheme_name: str, rta: str, rta_code: str, isin: str | None = None
    ) -> tuple[Any, Any, Any]:
        heading = (scheme_name, rta, rta_code)
        printed = isin if isin and _FULL_ISIN.fullmatch(isin) else None
        # Two headings that read alike but print different ISINs name neither.
        if heading in self.printed and self.printed[heading] != printed:
            printed = None
        self.printed[heading] = printed
        return self.search(scheme_name, rta, rta_code, isin=isin)


def normalise(
    raw: dict[str, Any], parser: str, printed: Mapping[Heading, str | None]
) -> dict[str, Any]:
    """casparser's `CASData.model_dump(mode="json", by_alias=True)`, keeping only what the
    import reads. Drops investor_info, each folio's PAN, KYC flags and holder's name, each
    scheme's nominees, each row's description and gift counterparty, and every warning's words.
    `printed` holds the ISIN each heading printed: a scheme keeps an ISIN only when one was
    printed, and casparser's AMFI code only when its table found it from that ISIN.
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
            isin = printed.get(
                (str(scheme["scheme"]), str(scheme.get("rta")), str(scheme.get("rta_code")))
            )
            looked_up = isin is not None and scheme.get("isin") == isin
            schemes.append(
                {
                    "name": " ".join(str(scheme["scheme"]).split()),
                    "isin": isin,
                    "amfi": (_plain(scheme.get("amfi")) or None) if looked_up else None,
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
                    "warnings": [coded(warnings[i][len(label) :]) for i in mine],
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
                            "event": event(row.get("description")),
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
        "warnings": [coded(text) for i, text in enumerate(warnings) if i not in claimed],
    }


def read(content: bytes, password: str) -> dict[str, Any]:
    import casparser
    from casparser.exceptions import CASParseError, IncorrectPasswordError, ParserException
    from casparser.parsers import cams_detailed
    from casparser.types import CASData

    printed = PrintedIsins(cams_detailed.isin_search)
    cams_detailed.isin_search = printed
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
    return normalise(data.model_dump(mode="json", by_alias=True), parser, printed.printed)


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
