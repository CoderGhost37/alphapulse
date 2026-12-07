"""Reads one PDF's page text with PDFium, alone in its own process. The only importer of
pypdfium2, which Ruff enforces.

`pdf_text.read_pdf` starts it as `python -I -m alphapulse.documents._pdfium_child LIMITS PID`
with an empty environment, the PDF on stdin and stdout a regular file. It writes one JSON
object, `{"parser": ..., "pages": [...]}` or `{"refused": reason}`, and exits 0. Anything else
is a failure the parent reports.
"""

import json
import sys
from collections.abc import Sequence
from typing import Any

from alphapulse.documents import sandbox
from alphapulse.documents.pdf_text import POLICY, PdfLimits, Refusal


def contain(argv: Sequence[str]) -> PdfLimits:
    """Bounds this process before it reads the file or loads PDFium."""
    limits = PdfLimits(**json.loads(argv[0]))
    sandbox.contain(
        parent=int(argv[1]),
        seconds=limits.seconds,
        address_space_bytes=limits.address_space_bytes,
        max_output_bytes=limits.max_output_bytes,
    )
    return limits


def extract(content: bytes, limits: PdfLimits) -> dict[str, Any]:
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(content)
    except pdfium.PdfiumError as error:
        if error.err_code == pdfium.raw.FPDF_ERR_PASSWORD:
            return {"refused": Refusal.ENCRYPTED}
        return {"refused": Refusal.UNREADABLE}
    try:
        count = len(document)
        if count == 0:
            return {"refused": Refusal.NO_PAGES}
        if count > limits.max_pages:
            return {"refused": Refusal.TOO_MANY_PAGES}
        pages: list[str] = []
        total = 0
        for index in range(count):
            page = document[index]
            try:
                textpage = page.get_textpage()
                try:
                    text = str(textpage.get_text_bounded(errors="replace"))
                finally:
                    textpage.close()
            finally:
                page.close()
            total += len(text)
            if total > limits.max_text_chars:
                return {"refused": Refusal.TOO_MUCH_TEXT}
            if "\x00" in text:
                return {"refused": Refusal.NUL_IN_TEXT}
            pages.append(text)
    except pdfium.PdfiumError:
        return {"refused": Refusal.UNREADABLE}
    finally:
        document.close()
    parser = (
        f"{POLICY}; pypdfium2 {pdfium.PYPDFIUM_INFO.version}; PDFium {pdfium.PDFIUM_INFO.version}"
        "; get_text_bounded (page box); errors=replace"
    )
    return {"parser": parser, "pages": pages}


def main() -> None:
    limits = contain(sys.argv[1:])
    result = extract(sys.stdin.buffer.read(), limits)
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode())
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
