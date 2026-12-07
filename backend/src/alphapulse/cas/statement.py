"""A CAMS and KFintech Detailed CAS, read by casparser in a child process of its own.

casparser opens the PDF with PDFium, which runs native code on an untrusted file, so it never
loads in the API, the worker or a command. `read_cas` hands the child the password and the PDF
on a pipe and takes its answer from a memory file, so neither the statement nor anything read
from it is written to disk. It waits at most `CasLimits.seconds` and checks everything the
child wrote before trusting it. One read runs at a time in a process; another is refused at
once as busy, never queued.

The child drops the PAN, KYC flags, the holder's name, address, email and phone, nominees and
every row's description before it answers, so they never reach this process. What is left is
the statement period, each folio's number and AMC, and each scheme's codes, balances and unit
rows. A row's description survives only as a fixed event code (`ROW_EVENTS`), and casparser's
warnings only as a fixed code with a page, a date or a unit count (`WARNING_CODES`), because
casparser quotes the PDF in them. The password and the PDF are never logged, stored or put in
an error, and the child gets neither in its arguments or its environment. Nothing the child
wrote goes into a log line.
"""

import hashlib
import json
import logging
import os
import re
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import IO, Any

log = logging.getLogger(__name__)

MIB = 1024 * 1024
# Names what the child keeps and drops. A change to either is a new policy.
POLICY = "cas/2"
CHILD: tuple[str, ...] = (sys.executable, "-I", "-m", "alphapulse.cas._casparser_child")
MAX_PASSWORD_CHARS = 128
MAX_PARSER_CHARS = 200
# casparser's TransactionType names, which the child passes on as they are.
ROW_KINDS = frozenset(
    {
        "PURCHASE",
        "PURCHASE_SIP",
        "REDEMPTION",
        "DIVIDEND_PAYOUT",
        "DIVIDEND_REINVEST",
        "SWITCH_IN",
        "SWITCH_IN_MERGER",
        "SWITCH_OUT",
        "SWITCH_OUT_MERGER",
        "STT_TAX",
        "STAMP_DUTY_TAX",
        "TDS_TAX",
        "SEGREGATION",
        "GIFT_IN",
        "GIFT_OUT",
        "MISC",
        "UNKNOWN",
        "REVERSAL",
    }
)
FILE_TYPES = frozenset({"CAMS", "KFINTECH"})
# What a row's description says happened, when it is something casparser has no kind for and
# calls a purchase or redemption from the sign of its units. The child reads it from the
# description, which it then drops.
ROW_EVENTS = frozenset(
    {
        "transmission",
        "transfer",
        "merger",
        "consolidation",
        "bonus",
        "segregation",
        "gift",
        "demat",
        "pledge",
        "split",
    }
)
# casparser's warnings, as the child recognises them. Each carries only what is named here.
WARNING_CODES = frozenset(
    {
        # The rows stop adding up to the printed running balance: `on` and `units`, the gap.
        "balance_break",
        # The rows miss the printed closing balance: `units`, the gap.
        "closing_mismatch",
        # A scheme's heading could not be read, so it and its rows were skipped: `page`.
        "heading_unreadable",
        # A scheme's heading had no opening balance after it, so it was skipped: `at`.
        "heading_dropped",
        # A warning the child does not recognise. Its text is dropped.
        "unrecognised",
    }
)
HEADING_PLACES = {"amc": "an AMC heading", "folio": "a folio heading", "end": "the end of the file"}


@dataclass(frozen=True)
class CasLimits:
    """What one read may use."""

    max_bytes: int = 16 * MIB
    # Wall time for the parent, CPU time for the child.
    seconds: float = 60.0
    address_space_bytes: int = 1024 * MIB
    max_output_bytes: int = 32 * MIB


DEFAULT_LIMITS = CasLimits()


# Ruff's S105 reads the member names below as passwords. They are reasons.
class CasRefusal(StrEnum):
    TOO_LARGE = "too_large"
    NOT_PDF = "not_pdf"
    NO_PASSWORD = "no_password"  # noqa: S105
    PASSWORD_TOO_LONG = "password_too_long"  # noqa: S105
    BUSY = "busy"
    WRONG_PASSWORD = "wrong_password"  # noqa: S105
    NOT_CAS = "not_cas"
    NOT_DETAILED = "not_detailed"
    UNREADABLE = "unreadable"
    TIMED_OUT = "timed_out"
    PARSER_FAILED = "parser_failed"


# The refusals the child itself may report. Everything else it could say is a failure.
CHILD_REFUSALS = frozenset(
    {
        CasRefusal.WRONG_PASSWORD,
        CasRefusal.NOT_CAS,
        CasRefusal.NOT_DETAILED,
        CasRefusal.UNREADABLE,
        CasRefusal.PARSER_FAILED,
    }
)


def _message(reason: CasRefusal, limits: CasLimits) -> str:
    match reason:
        case CasRefusal.TOO_LARGE:
            return f"The file is larger than {limits.max_bytes:,} bytes."
        case CasRefusal.NOT_PDF:
            return "The file is not a PDF. It does not start with %PDF-."
        case CasRefusal.NO_PASSWORD:
            return "Give the password you chose when you requested the statement."
        case CasRefusal.PASSWORD_TOO_LONG:
            return f"The password is longer than {MAX_PASSWORD_CHARS} characters."
        case CasRefusal.BUSY:
            return "Another statement is being read. Try again in a moment."
        case CasRefusal.WRONG_PASSWORD:
            return "The password does not open this PDF."
        case CasRefusal.NOT_CAS:
            return (
                "The PDF is not a CAMS or KFintech consolidated account statement. Upload the "
                "statement as it arrived by email; a re-saved or printed copy cannot be read."
            )
        case CasRefusal.NOT_DETAILED:
            return (
                "The PDF is a summary or depository statement, which has no transactions. "
                "Request a Detailed statement from CAMS."
            )
        case CasRefusal.UNREADABLE:
            return "casparser could not read the statement's layout."
        case CasRefusal.TIMED_OUT:
            return (
                f"Reading the statement took longer than {limits.seconds:g} seconds, so it stopped."
            )
        case CasRefusal.PARSER_FAILED:
            return "The statement reader stopped without a usable result."


class CasReadError(Exception):
    def __init__(self, reason: CasRefusal, limits: CasLimits = DEFAULT_LIMITS) -> None:
        super().__init__(_message(reason, limits))
        self.reason = reason


@dataclass(frozen=True)
class CasRow:
    """One row of a scheme, as casparser classified it. Signed as printed: units leaving the
    folio are negative.
    """

    on: date
    kind: str
    amount: Decimal | None
    units: Decimal | None
    nav: Decimal | None
    balance: Decimal | None
    # The row's description reads like a reversal or rejection, whatever casparser's kind.
    reversal_words: bool = False
    # A `ROW_EVENTS` code when the description names an event the ledger cannot treat safely.
    event: str | None = None


@dataclass(frozen=True)
class CasScheme:
    name: str
    # Only the ISIN the statement printed in the scheme's heading. casparser also guesses one
    # from the name and code when none is printed; the child drops that guess.
    isin: str | None
    # The AMFI code casparser's own table gives the printed ISIN, else None.
    amfi_code: int | None
    rta: str
    rta_code: str
    # A distributor's ARN or an adviser's code, which marks a regular plan bought through one.
    advisor: str | None
    opening: Decimal
    closing: Decimal
    # The opening plus every row's units, as casparser added them up.
    closing_calculated: Decimal
    valued_on: date | None
    nav: Decimal | None
    value: Decimal | None
    # Where casparser found the rows do not add up to the printed balances, as sentences this
    # process wrote from the child's codes.
    warnings: tuple[str, ...]
    rows: tuple[CasRow, ...]


@dataclass(frozen=True)
class CasFolio:
    number: str
    amc: str
    schemes: tuple[CasScheme, ...]


@dataclass(frozen=True)
class CasStatement:
    # The policy and the casparser, pypdfium2 and PDFium versions.
    parser: str
    file_type: str
    period_from: date | None
    period_to: date | None
    folios: tuple[CasFolio, ...]
    # casparser's warnings that name no scheme it returned, as sentences from their codes.
    warnings: tuple[str, ...]
    # SHA-256 of the child's answer, so a confirmed import can be held to the preview.
    digest: str


_SLOT = threading.Lock()


def read_cas(
    content: bytes,
    password: str,
    *,
    limits: CasLimits = DEFAULT_LIMITS,
    child: Sequence[str] = CHILD,
) -> CasStatement:
    """The statement, or CasReadError. Starts no child for a file or password it can refuse
    from its size or first bytes, or while another read is running in this process.
    """
    if len(content) > limits.max_bytes:
        raise CasReadError(CasRefusal.TOO_LARGE, limits)
    if not content.startswith(b"%PDF-"):
        raise CasReadError(CasRefusal.NOT_PDF, limits)
    if not password:
        raise CasReadError(CasRefusal.NO_PASSWORD, limits)
    if len(password) > MAX_PASSWORD_CHARS:
        raise CasReadError(CasRefusal.PASSWORD_TOO_LONG, limits)
    if not _SLOT.acquire(blocking=False):
        log.warning("CAS refused: another read is running")
        raise CasReadError(CasRefusal.BUSY, limits)
    try:
        secret = password.encode("utf-8")
        frame = struct.pack(">I", len(secret)) + secret + content
        started = time.monotonic()
        written = _run(frame, limits, child)
        del frame, secret
    finally:
        _SLOT.release()
    statement = _checked(written, limits)
    log.info(
        "read a CAS of %d bytes: %d folios, %d schemes, %.2fs",
        len(content),
        len(statement.folios),
        sum(len(folio.schemes) for folio in statement.folios),
        time.monotonic() - started,
    )
    return statement


def _memory_file() -> IO[bytes] | None:
    if not hasattr(os, "memfd_create"):
        return None
    return os.fdopen(os.memfd_create("cas-answer", os.MFD_CLOEXEC), "w+b")


def _run(frame: bytes, limits: CasLimits, child: Sequence[str]) -> bytes:
    command = [*child, json.dumps(asdict(limits)), str(os.getpid())]
    # A memory file, so the child's file-size limit bounds what it can write and nothing it
    # writes reaches a disk. Without memfd (macOS) the answer comes on a pipe.
    out = _memory_file()
    try:
        try:
            finished = subprocess.run(  # noqa: S603  (a fixed interpreter and module)
                command,
                input=frame,
                stdout=subprocess.PIPE if out is None else out,
                stderr=subprocess.DEVNULL,
                env={},
                timeout=limits.seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            log.warning("CAS refused: the reader ran past %gs and was killed", limits.seconds)
            raise CasReadError(CasRefusal.TIMED_OUT, limits) from None
        if out is None:
            written = finished.stdout or b""
        else:
            out.seek(0)
            written = out.read(limits.max_output_bytes + 1)
    finally:
        if out is not None:
            out.close()
    if finished.returncode != 0 or len(written) > limits.max_output_bytes:
        log.warning(
            "CAS refused: the reader exited %d after writing %d bytes",
            finished.returncode,
            len(written),
        )
        raise CasReadError(CasRefusal.PARSER_FAILED, limits)
    return written


def _checked(written: bytes, limits: CasLimits) -> CasStatement:
    failed = CasReadError(CasRefusal.PARSER_FAILED, limits)
    try:
        message = json.loads(written.decode("utf-8"))
    except ValueError:
        log.warning("CAS refused: the reader wrote %d bytes that are not JSON", len(written))
        raise failed from None
    match message:
        case {"refused": str(reason)} if len(message) == 1 and reason in CHILD_REFUSALS:
            log.warning("CAS refused by the reader: %s", reason)
            raise CasReadError(CasRefusal(reason), limits)
        case dict():
            pass
        case _:
            log.warning("CAS refused: the reader's output does not follow the protocol")
            raise failed
    try:
        return parse_statement(message, hashlib.sha256(written).hexdigest())
    except (KeyError, TypeError, ValueError, InvalidOperation) as error:
        # Only the error's type: its text can quote what the child wrote.
        log.warning(
            "CAS refused: the reader's output does not follow the protocol (%s)",
            type(error).__name__,
        )
        raise failed from None


def _text(value: object, name: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or not value.isprintable() or len(value) > 500:
        raise ValueError(f"{name} is not short printable text")
    if not empty and not value.strip():
        raise ValueError(f"{name} is empty")
    return value


def _optional_text(value: object, name: str) -> str | None:
    return None if value is None else _text(value, name)


def _decimal(value: object, name: str) -> Decimal:
    if not isinstance(value, str):
        raise TypeError(f"{name} is not a decimal string")
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError(f"{name} is not finite")
    return number


def _optional_decimal(value: object, name: str) -> Decimal | None:
    return None if value is None else _decimal(value, name)


def _day(value: object, name: str) -> date:
    if not isinstance(value, str):
        raise TypeError(f"{name} is not a date")
    return date.fromisoformat(value)


def _optional_day(value: object, name: str) -> date | None:
    return None if value is None else _day(value, name)


def _list(value: object, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{name} is not a list")
    return value


_ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")


def _day_text(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def _units_text(value: Decimal) -> str:
    return f"{abs(value).normalize():f}"


def _warning(item: object) -> str:
    """The sentence for one of the child's warning codes. Only this process writes the words."""
    if not isinstance(item, dict) or not set(item) <= {"code", "page", "on", "units", "at"}:
        raise TypeError("a warning is not a code")
    code = item["code"]
    if code not in WARNING_CODES:
        raise ValueError("unknown warning code")
    match code:
        case "balance_break":
            on, units = _day(item["on"], "on"), _decimal(item["units"], "units")
            return (
                f"casparser found the rows stop adding up to the printed unit balance on "
                f"{_day_text(on)}, {_units_text(units)} units apart, so a row may be missing or "
                "misread."
            )
        case "closing_mismatch":
            units = _decimal(item["units"], "units")
            return (
                f"casparser found the rows miss the printed closing balance by "
                f"{_units_text(units)} units, so a row may be missing or misread."
            )
        case "heading_unreadable":
            page = item["page"]
            if not isinstance(page, int) or isinstance(page, bool) or not 0 < page < 100_000:
                raise ValueError("page is not a page number")
            return (
                f"casparser could not read a scheme's heading on page {page}, so that scheme and "
                "its rows are not in the statement it read."
            )
        case "heading_dropped":
            at = item["at"]
            if at not in HEADING_PLACES:
                raise ValueError("unknown heading place")
            return (
                f"casparser found a scheme's heading with no opening balance before "
                f"{HEADING_PLACES[at]}, so that scheme and its rows are not in the statement it "
                "read."
            )
        case _:
            return "casparser gave a warning the import does not recognise; its words are not kept."


def _row(item: dict[str, Any]) -> CasRow:
    kind = _text(item["type"], "type")
    if kind not in ROW_KINDS:
        raise ValueError("unknown row type")
    reversal = item.get("reversal_words", False)
    if not isinstance(reversal, bool):
        raise TypeError("reversal_words is not a boolean")
    event = item.get("event")
    if event is not None and event not in ROW_EVENTS:
        raise ValueError("unknown row event")
    return CasRow(
        on=_day(item["date"], "date"),
        kind=kind,
        amount=_optional_decimal(item["amount"], "amount"),
        units=_optional_decimal(item["units"], "units"),
        nav=_optional_decimal(item["nav"], "nav"),
        balance=_optional_decimal(item["balance"], "balance"),
        reversal_words=reversal,
        event=event,
    )


def _scheme(item: dict[str, Any]) -> CasScheme:
    isin = _optional_text(item["isin"], "isin")
    if isin is not None and not _ISIN.fullmatch(isin):
        raise ValueError("isin is not an ISIN")
    amfi = item["amfi"]
    if amfi is not None and not (isinstance(amfi, str) and amfi.isdigit() and len(amfi) <= 9):
        raise ValueError("amfi is not a scheme code")
    valuation = item["valuation"]
    return CasScheme(
        name=_text(item["name"], "name"),
        isin=isin,
        amfi_code=None if amfi is None or int(amfi) == 0 else int(amfi),
        rta=_text(item["rta"], "rta", empty=True),
        rta_code=_text(item["rta_code"], "rta_code", empty=True),
        advisor=_optional_text(item["advisor"], "advisor"),
        opening=_decimal(item["open"], "open"),
        closing=_decimal(item["close"], "close"),
        closing_calculated=_decimal(item["close_calculated"], "close_calculated"),
        valued_on=_optional_day(valuation["date"], "valuation date"),
        nav=_optional_decimal(valuation["nav"], "valuation nav"),
        value=_optional_decimal(valuation["value"], "valuation value"),
        warnings=tuple(_warning(w) for w in _list(item["warnings"], "warnings")),
        rows=tuple(_row(row) for row in _list(item["transactions"], "transactions")),
    )


def parse_statement(message: dict[str, Any], digest: str) -> CasStatement:
    """The child's answer as a statement. Raises on anything outside the protocol."""
    parser = _text(message["parser"], "parser")
    if not parser.startswith(f"{POLICY}; ") or len(parser) > MAX_PARSER_CHARS:
        raise ValueError("parser names another policy")
    file_type = _text(message["file_type"], "file_type")
    if file_type not in FILE_TYPES:
        raise ValueError("the file type is not CAMS or KFintech")
    period = message["statement"]
    return CasStatement(
        parser=parser,
        file_type=file_type,
        period_from=_optional_day(period["from"], "from"),
        period_to=_optional_day(period["to"], "to"),
        folios=tuple(
            CasFolio(
                number=_text(folio["folio"], "folio"),
                amc=_text(folio["amc"], "amc"),
                schemes=tuple(_scheme(item) for item in _list(folio["schemes"], "schemes")),
            )
            for folio in _list(message["folios"], "folios")
        ),
        warnings=tuple(_warning(w) for w in _list(message["warnings"], "warnings")),
        digest=digest,
    )
