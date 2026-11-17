"""Parses AMFI's semicolon files: the daily `NAVAll.txt` and the NAV history download.

Pure: bytes in, typed rows and problems out. A bad row becomes a `Problem` with its line number
and the row is dropped or cleaned, never raised. Only a header we do not know raises, because
then every column could be misread.

Layout, as observed in docs/spikes/amfi/findings.md: a header, then category lines such as
`Open Ended Schemes(Debt Scheme - Liquid Fund)`, AMC lines such as `Axis Mutual Fund`, data
rows with 7 semicolons, and separator lines that are a single space or empty. A row's category
and AMC are the last ones above it.
"""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from alphapulse.models.enums import SchemePlan


@dataclass(frozen=True)
class Columns:
    """Where each field sits in a data row."""

    scheme_code: int
    isin_payout_or_growth: int
    isin_reinvestment: int
    name: int
    plan: int
    option: int
    nav: int
    nav_date: int


@dataclass(frozen=True)
class Layout:
    name: str
    header: tuple[str, ...]
    columns: Columns


NAVALL = Layout(
    "NAVAll.txt",
    (
        "Scheme Code",
        "ISIN Div Payout/ ISIN Growth",
        "ISIN Div Reinvestment",
        "Scheme Name",
        "Plan",
        "Option",
        "Net Asset Value",
        "Date",
    ),
    Columns(0, 1, 2, 3, 4, 5, 6, 7),
)

HISTORY = Layout(
    "NAV history",
    (
        "Scheme Code",
        "NAV Name",
        "Plan",
        "Option",
        "ISIN Div Payout/ISIN Growth",
        "ISIN Div Reinvestment",
        "Net Asset Value",
        "Date",
    ),
    Columns(0, 4, 5, 1, 2, 3, 6, 7),
)


class HeaderMismatchError(ValueError):
    def __init__(self, layout: Layout, found: str) -> None:
        super().__init__(
            f"{layout.name} header changed: expected {';'.join(layout.header)!r}, "
            f"found {found[:300]!r}. Nothing was ingested; update the layout in amfi/parse.py."
        )


class ProblemKind(StrEnum):
    # The row is dropped.
    MALFORMED_ROW = "malformed_row"
    BAD_SCHEME_CODE = "bad_scheme_code"
    BAD_DATE = "bad_date"
    NO_AMC = "no_amc"
    DUPLICATE_ROW = "duplicate_row"
    BAD_ENCODING = "bad_encoding"
    # The row is kept and the field is cleaned.
    ZERO_NAV = "zero_nav"
    NAV_NOT_NUMERIC = "nav_not_numeric"
    INVALID_ISIN = "invalid_isin"
    UNKNOWN_PLAN = "unknown_plan"

    @property
    def drops_row(self) -> bool:
        return self in _DROPS_ROW


_DROPS_ROW = frozenset(
    {
        ProblemKind.MALFORMED_ROW,
        ProblemKind.BAD_SCHEME_CODE,
        ProblemKind.BAD_DATE,
        ProblemKind.NO_AMC,
        ProblemKind.DUPLICATE_ROW,
        ProblemKind.BAD_ENCODING,
    }
)


@dataclass(frozen=True)
class Problem:
    line: int
    kind: ProblemKind
    # The offending field, or the whole line when the row is dropped.
    text: str


@dataclass(frozen=True)
class SchemeFacts:
    """What AMFI says about a scheme. Field names match the `scheme` table."""

    amfi_code: int
    name: str
    plan: SchemePlan | None
    option: str | None
    isin_payout_or_growth: str | None
    isin_reinvestment: str | None
    amc: str
    category: str | None


@dataclass(frozen=True)
class NavRow:
    line: int
    scheme: SchemeFacts
    nav_date: date
    # None when AMFI sent a zero or a non-number, which it uses for "no NAV".
    nav: Decimal | None


@dataclass(frozen=True)
class ParsedFile:
    layout: Layout
    rows: tuple[NavRow, ...]
    problems: tuple[Problem, ...]

    def problem_counts(self) -> dict[str, int]:
        return dict(sorted(Counter(problem.kind.value for problem in self.problems).items()))


_ISIN = re.compile(r"IN[A-Z0-9]{10}")
_NO_ISIN = frozenset({"", "-"})
_CATEGORY = re.compile(r"(?:Open Ended|Close Ended|Interval Fund) Schemes\s*\((.*)\)")
_NAV = re.compile(r"\d+(?:\.\d+)?")
_DATE = re.compile(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})")
_MONTHS = {
    name: number
    for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}
_PLANS = {"direct plan": SchemePlan.DIRECT, "regular plan": SchemePlan.REGULAR}


def _squash(text: str) -> str:
    """AMFI pads some names with runs of spaces (`Bandhan Gilt    Fund`)."""
    return " ".join(text.split())


def _parse_date(text: str) -> date | None:
    match = _DATE.fullmatch(text)
    if not match or match[2].lower() not in _MONTHS:
        return None
    try:
        return date(int(match[3]), _MONTHS[match[2].lower()], int(match[1]))
    except ValueError:
        return None


class _Parser:
    def __init__(self, layout: Layout) -> None:
        self.layout = layout
        self.rows: list[NavRow] = []
        self.problems: list[Problem] = []
        self.category: str | None = None
        self.amc: str | None = None
        self.seen: set[tuple[int, date]] = set()

    def problem(self, line: int, kind: ProblemKind, text: str) -> None:
        self.problems.append(Problem(line, kind, text[:300]))

    def structure(self, text: str) -> None:
        if category := _CATEGORY.fullmatch(text):
            self.category = _squash(category[1])
            self.amc = None
        else:
            self.amc = _squash(text)

    def isin(self, line: int, text: str) -> str | None:
        if text in _NO_ISIN:
            return None
        if _ISIN.fullmatch(text):
            return text
        self.problem(line, ProblemKind.INVALID_ISIN, text)
        return None

    def nav(self, line: int, text: str) -> Decimal | None:
        if not _NAV.fullmatch(text):
            self.problem(line, ProblemKind.NAV_NOT_NUMERIC, text)
            return None
        value = Decimal(text)
        if value == 0:
            self.problem(line, ProblemKind.ZERO_NAV, text)
            return None
        return value

    def plan(self, line: int, text: str) -> SchemePlan | None:
        if not text:
            return None
        plan = _PLANS.get(text.lower())
        if plan is None:
            self.problem(line, ProblemKind.UNKNOWN_PLAN, text)
        return plan

    def row(self, line: int, text: str) -> None:
        fields = [field.strip() for field in text.split(";")]
        if len(fields) != len(self.layout.header):
            self.problem(line, ProblemKind.MALFORMED_ROW, text)
            return
        at = self.layout.columns
        code = fields[at.scheme_code]
        if not code.isdigit() or int(code) == 0:
            self.problem(line, ProblemKind.BAD_SCHEME_CODE, text)
            return
        nav_date = _parse_date(fields[at.nav_date])
        if nav_date is None:
            self.problem(line, ProblemKind.BAD_DATE, text)
            return
        if self.amc is None:
            self.problem(line, ProblemKind.NO_AMC, text)
            return
        key = (int(code), nav_date)
        if key in self.seen:
            self.problem(line, ProblemKind.DUPLICATE_ROW, text)
            return
        self.seen.add(key)
        scheme = SchemeFacts(
            amfi_code=int(code),
            name=_squash(fields[at.name]),
            plan=self.plan(line, fields[at.plan]),
            option=fields[at.option] or None,
            isin_payout_or_growth=self.isin(line, fields[at.isin_payout_or_growth]),
            isin_reinvestment=self.isin(line, fields[at.isin_reinvestment]),
            amc=self.amc,
            category=self.category,
        )
        self.rows.append(NavRow(line, scheme, nav_date, self.nav(line, fields[at.nav])))


def parse(content: bytes, layout: Layout) -> ParsedFile:
    """Parse one AMFI file. Raises `HeaderMismatchError` only when the header is not `layout`'s."""
    parser = _Parser(layout)
    header_seen = False
    for number, raw in enumerate(content.removeprefix(b"\xef\xbb\xbf").split(b"\n"), start=1):
        try:
            text = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            parser.problem(number, ProblemKind.BAD_ENCODING, raw.decode("utf-8", "replace"))
            continue
        if not text:
            continue
        if not header_seen:
            if tuple(field.strip() for field in text.split(";")) != layout.header:
                raise HeaderMismatchError(layout, text)
            header_seen = True
        elif ";" in text:
            parser.row(number, text)
        else:
            parser.structure(text)
    if not header_seen:
        raise HeaderMismatchError(layout, "an empty file")
    return ParsedFile(layout, tuple(parser.rows), tuple(parser.problems))
