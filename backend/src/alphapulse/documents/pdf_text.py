"""The text on each physical page of a PDF, read by PDFium in a child process of its own.

PDFium is not thread-safe and runs native code on untrusted files, so it never loads in the API
or worker. `read_pdf` hands the file to `_pdfium_child` through anonymous temporary files in a
scratch directory, waits at most `PdfLimits.seconds`, and checks everything the child wrote
before trusting it. One parse runs at a time in a process; another is refused at once as busy,
never queued.

Page text is kept exactly as PDFium returned it inside each page's visible box: line breaks as
CRLF, a hyphen PDFium joined across a line end as U+0002, and invalid UTF-16 as U+FFFD. A page
with no text is an empty string. A NUL refuses the file, because Postgres text cannot hold it.
"""

import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path

log = logging.getLogger(__name__)

MIB = 1024 * 1024
# Names the extraction rules: every physical page, PDFium's bounded text within the page box,
# invalid UTF-16 replaced, a NUL refused. A change to any of them is a new policy.
POLICY = "pdf-text/1"
CHILD: tuple[str, ...] = (sys.executable, "-I", "-m", "alphapulse.documents._pdfium_child")
MAX_PARSER_CHARS = 200
# Room for the parser string and the quotes, commas and brackets around the pages.
_OUTPUT_OVERHEAD = 64 * 1024


@dataclass(frozen=True)
class PdfLimits:
    """What one parse may use. Files inside them are supported, not promised to succeed."""

    max_bytes: int = 16 * MIB
    max_pages: int = 300
    max_text_chars: int = 3_000_000
    # Wall time for the parent, CPU time for the child.
    seconds: float = 20.0
    address_space_bytes: int = 512 * MIB

    @property
    def max_output_bytes(self) -> int:
        # The child writes JSON without ASCII escapes, so no character takes more than six
        # bytes, as an escaped control character such as \u0002 does.
        return 6 * self.max_text_chars + _OUTPUT_OVERHEAD


DEFAULT_LIMITS = PdfLimits()


class Refusal(StrEnum):
    TOO_LARGE = "too_large"
    NOT_PDF = "not_pdf"
    BUSY = "busy"
    ENCRYPTED = "encrypted"
    UNREADABLE = "unreadable"
    NO_PAGES = "no_pages"
    TOO_MANY_PAGES = "too_many_pages"
    TOO_MUCH_TEXT = "too_much_text"
    NUL_IN_TEXT = "nul_in_text"
    TIMED_OUT = "timed_out"
    PARSER_FAILED = "parser_failed"


# The refusals the child itself may report. Everything else it could say is a failure.
CHILD_REFUSALS = frozenset(
    {
        Refusal.ENCRYPTED,
        Refusal.UNREADABLE,
        Refusal.NO_PAGES,
        Refusal.TOO_MANY_PAGES,
        Refusal.TOO_MUCH_TEXT,
        Refusal.NUL_IN_TEXT,
    }
)


def _message(reason: Refusal, limits: PdfLimits) -> str:
    match reason:
        case Refusal.TOO_LARGE:
            return f"The file is larger than {limits.max_bytes:,} bytes."
        case Refusal.NOT_PDF:
            return "The file is not a PDF. It does not start with %PDF-."
        case Refusal.BUSY:
            return "Another PDF is being read. Try again in a moment."
        case Refusal.ENCRYPTED:
            return "The PDF needs a password to open. Upload a copy without one."
        case Refusal.UNREADABLE:
            return "PDFium could not open the file as a PDF."
        case Refusal.NO_PAGES:
            return "The PDF has no pages."
        case Refusal.TOO_MANY_PAGES:
            return f"The PDF has more than {limits.max_pages:,} pages, the most one file may have."
        case Refusal.TOO_MUCH_TEXT:
            return (
                f"The PDF holds more than {limits.max_text_chars:,} characters of text, "
                "the most one file may hold."
            )
        case Refusal.NUL_IN_TEXT:
            return "A page's text holds a NUL character, which the page store cannot keep."
        case Refusal.TIMED_OUT:
            return f"Reading the PDF took longer than {limits.seconds:g} seconds, so it stopped."
        case Refusal.PARSER_FAILED:
            return "The PDF reader stopped without a usable result. The file may be damaged."


class PdfReadError(Exception):
    def __init__(self, reason: Refusal, limits: PdfLimits) -> None:
        super().__init__(_message(reason, limits))
        self.reason = reason


@dataclass(frozen=True)
class PdfText:
    # The policy, the pypdfium2 and PDFium versions, and the extraction method.
    parser: str
    # Index 0 is physical page 1, in the file's page order.
    pages: tuple[str, ...]


_SLOT = threading.Lock()


def read_pdf(
    content: bytes,
    *,
    scratch: Path,
    limits: PdfLimits = DEFAULT_LIMITS,
    child: Sequence[str] = CHILD,
) -> PdfText:
    """Every physical page's text, or PdfReadError. Starts no child for a file it can refuse
    from its size or first bytes, or while another parse is running in this process.
    """
    if len(content) > limits.max_bytes:
        raise PdfReadError(Refusal.TOO_LARGE, limits)
    if not content.startswith(b"%PDF-"):
        raise PdfReadError(Refusal.NOT_PDF, limits)
    if not _SLOT.acquire(blocking=False):
        log.warning("PDF refused: another parse is running")
        raise PdfReadError(Refusal.BUSY, limits)
    try:
        return _parse(content, scratch, limits, child)
    finally:
        _SLOT.release()


def _parse(content: bytes, scratch: Path, limits: PdfLimits, child: Sequence[str]) -> PdfText:
    scratch.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    command = [*child, json.dumps(asdict(limits)), str(os.getpid())]
    with tempfile.TemporaryFile(dir=scratch) as source, tempfile.TemporaryFile(dir=scratch) as out:
        source.write(content)
        source.flush()
        source.seek(0)
        try:
            # Regular files, not pipes, so the child can never block on a full pipe and the
            # parent never buffers more than it chooses to read.
            finished = subprocess.run(  # noqa: S603  (a fixed interpreter and module)
                command,
                stdin=source,
                stdout=out,
                stderr=subprocess.DEVNULL,
                env={},
                timeout=limits.seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            log.warning("PDF refused: the reader ran past %gs and was killed", limits.seconds)
            raise PdfReadError(Refusal.TIMED_OUT, limits) from None
        size = os.fstat(out.fileno()).st_size
        if finished.returncode != 0 or size > limits.max_output_bytes:
            log.warning(
                "PDF refused: the reader exited %d after writing %d bytes",
                finished.returncode,
                size,
            )
            raise PdfReadError(Refusal.PARSER_FAILED, limits)
        out.seek(0)
        written = out.read(limits.max_output_bytes + 1)
    text = _checked(written, limits)
    log.info(
        "read a PDF of %d bytes: %d pages, %d characters, %.2fs",
        len(content),
        len(text.pages),
        sum(len(page) for page in text.pages),
        time.monotonic() - started,
    )
    return text


def _checked(written: bytes, limits: PdfLimits) -> PdfText:
    """The child's output as PdfText, after the same checks the child should have made."""
    failed = PdfReadError(Refusal.PARSER_FAILED, limits)
    try:
        message = json.loads(written.decode("utf-8"))
    except ValueError:
        log.warning("PDF refused: the reader wrote %d bytes that are not JSON", len(written))
        raise failed from None
    match message:
        case {"refused": str(reason)} if len(message) == 1 and reason in CHILD_REFUSALS:
            log.warning("PDF refused by the reader: %s", reason)
            raise PdfReadError(Refusal(reason), limits)
        case {"parser": str(parser), "pages": list(pages)} if (
            len(message) == 2
            and parser.startswith(f"{POLICY}; ")
            and len(parser) <= MAX_PARSER_CHARS
            and parser.isprintable()
            and all(isinstance(page, str) for page in pages)
        ):
            pass
        case _:
            log.warning("PDF refused: the reader's output does not follow the protocol")
            raise failed
    if not pages:
        raise PdfReadError(Refusal.NO_PAGES, limits)
    if len(pages) > limits.max_pages:
        raise PdfReadError(Refusal.TOO_MANY_PAGES, limits)
    if sum(len(page) for page in pages) > limits.max_text_chars:
        raise PdfReadError(Refusal.TOO_MUCH_TEXT, limits)
    if any("\x00" in page for page in pages):
        raise PdfReadError(Refusal.NUL_IN_TEXT, limits)
    try:
        # JSON can carry a lone surrogate as an escape, and no database text can hold one.
        for page in pages:
            page.encode("utf-8")
    except UnicodeEncodeError:
        log.warning("PDF refused: the reader's text is not valid Unicode")
        raise failed from None
    return PdfText(parser, tuple(pages))
