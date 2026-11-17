"""The World Bank Pink Sheet: monthly commodity prices from the workbook the commodity markets
page links to.

Only this module knows the page, the workbook's ZIP and XML layout and its quirks. Callers get
the downloaded file, then the date it says it was updated, dated `Decimal` prices and each
series' definition and credit.
"""

import calendar
import posixpath
import re
import zipfile
import zlib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Context, Decimal
from enum import Enum, auto
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx2

from alphapulse.macro import catalogue
from alphapulse.macro.catalogue import Commodity, SeriesSpec
from alphapulse.macro.http import Download, MacroResponseError
from alphapulse.macro.parse import MONTHS, MacroParseError, Point, SeriesNote
from alphapulse.raw_store import XLSX_MEDIA_TYPE

PAGE_URL = "https://www.worldbank.org/en/research/commodity-markets"
# The page links the monthly workbook beside the annual one and the PDFs, under a folder id that
# changes, so the link is found by host and file name.
WORKBOOK_HOST = "thedocs.worldbank.org"
WORKBOOK_NAME = "/CMO-Historical-Data-Monthly.xlsx"
# Sizes on 18 Nov 2026: the page 56,230 bytes and the workbook 587,760, each sent gzipped with
# no Content-Length, so the caps count bytes as they arrive.
MAX_PAGE_BYTES = 2 * 2**20
MAX_WORKBOOK_BYTES = 8 * 2**20

# Sizes on 18 Nov 2026: every part 3,558,583 bytes unzipped, the largest one read (Monthly
# Prices) 2,378,539, and no part more than 17.8 times its compressed size.
MAX_UNZIPPED_BYTES = 64 * 2**20
MAX_PART_BYTES = 32 * 2**20
MAX_RATIO = 100

PRICES = "Monthly Prices"
DESCRIPTION = "Description"
NOMINAL = "monthly prices in nominal US dollars"
HEADER_ROW, UNIT_ROW, FIRST_DATA_ROW = 5, 6, 7
# The workbook marks a missing month with an ellipsis or three dots, and its notes say two dots.
MISSING = frozenset({"…", "...", ".."})
# Excel keeps 15 significant digits, so the 16th and 17th that a cell such as
# 135.19999999999999 carries are binary noise, not data.
EXCEL_DIGITS = Context(prec=15, rounding=ROUND_HALF_EVEN)

_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_RELATIONSHIP = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
_RELATIONSHIP_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_CHUNK = 64 * 2**10
_ENCODING = re.compile(rb"""<\?xml[^>]*\bencoding=["']([^"']*)["']""")
_REF = re.compile(r"([A-Z]{1,3})([1-9][0-9]*)")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?")
_PERIOD = re.compile(r"([0-9]{4})M(0[1-9]|1[0-2])")
_UPDATED = re.compile(r"Updated on ([A-Z][a-z]+) ([0-9]{1,2}), ([0-9]{4})")
_OTHER_TYPES = {"e": "the error", "b": "the boolean", "str": "the formula result", "d": "the date"}


@dataclass(frozen=True)
class CommodityPrices:
    spec: SeriesSpec
    # From PINK_SHEET_FIRST_MONTH, oldest first. A month the workbook marks missing has no point.
    points: list[Point]
    note: SeriesNote


@dataclass(frozen=True)
class PinkSheet:
    # The workbook's own "Updated on" date. It has no time or zone, and it is when the file was
    # published, not when any one price was first released.
    published_on: date
    commodities: list[CommodityPrices]


def download(client: httpx2.Client) -> Download:
    """The monthly workbook the commodity markets page links to. Reads the page's links, never
    its tables, and follows no redirect.

    Raises MacroResponseError for a refused request, another content type, a body over its cap,
    or a page without exactly one link to the monthly workbook.
    """
    page = _get(client, PAGE_URL, "text/html", MAX_PAGE_BYTES)
    workbook = _get(client, _workbook_link(page.content), XLSX_MEDIA_TYPE, MAX_WORKBOOK_BYTES)
    if not workbook.content.startswith(b"PK\x03\x04"):
        raise MacroResponseError(f"{workbook.url} sent a workbook that is not a ZIP file")
    return workbook


def _get(client: httpx2.Client, url: str, media_type: str, limit: int) -> Download:
    with client.stream("GET", url, follow_redirects=False) as response:
        if response.status_code != 200:
            raise MacroResponseError(f"{url} answered HTTP {response.status_code}")
        content_type = response.headers.get("Content-Type", "")
        if content_type.split(";", 1)[0].strip().lower() != media_type:
            raise MacroResponseError(
                f"{url} sent {content_type or 'no content type'}, not {media_type}"
            )
        body = bytearray()
        for chunk in response.iter_bytes():
            body += chunk
            if len(body) > limit or response.num_bytes_downloaded > limit:
                raise MacroResponseError(f"{url} sent more than {limit} bytes")
    return Download(url=url, content=bytes(body), content_type=content_type)


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.hrefs.extend(value for name, value in attrs if name == "href" and value)


def _workbook_link(page: bytes) -> str:
    anchors = _Anchors()
    anchors.feed(page.decode("utf-8", errors="replace"))
    anchors.close()
    found: set[str] = set()
    for href in anchors.hrefs:
        link = urlsplit(urljoin(PAGE_URL, href.strip()))
        if (link.scheme, link.netloc) == ("https", WORKBOOK_HOST) and link.path.endswith(
            WORKBOOK_NAME
        ):
            found.add(urlunsplit(link._replace(fragment="")))
    if len(found) != 1:
        raise MacroResponseError(
            f"{PAGE_URL} links to {len(found)} monthly workbooks, not one: {sorted(found)}"
        )
    return found.pop()


def read(content: bytes, commodities: Sequence[Commodity]) -> PinkSheet:
    """The workbook's date, and each commodity's prices and note. Pure.

    Raises MacroParseError, naming the place, for anything outside the layout this knows.
    """
    workbook = _Workbook(content)
    published_on, prices = _prices(workbook.rows(PRICES), commodities)
    notes = _notes(workbook.rows(DESCRIPTION), commodities)
    return PinkSheet(
        published_on,
        [
            CommodityPrices(catalogue.pink_sheet_series(item), prices[item], notes[item])
            for item in commodities
        ],
    )


class _Kind(Enum):
    NUMBER = auto()
    TEXT = auto()
    OTHER = auto()


@dataclass(frozen=True)
class _Cell:
    ref: str
    kind: _Kind
    # A number's text, the string, or what an OTHER cell holds.
    text: str

    def shown(self) -> str:
        match self.kind:
            case _Kind.NUMBER:
                return f"the number {self.text}"
            case _Kind.TEXT:
                return f"the text {self.text!r}"
            case _Kind.OTHER:
                return self.text


type _Row = Mapping[str, _Cell]


@dataclass(frozen=True)
class _Link:
    kind: str
    target: str
    external: bool


class _Workbook:
    """The parts of the XLSX package this reads, each within the size bounds."""

    def __init__(self, content: bytes) -> None:
        try:
            self._zip = zipfile.ZipFile(BytesIO(content))
        except zipfile.BadZipFile as error:
            raise MacroParseError(f"the workbook is not a ZIP file: {error}") from None
        infos = self._zip.infolist()
        self._infos = {info.filename: info for info in infos}
        if len(self._infos) != len(infos):
            raise MacroParseError("the workbook has two parts with one name")
        unzipped = sum(info.file_size for info in infos)
        if unzipped > MAX_UNZIPPED_BYTES:
            raise MacroParseError(f"the workbook unzips to {unzipped} bytes")
        self._name = self._linked("", "officeDocument")
        self._sheets = self._sheet_links()
        self._strings = self._shared_strings()

    def rows(self, sheet: str) -> Iterator[tuple[int, _Row]]:
        """Each row of a sheet, in order, with its cells by column. Blank cells are left out."""
        link = self._sheets.get(sheet)
        if link is None:
            raise MacroParseError(f"the workbook has no sheet named {sheet!r}")
        part = self._target(self._name, link, "worksheet")
        previous = 0
        for element in _elements(self._part(part), part):
            if element.tag != f"{_MAIN}row":
                continue
            number = element.get("r", "")
            if not number.isascii() or not number.isdigit() or int(number) <= previous:
                raise MacroParseError(f"{sheet} has row {number!r} after row {previous}")
            previous = int(number)
            yield previous, self._cells(sheet, element, previous)
            element.clear()

    def _cells(self, sheet: str, row: ElementTree.Element, number: int) -> _Row:
        cells: dict[str, _Cell] = {}
        seen: set[str] = set()
        for element in row.findall(f"{_MAIN}c"):
            ref = element.get("r", "")
            match = _REF.fullmatch(ref)
            if match is None or int(match[2]) != number:
                raise MacroParseError(f"{sheet} row {number} has a cell named {ref!r}")
            if ref in seen:
                raise MacroParseError(f"{sheet} has two cells named {ref}")
            seen.add(ref)
            cell = self._cell(element, f"{sheet} {ref}")
            if cell is not None:
                cells[match[1]] = cell
        return cells

    def _cell(self, element: ElementTree.Element, ref: str) -> _Cell | None:
        kind = element.get("t", "n")
        if element.find(f"{_MAIN}f") is not None:
            return _Cell(ref, _Kind.OTHER, "a formula")
        if kind == "inlineStr":
            return _Cell(ref, _Kind.OTHER, "an inline string")
        value = element.find(f"{_MAIN}v")
        if value is None:
            return None
        text = value.text or ""
        if kind == "n":
            return _Cell(ref, _Kind.NUMBER, text)
        if kind == "s":
            if not text.isascii() or not text.isdigit() or int(text) >= len(self._strings):
                raise MacroParseError(f"{ref} points at shared string {text!r}, which is missing")
            return _Cell(ref, _Kind.TEXT, self._strings[int(text)])
        return _Cell(ref, _Kind.OTHER, f"{_OTHER_TYPES.get(kind, f'a {kind!r} cell')} {text!r}")

    def _part(self, name: str) -> bytes:
        info = self._infos.get(name)
        if info is None:
            raise MacroParseError(f"the workbook has no part {name}")
        if info.file_size > MAX_PART_BYTES:
            raise MacroParseError(f"{name} unzips to {info.file_size} bytes")
        if info.file_size > MAX_RATIO * max(info.compress_size, 1):
            raise MacroParseError(
                f"{name} unzips to {info.file_size} bytes from {info.compress_size}"
            )
        try:
            with self._zip.open(info) as part:
                # One byte past the size reaches the end, where zipfile checks the CRC.
                data = part.read(info.file_size + 1)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error) as e:
            raise MacroParseError(f"{name} cannot be unzipped: {e}") from None
        if len(data) != info.file_size:
            raise MacroParseError(f"{name} unzips to {len(data)} bytes, not {info.file_size}")
        declared = _ENCODING.match(data)
        if not data.startswith(b"<") or (declared and declared[1].lower() != b"utf-8"):
            raise MacroParseError(f"{name} is not UTF-8 XML")
        # No DTD, so no entities to expand. Excel writes no comments or CDATA either.
        if b"<!" in data:
            raise MacroParseError(f"{name} has a DOCTYPE, entity, comment or CDATA")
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
                raise MacroParseError(f"{part} has two relationships {key!r}")
            links[key] = _Link(
                kind=element.get("Type", "").rsplit("/", 1)[-1],
                target=element.get("Target", ""),
                external=element.get("TargetMode") == "External",
            )
        return links

    def _target(self, source: str, link: _Link, kind: str) -> str:
        """The part a relationship of `source` points at, which must be inside the package."""
        if link.kind != kind:
            raise MacroParseError(f"{source} links to {link.target!r} as {link.kind}, not {kind}")
        if link.external:
            raise MacroParseError(f"{source} links to {link.target!r}, outside the workbook")
        if link.target.startswith("/"):
            joined = link.target[1:]
        else:
            joined = posixpath.join(posixpath.dirname(source), link.target)
        name = posixpath.normpath(joined)
        if name in (".", "..") or name.startswith(("../", "/")):
            raise MacroParseError(f"{source} links to {link.target!r}, outside the workbook")
        return name

    def _linked(self, source: str, kind: str) -> str:
        """The one part `source` links to as `kind`."""
        found = [link for link in self._links(source).values() if link.kind == kind]
        if len(found) != 1:
            raise MacroParseError(f"{source or 'the package'} has {len(found)} {kind} links")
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
                raise MacroParseError(f"the workbook has two sheets named {name!r}")
            if key not in links:
                raise MacroParseError(f"sheet {name!r} names no relationship")
            sheets[name] = links[key]
        # The root closes last.
        if last is None or last.tag != f"{_MAIN}workbook":
            raise MacroParseError(f"{self._name} is not a spreadsheet workbook")
        return sheets

    def _shared_strings(self) -> list[str]:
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
        raise MacroParseError(f"{name} is not well-formed XML: {error}") from None


def _closed(events: Iterable[tuple[object, ...]]) -> Iterator[ElementTree.Element]:
    for event in events:
        if isinstance(element := event[-1], ElementTree.Element):
            yield element


def _text(cell: _Cell | None, where: str) -> str:
    if cell is None:
        raise MacroParseError(f"{where} is empty, not text")
    if cell.kind is not _Kind.TEXT:
        raise MacroParseError(f"{cell.ref} holds {cell.shown()}, not text")
    return cell.text


def _header(text: str) -> str:
    """A header without its spaces and the `**` that means "see changes in recent issues"."""
    name = text.strip()
    return name.removesuffix("**").rstrip()


def _layout(
    head: Mapping[int, _Row], commodities: Sequence[Commodity]
) -> tuple[date, dict[Commodity, str]]:
    """The date the workbook was updated and each commodity's column, from rows 1 to 6."""
    title = _text(head.get(2, {}).get("A"), f"{PRICES} A2")
    if not title.startswith(NOMINAL):
        raise MacroParseError(f"{PRICES} A2 says {title!r}, not {NOMINAL}")
    published_on = _published_on(_text(head.get(4, {}).get("A"), f"{PRICES} A4"))
    headers, units = head.get(HEADER_ROW, {}), head.get(UNIT_ROW, {})
    columns: dict[Commodity, str] = {}
    for item in commodities:
        found = [
            column
            for column, cell in headers.items()
            if column != "A" and cell.kind is _Kind.TEXT and _header(cell.text) == item.header
        ]
        if len(found) != 1:
            raise MacroParseError(
                f"{PRICES} row {HEADER_ROW} has {len(found)} columns named {item.header!r}"
            )
        (column,) = found
        unit = units.get(column)
        if unit is None or unit.kind is not _Kind.TEXT or unit.text != item.unit_label:
            shown = unit.shown() if unit else "nothing"
            raise MacroParseError(
                f"{PRICES} {column}{UNIT_ROW} gives {item.header!r} {shown}, not the unit "
                f"{item.unit_label!r}"
            )
        columns[item] = column
    return published_on, columns


def _published_on(updated: str) -> date:
    match = _UPDATED.fullmatch(updated)
    if match and match[1] in MONTHS:
        year, month, day = int(match[3]), MONTHS[match[1]], int(match[2])
        if 1 <= day <= calendar.monthrange(year, month)[1]:
            return date(year, month, day)
    raise MacroParseError(f"{PRICES} A4 says {updated!r}, not Updated on <Month> <day>, <year>")


def _month(cell: _Cell) -> date:
    match = _PERIOD.fullmatch(cell.text) if cell.kind is _Kind.TEXT else None
    if match is None:
        raise MacroParseError(f"{cell.ref} holds {cell.shown()}, not a month such as 2026M10")
    return date(int(match[1]), int(match[2]), 1)


def _next_month(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def _price(cell: _Cell | None) -> Decimal | None:
    if cell is None or (cell.kind is _Kind.TEXT and cell.text in MISSING):
        return None
    if cell.kind is _Kind.NUMBER and _NUMBER.fullmatch(cell.text):
        return EXCEL_DIGITS.plus(Decimal(cell.text))
    raise MacroParseError(f"{cell.ref} holds {cell.shown()}, not a price or a missing marker")


def _prices(
    rows: Iterator[tuple[int, _Row]], commodities: Sequence[Commodity]
) -> tuple[date, dict[Commodity, list[Point]]]:
    """Reads every month in column A, from row 7, one row a month with no gap. Prices before
    PINK_SHEET_FIRST_MONTH and columns no commodity uses are never read.
    """
    head: dict[int, _Row] = {}
    layout: tuple[date, dict[Commodity, str]] | None = None
    points: dict[Commodity, list[Point]] = {item: [] for item in commodities}
    month: date | None = None
    next_row = FIRST_DATA_ROW
    ended = False
    for number, cells in rows:
        if number < FIRST_DATA_ROW:
            head[number] = cells
            continue
        if layout is None:
            layout = _layout(head, commodities)
        chosen = {item: cells.get(column) for item, column in layout[1].items()}
        period = cells.get("A")
        if period is None:
            if any(cell is not None for cell in chosen.values()):
                raise MacroParseError(f"{PRICES} row {number} has prices but no month")
            ended = True
            continue
        if ended or number != next_row:
            raise MacroParseError(
                f"{period.ref} holds a month, but the months run from row {FIRST_DATA_ROW} "
                f"with no gap and ended before row {number}"
            )
        this_month = _month(period)
        if month is not None and this_month != _next_month(month):
            raise MacroParseError(
                f"{period.ref} is {period.text}, not the month after {month:%b %Y}"
            )
        month, next_row = this_month, number + 1
        if month < catalogue.PINK_SHEET_FIRST_MONTH:
            continue
        for item, cell in chosen.items():
            value = _price(cell)
            if value is not None:
                points[item].append(Point(month, value))
    published_on, _ = layout or _layout(head, commodities)
    for item, found in points.items():
        if not found:
            raise MacroParseError(
                f"{PRICES} has no price for {item.header!r} from "
                f"{catalogue.PINK_SHEET_FIRST_MONTH:%b %Y}"
            )
    return published_on, points


def _notes(
    rows: Iterator[tuple[int, _Row]], commodities: Sequence[Commodity]
) -> dict[Commodity, SeriesNote]:
    """Each commodity's definition (column B) and data providers (the `Sources` column)."""
    sources_column: str | None = None
    found: dict[Commodity, list[tuple[_Cell, _Cell | None]]] = {item: [] for item in commodities}
    for number, cells in rows:
        if number == 2:
            if _text(cells.get("A"), f"{DESCRIPTION} A2") != "Series Description":
                raise MacroParseError(f"{DESCRIPTION} A2 is not 'Series Description'")
            named = [
                column
                for column, cell in cells.items()
                if cell.kind is _Kind.TEXT and cell.text.strip() == "Sources"
            ]
            if len(named) != 1:
                raise MacroParseError(f"{DESCRIPTION} row 2 has {len(named)} Sources columns")
            (sources_column,) = named
        if number <= 2 or sources_column is None:
            continue
        definition = cells.get("B")
        if definition is None or definition.kind is not _Kind.TEXT:
            continue
        for item in commodities:
            if definition.text.startswith(item.definition_starts):
                found[item].append((definition, cells.get(sources_column)))
    if sources_column is None:
        raise MacroParseError(f"{DESCRIPTION} has no row 2 naming its columns")
    notes: dict[Commodity, SeriesNote] = {}
    for item, matches in found.items():
        if len(matches) != 1:
            raise MacroParseError(
                f"{DESCRIPTION} has {len(matches)} definitions starting {item.definition_starts!r}"
            )
        ((definition, sources),) = matches
        providers = _text(sources, f"{DESCRIPTION} {sources_column} for {definition.ref}").strip()
        notes[item] = SeriesNote(definition.text.strip(), _credit(providers))
    return notes


def _credit(providers: str) -> str:
    """The credit line in the form the dataset terms ask for, the licence the catalogue lists
    and what AlphaPulse changed.
    """
    return "\n".join(
        (
            f"The World Bank: {catalogue.PINK_SHEET_DATASET}: {providers}",
            "The World Bank data catalogue lists this dataset under "
            f"{catalogue.PINK_SHEET_LICENCE}: {catalogue.PINK_SHEET_CATALOGUE_URL}",
            catalogue.PINK_SHEET_CHANGES,
        )
    )
