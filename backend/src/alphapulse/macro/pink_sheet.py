"""The World Bank Pink Sheet: monthly commodity prices from the workbook the commodity markets
page links to.

Only this module knows the page, the workbook's layout and its quirks; `alphapulse.ooxml` reads
its cells. Callers get the downloaded file, then the date it says it was updated, dated
`Decimal` prices and each series' definition and credit.
"""

import calendar
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Context, Decimal
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx2

from alphapulse.macro import catalogue
from alphapulse.macro.catalogue import Commodity, SeriesSpec
from alphapulse.macro.http import Download, MacroResponseError
from alphapulse.macro.parse import MONTHS, MacroParseError, Point, SeriesNote
from alphapulse.ooxml import Cell, Limits, Number, Row, Text, Workbook, WorkbookError, shown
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
LIMITS = Limits(MAX_UNZIPPED_BYTES, MAX_PART_BYTES, MAX_RATIO)

PRICES = "Monthly Prices"
DESCRIPTION = "Description"
NOMINAL = "monthly prices in nominal US dollars"
HEADER_ROW, UNIT_ROW, FIRST_DATA_ROW = 5, 6, 7
# The workbook marks a missing month with an ellipsis or three dots, and its notes say two dots.
MISSING = frozenset({"…", "...", ".."})
# Excel keeps 15 significant digits, so the 16th and 17th that a cell such as
# 135.19999999999999 carries are binary noise, not data.
EXCEL_DIGITS = Context(prec=15, rounding=ROUND_HALF_EVEN)

_PERIOD = re.compile(r"([0-9]{4})M(0[1-9]|1[0-2])")
_UPDATED = re.compile(r"Updated on ([A-Z][a-z]+) ([0-9]{1,2}), ([0-9]{4})")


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
    try:
        workbook = Workbook(content, LIMITS)
        published_on, prices = _prices(workbook.rows(PRICES), commodities)
        notes = _notes(workbook.rows(DESCRIPTION), commodities)
    except WorkbookError as error:
        raise MacroParseError(str(error)) from None
    return PinkSheet(
        published_on,
        [
            CommodityPrices(catalogue.pink_sheet_series(item), prices[item], notes[item])
            for item in commodities
        ],
    )


def _text(cell: Cell | None, where: str) -> str:
    if cell is None:
        raise MacroParseError(f"{where} is empty, not text")
    if not isinstance(cell, Text):
        raise MacroParseError(f"{cell.where} holds {shown(cell)}, not text")
    return cell.text


def _header(text: str) -> str:
    """A header without its spaces and the `**` that means "see changes in recent issues"."""
    name = text.strip()
    return name.removesuffix("**").rstrip()


def _layout(
    head: Mapping[int, Row], commodities: Sequence[Commodity]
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
            if column != "A" and isinstance(cell, Text) and _header(cell.text) == item.header
        ]
        if len(found) != 1:
            raise MacroParseError(
                f"{PRICES} row {HEADER_ROW} has {len(found)} columns named {item.header!r}"
            )
        (column,) = found
        unit = units.get(column)
        if not isinstance(unit, Text) or unit.text != item.unit_label:
            found_unit = shown(unit) if unit else "nothing"
            raise MacroParseError(
                f"{PRICES} {column}{UNIT_ROW} gives {item.header!r} {found_unit}, not the unit "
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


def _month(cell: Cell) -> date:
    match = _PERIOD.fullmatch(cell.text) if isinstance(cell, Text) else None
    if match is None:
        raise MacroParseError(f"{cell.where} holds {shown(cell)}, not a month such as 2026M10")
    return date(int(match[1]), int(match[2]), 1)


def _next_month(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def _price(cell: Cell | None) -> Decimal | None:
    if cell is None or (isinstance(cell, Text) and cell.text in MISSING):
        return None
    if isinstance(cell, Number) and (value := cell.value) is not None:
        return EXCEL_DIGITS.plus(value)
    raise MacroParseError(f"{cell.where} holds {shown(cell)}, not a price or a missing marker")


def _prices(
    rows: Iterator[tuple[int, Row]], commodities: Sequence[Commodity]
) -> tuple[date, dict[Commodity, list[Point]]]:
    """Reads every month in column A, from row 7, one row a month with no gap. Prices before
    PINK_SHEET_FIRST_MONTH and columns no commodity uses are never read.
    """
    head: dict[int, Row] = {}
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
                f"{period.where} holds a month, but the months run from row {FIRST_DATA_ROW} "
                f"with no gap and ended before row {number}"
            )
        this_month = _month(period)
        if month is not None and this_month != _next_month(month):
            raise MacroParseError(
                f"{period.where} is {this_month.year:04}M{this_month.month:02}, "
                f"not the month after {month:%b %Y}"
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
    rows: Iterator[tuple[int, Row]], commodities: Sequence[Commodity]
) -> dict[Commodity, SeriesNote]:
    """Each commodity's definition (column B) and data providers (the `Sources` column)."""
    sources_column: str | None = None
    found: dict[Commodity, list[tuple[Text, Cell | None]]] = {item: [] for item in commodities}
    for number, cells in rows:
        if number == 2:
            if _text(cells.get("A"), f"{DESCRIPTION} A2") != "Series Description":
                raise MacroParseError(f"{DESCRIPTION} A2 is not 'Series Description'")
            named = [
                column
                for column, cell in cells.items()
                if isinstance(cell, Text) and cell.text.strip() == "Sources"
            ]
            if len(named) != 1:
                raise MacroParseError(f"{DESCRIPTION} row 2 has {len(named)} Sources columns")
            (sources_column,) = named
        if number <= 2 or sources_column is None:
            continue
        definition = cells.get("B")
        if not isinstance(definition, Text):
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
        providers = _text(sources, f"{DESCRIPTION} {sources_column} for {definition.where}").strip()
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
