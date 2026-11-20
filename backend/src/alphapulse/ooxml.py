"""Reads cells from an Excel workbook (XLSX) within size bounds, using the standard library.

It reports what each cell holds and decides nothing about it. A formula is never evaluated:
its cached result is reported beside it, and the caller chooses whether to trust that. Only
the parts the workbook links to as its document, sheets and shared strings are opened, so
document properties and custom XML are never parsed.
"""

import posixpath
import re
import zipfile
import zlib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from xml.etree import ElementTree

_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_RELATIONSHIP = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
_RELATIONSHIP_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_CHUNK = 64 * 2**10
_ENCODING = re.compile(rb"""<\?xml[^>]*\bencoding=["']([^"']*)["']""")
_REF = re.compile(r"([A-Z]{1,3})([1-9][0-9]*)")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?")
_OTHER_TYPES = {"e": "the error", "b": "the boolean", "str": "the formula result", "d": "the date"}


class WorkbookError(ValueError):
    """The file is not a workbook this reader can open, naming the part or cell."""


@dataclass(frozen=True)
class Limits:
    """Bounds that refuse a ZIP bomb before it is inflated."""

    unzipped_bytes: int
    part_bytes: int
    # Largest unzipped size of a part over its compressed size.
    ratio: int


@dataclass(frozen=True)
class Number:
    # The sheet and cell, such as "Monthly Prices B10".
    where: str
    # As the cell stores it, which need not be a decimal literal.
    text: str

    @property
    def value(self) -> Decimal | None:
        """The exact decimal the text spells, or None when it is not a decimal literal."""
        return Decimal(self.text) if _NUMBER.fullmatch(self.text) else None


@dataclass(frozen=True)
class Text:
    where: str
    text: str


@dataclass(frozen=True)
class Unsupported:
    where: str
    # What the cell holds, such as "the error '#N/A'" or "an inline string".
    what: str


@dataclass(frozen=True)
class Formula:
    where: str
    # The result Excel saved with the formula, or "no cached result".
    cached: Number | Text | Unsupported


type Cell = Number | Text | Formula | Unsupported
type Row = Mapping[str, Cell]


def shown(cell: Cell) -> str:
    """The cell's content in words, for an error message."""
    match cell:
        case Number():
            return f"the number {cell.text}"
        case Text():
            return f"the text {cell.text!r}"
        case Formula():
            return "a formula"
        case Unsupported():
            return cell.what


@dataclass(frozen=True)
class _Link:
    kind: str
    target: str
    external: bool


class Workbook:
    """The parts of the XLSX package this reads, each within the limits."""

    def __init__(self, content: bytes, limits: Limits) -> None:
        self._limits = limits
        try:
            self._zip = zipfile.ZipFile(BytesIO(content))
        except zipfile.BadZipFile as error:
            raise WorkbookError(f"the workbook is not a ZIP file: {error}") from None
        infos = self._zip.infolist()
        self._infos = {info.filename: info for info in infos}
        if len(self._infos) != len(infos):
            raise WorkbookError("the workbook has two parts with one name")
        unzipped = sum(info.file_size for info in infos)
        if unzipped > limits.unzipped_bytes:
            raise WorkbookError(f"the workbook unzips to {unzipped} bytes")
        self._name = self._linked("", "officeDocument")
        self._sheets = self._sheet_links()
        self._strings = self._shared_strings()

    @property
    def sheet_names(self) -> tuple[str, ...]:
        """In workbook order."""
        return tuple(self._sheets)

    def rows(self, sheet: str) -> Iterator[tuple[int, Row]]:
        """Each row of a sheet, in order, with its cells by column. Blank cells are left out."""
        link = self._sheets.get(sheet)
        if link is None:
            raise WorkbookError(f"the workbook has no sheet named {sheet!r}")
        part = self._target(self._name, link, "worksheet")
        previous = 0
        for element in _elements(self._part(part), part):
            if element.tag != f"{_MAIN}row":
                continue
            number = element.get("r", "")
            if not number.isascii() or not number.isdigit() or int(number) <= previous:
                raise WorkbookError(f"{sheet} has row {number!r} after row {previous}")
            previous = int(number)
            yield previous, self._cells(sheet, element, previous)
            element.clear()

    def _cells(self, sheet: str, row: ElementTree.Element, number: int) -> Row:
        cells: dict[str, Cell] = {}
        seen: set[str] = set()
        for element in row.findall(f"{_MAIN}c"):
            ref = element.get("r", "")
            match = _REF.fullmatch(ref)
            if match is None or int(match[2]) != number:
                raise WorkbookError(f"{sheet} row {number} has a cell named {ref!r}")
            if ref in seen:
                raise WorkbookError(f"{sheet} has two cells named {ref}")
            seen.add(ref)
            cell = self._cell(element, f"{sheet} {ref}")
            if cell is not None:
                cells[match[1]] = cell
        return cells

    def _cell(self, element: ElementTree.Element, where: str) -> Cell | None:
        kind = element.get("t", "n")
        value = element.find(f"{_MAIN}v")
        text = None if value is None else value.text or ""
        if element.find(f"{_MAIN}f") is not None:
            return Formula(where, _cached(where, kind, text))
        if kind == "inlineStr":
            return Unsupported(where, "an inline string")
        if text is None:
            return None
        if kind == "n":
            return Number(where, text)
        # Some writers, AMFI's TER export among them, store plain text as `str` with no formula.
        if kind == "str":
            return Text(where, text)
        if kind == "s":
            if not text.isascii() or not text.isdigit() or int(text) >= len(self._strings):
                raise WorkbookError(f"{where} points at shared string {text!r}, which is missing")
            return Text(where, self._strings[int(text)])
        return Unsupported(where, _other(kind, text))

    def _part(self, name: str) -> bytes:
        info = self._infos.get(name)
        if info is None:
            raise WorkbookError(f"the workbook has no part {name}")
        if info.file_size > self._limits.part_bytes:
            raise WorkbookError(f"{name} unzips to {info.file_size} bytes")
        if info.file_size > self._limits.ratio * max(info.compress_size, 1):
            raise WorkbookError(
                f"{name} unzips to {info.file_size} bytes from {info.compress_size}"
            )
        try:
            with self._zip.open(info) as part:
                # One byte past the size reaches the end, where zipfile checks the CRC.
                data = part.read(info.file_size + 1)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error) as e:
            raise WorkbookError(f"{name} cannot be unzipped: {e}") from None
        if len(data) != info.file_size:
            raise WorkbookError(f"{name} unzips to {len(data)} bytes, not {info.file_size}")
        declared = _ENCODING.match(data)
        if not data.startswith(b"<") or (declared and declared[1].lower() != b"utf-8"):
            raise WorkbookError(f"{name} is not UTF-8 XML")
        # No DTD, so no entities to expand. Excel writes no comments or CDATA either.
        if b"<!" in data:
            raise WorkbookError(f"{name} has a DOCTYPE, entity, comment or CDATA")
        return data

    def _links(self, source: str) -> dict[str, _Link]:
        folder, name = posixpath.split(source)
        part = posixpath.join(folder, "_rels", f"{name}.rels")
        links: dict[str, _Link] = {}
        for element in _elements(self._part(part), part):
            if element.tag != _RELATIONSHIP:
                continue
            key = element.get("Id", "")
            if key in links:
                raise WorkbookError(f"{part} has two relationships {key!r}")
            links[key] = _Link(
                kind=element.get("Type", "").rsplit("/", 1)[-1],
                target=element.get("Target", ""),
                external=element.get("TargetMode") == "External",
            )
        return links

    def _target(self, source: str, link: _Link, kind: str) -> str:
        """The part a relationship of `source` points at, which must be inside the package."""
        if link.kind != kind:
            raise WorkbookError(f"{source} links to {link.target!r} as {link.kind}, not {kind}")
        if link.external:
            raise WorkbookError(f"{source} links to {link.target!r}, outside the workbook")
        if link.target.startswith("/"):
            joined = link.target[1:]
        else:
            joined = posixpath.join(posixpath.dirname(source), link.target)
        name = posixpath.normpath(joined)
        if name in (".", "..") or name.startswith(("../", "/")):
            raise WorkbookError(f"{source} links to {link.target!r}, outside the workbook")
        return name

    def _linked(self, source: str, kind: str) -> str:
        """The one part `source` links to as `kind`."""
        found = [link for link in self._links(source).values() if link.kind == kind]
        if len(found) != 1:
            raise WorkbookError(f"{source or 'the package'} has {len(found)} {kind} links")
        return self._target(source, found[0], kind)

    def _sheet_links(self) -> dict[str, _Link]:
        links = self._links(self._name)
        sheets: dict[str, _Link] = {}
        last = None
        for last in _elements(self._part(self._name), self._name):
            if last.tag != f"{_MAIN}sheet":
                continue
            name, key = last.get("name", ""), last.get(_RELATIONSHIP_ID, "")
            if name in sheets:
                raise WorkbookError(f"the workbook has two sheets named {name!r}")
            if key not in links:
                raise WorkbookError(f"sheet {name!r} names no relationship")
            sheets[name] = links[key]
        # The root closes last.
        if last is None or last.tag != f"{_MAIN}workbook":
            raise WorkbookError(f"{self._name} is not a spreadsheet workbook")
        return sheets

    def _shared_strings(self) -> list[str]:
        if not any(link.kind == "sharedStrings" for link in self._links(self._name).values()):
            return []
        part = self._linked(self._name, "sharedStrings")
        strings: list[str] = []
        for element in _elements(self._part(part), part):
            if element.tag != f"{_MAIN}si":
                continue
            # Rich text keeps its <t> in runs. <rPh> runs are pronunciation guides, not text.
            plain = element.find(f"{_MAIN}t")
            if plain is not None:
                strings.append(plain.text or "")
            else:
                runs = element.iterfind(f"{_MAIN}r/{_MAIN}t")
                strings.append("".join(run.text or "" for run in runs))
            element.clear()
        return strings


def _cached(where: str, kind: str, text: str | None) -> Number | Text | Unsupported:
    if text is None:
        return Unsupported(where, "no cached result")
    if kind == "n":
        return Number(where, text)
    # Excel saves a formula's text result in the cell, not in the shared strings.
    if kind == "str":
        return Text(where, text)
    return Unsupported(where, _other(kind, text))


def _other(kind: str, text: str) -> str:
    return f"{_OTHER_TYPES.get(kind, f'a {kind!r} cell')} {text!r}"


def _elements(data: bytes, name: str) -> Iterator[ElementTree.Element]:
    """Each element of an XML part as it closes, parsed in chunks so a big sheet is never one
    tree. The caller clears what it has read.
    """
    parser: ElementTree.XMLPullParser[ElementTree.Element] = ElementTree.XMLPullParser(
        events=("end",)
    )
    try:
        for start in range(0, len(data), _CHUNK):
            parser.feed(data[start : start + _CHUNK])
            yield from _closed(parser.read_events())
        parser.close()
        yield from _closed(parser.read_events())
    except ElementTree.ParseError as error:
        raise WorkbookError(f"{name} is not well-formed XML: {error}") from None


def _closed(events: Iterable[tuple[object, ...]]) -> Iterator[ElementTree.Element]:
    for event in events:
        if isinstance(element := event[-1], ElementTree.Element):
            yield element
