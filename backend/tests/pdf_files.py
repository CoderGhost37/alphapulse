"""Writes small sanitized PDFs for tests, with only the standard library.

Every page draws its text in Helvetica at the positions given, so a test knows exactly which
characters sit inside or outside a page's boxes. Nothing here comes from a real document.

Run as a script to write one dense synthetic PDF padded to an exact size:
`python pdf_files.py OUT --pages N --size BYTES`.
"""

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

LETTER = (0.0, 0.0, 612.0, 792.0)


@dataclass(frozen=True)
class Run:
    """One string drawn with its baseline starting at x, y in PDF points."""

    x: float
    y: float
    text: str


@dataclass(frozen=True)
class Page:
    runs: Sequence[Run] = ()
    media_box: tuple[float, float, float, float] = LETTER
    crop_box: tuple[float, float, float, float] | None = None
    font_size: float = 10.0


def lines(*texts: str, top: float = 720.0, leading: float = 14.0) -> tuple[Run, ...]:
    """Lines of text down the left margin, one under the other."""
    return tuple(Run(72.0, top - index * leading, text) for index, text in enumerate(texts))


@dataclass
class _Objects:
    bodies: dict[int, bytes] = field(default_factory=dict)

    def add(self, body: bytes) -> int:
        number = len(self.bodies) + 1
        self.bodies[number] = body
        return number

    def set(self, number: int, body: bytes) -> None:
        self.bodies[number] = body


def _stream(content: bytes, entries: bytes = b"") -> bytes:
    return b"<< /Length %d%s >>\nstream\n" % (len(content), entries) + content + b"\nendstream"


def _literal(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return b"(" + escaped.encode("cp1252") + b")"


def _box(box: tuple[float, float, float, float]) -> bytes:
    return ("[" + " ".join(f"{value:g}" for value in box) + "]").encode()


def _to_unicode(mapping: Mapping[str, str]) -> bytes:
    pairs = " ".join(f"<{ord(code):02X}> <{target}>" for code, target in sorted(mapping.items()))
    return (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /Test def "
        "/CMapType 2 def 1 begincodespacerange <00> <FF> endcodespacerange "
        f"{len(mapping)} beginbfchar {pairs} endbfchar endcmap "
        "CMapName currentdict /CMap defineresource pop end end"
    ).encode()


def pdf(
    pages: Sequence[Page],
    *,
    encrypted: bool = False,
    to_unicode: Mapping[str, str] | None = None,
    size: int | None = None,
) -> bytes:
    """A PDF with these pages.

    `encrypted` adds a standard security handler whose user password is not empty, so no
    reader can open the file without a password. `to_unicode` maps single characters to UTF-16
    hex, such as `{"A": "D800"}` for a lone surrogate. `size` pads the file with a comment to
    exactly that many bytes.
    """
    objects = _Objects()
    catalog = objects.add(b"")
    tree = objects.add(b"")
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding"
    if to_unicode:
        font += b" /ToUnicode %d 0 R" % objects.add(_stream(_to_unicode(to_unicode)))
    font_number = objects.add(font + b" >>")
    kids = []
    for page in pages:
        text = b" ".join(
            b"1 0 0 1 %s %s Tm %s Tj"
            % (f"{run.x:g}".encode(), f"{run.y:g}".encode(), _literal(run.text))
            for run in page.runs
        )
        content = b"BT /F1 %s Tf %s ET" % (f"{page.font_size:g}".encode(), text)
        resources = b"/Font << /F1 %d 0 R >>" % font_number
        contents = objects.add(_stream(content))
        crop = b" /CropBox " + _box(page.crop_box) if page.crop_box else b""
        kids.append(
            objects.add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox %s%s /Resources << %s >> "
                b"/Contents %d 0 R >>" % (tree, _box(page.media_box), crop, resources, contents)
            )
        )
    objects.set(catalog, b"<< /Type /Catalog /Pages %d 0 R >>" % tree)
    references = b" ".join(b"%d 0 R" % kid for kid in kids)
    objects.set(tree, b"<< /Type /Pages /Kids [%s] /Count %d >>" % (references, len(kids)))
    trailer = b""
    if encrypted:
        handler = objects.add(
            b"<< /Filter /Standard /V 1 /R 2 /O <%s> /U <%s> /P -4 >>" % (b"11" * 32, b"22" * 32)
        )
        identifier = b"<00112233445566778899aabbccddeeff>"
        trailer = b" /Encrypt %d 0 R /ID [%s %s]" % (handler, identifier, identifier)

    def write(filler: int) -> bytes:
        out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number in range(1, len(objects.bodies) + 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n%s\nendobj\n" % (number, objects.bodies[number])
        if filler:
            out += b"%" + b"0" * (filler - 2) + b"\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
        out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
        out += b"trailer\n<< /Size %d /Root %d 0 R%s >>\n" % (len(offsets) + 1, catalog, trailer)
        out += b"startxref\n%d\n%%%%EOF\n" % xref
        return bytes(out)

    content = write(0)
    if size is None:
        return content
    filler = size - len(content)
    while filler >= 2:
        content = write(filler)
        if len(content) == size:
            return content
        filler += size - len(content)
    raise ValueError(f"cannot pad a {len(content):,} byte PDF to {size:,} bytes")


# About as many characters as the densest page of the IMF chapter in the PDF study.
DENSE_LINES = 98
DENSE_LINE = 99


def dense_page(number: int) -> Page:
    """A page of 98 lines of 99 characters, each line naming its page and line."""
    texts = []
    for line in range(DENSE_LINES):
        stamp = f"Page {number:03d} line {line:02d} "
        texts.append((stamp + "abcdefghij klmnopqrst uvwxyz 0123456789 " * 3)[:DENSE_LINE])
    return Page(lines(*texts, top=770.0, leading=7.6), font_size=5.0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--pages", type=int, required=True)
    parser.add_argument("--size", type=int, required=True)
    args = parser.parse_args()
    pages = [dense_page(number) for number in range(1, args.pages + 1)]
    args.out.write_bytes(pdf(pages, size=args.size))


if __name__ == "__main__":
    main()
