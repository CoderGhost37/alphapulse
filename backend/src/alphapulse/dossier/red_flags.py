"""Red flags on one company, each a rule in words with the numbers that decided it.

Upstox sends no receivables, inventory or pledge figures, so two rules stand in for rising
receivables or inventory days, and the rest of the plan's list is named with what it needs. The
thresholds are the constants below; they are not settings yet.
"""

import decimal
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from alphapulse.clock import IST
from alphapulse.companies import metrics
from alphapulse.companies.eps_basis import month_text
from alphapulse.companies.metrics import Missing, Statements
from alphapulse.models import AuditorConcern
from alphapulse.models.enums import FundamentalLine, Statement

# Upstox sends the latest 4 shareholding patterns.
PROMOTER_PATTERNS = 4
PROMOTER_FALL_POINTS = Decimal(1)
WORKING_CAPITAL_SHARE = Decimal(20)
WORKING_CAPITAL_YEARS = 2
CURRENT_ASSETS_GAP_POINTS = Decimal(10)
CURRENT_ASSETS_YEARS = 2
_PRECISION = 60
_PLACES = Decimal("0.01")


class FlagStatus(StrEnum):
    RAISED = "raised"
    CLEAR = "clear"
    # The rule applies, but the data it reads is missing.
    NO_DATA = "no_data"
    NOT_APPLICABLE = "not_applicable"
    NOT_BUILT = "not_built"


@dataclass(frozen=True)
class Reading:
    status: FlagStatus
    detail: str


@dataclass(frozen=True)
class FlagInputs:
    company: metrics.Company
    financial: bool
    concern: AuditorConcern | None


@dataclass(frozen=True)
class FlagRule:
    id: str
    label: str
    rule: str
    # The usual measure this one stands in for, or None.
    stand_in: str | None
    # None for a flag not built, whose `rule` says what it needs.
    check: Callable[[FlagInputs], Reading] | None
    non_financial_only: bool = False


@dataclass(frozen=True)
class Flag:
    rule: FlagRule
    reading: Reading


def _text(value: Decimal) -> str:
    with decimal.localcontext(prec=_PRECISION):
        return f"{value.quantize(_PLACES, rounding=decimal.ROUND_HALF_EVEN):,f}"


def _crore(value: Decimal) -> str:
    return f"₹{_text(value)} crore"


def _signed(value: Decimal) -> str:
    return f"{'+' if value > 0 else ''}{_text(value)}"


def _promoters(inputs: FlagInputs) -> Reading:
    holding = inputs.company.holding
    if isinstance(holding, Missing):
        return Reading(FlagStatus.NO_DATA, f"No promoter holding to compare: {holding.reason}.")
    months = sorted(holding.promoters, reverse=True)[:PROMOTER_PATTERNS]
    if len(months) < 2:
        return Reading(
            FlagStatus.NO_DATA,
            f"Only one shareholding pattern is stored ({month_text(months[0])}).",
        )
    newest, oldest = months[0], months[-1]
    change = holding.promoters[newest] - holding.promoters[oldest]
    detail = (
        f"Promoters held {_text(holding.promoters[oldest])}% in {month_text(oldest)} and "
        f"{_text(holding.promoters[newest])}% in {month_text(newest)}, a change of "
        f"{_signed(change)} percentage points over {len(months)} patterns."
    )
    raised = change <= -PROMOTER_FALL_POINTS
    return Reading(FlagStatus.RAISED if raised else FlagStatus.CLEAR, detail)


class _NoDataError(Exception):
    pass


def _line(books: Statements, statement: Statement, line: FundamentalLine, month: date) -> Decimal:
    found = books.lines.get((statement, month, line))
    if found is None:
        raise _NoDataError(f"no {line.value.replace('_', ' ')} for {month_text(month)}")
    return found


def _with_books(check: Callable[[Statements], Reading]) -> Callable[[FlagInputs], Reading]:
    def read(inputs: FlagInputs) -> Reading:
        books = inputs.company.statements
        if isinstance(books, Missing):
            return Reading(FlagStatus.NO_DATA, f"No statements to read: {books.reason}.")
        try:
            with decimal.localcontext(prec=_PRECISION):
                return check(books)
        except _NoDataError as error:
            return Reading(FlagStatus.NO_DATA, f"Cannot judge: {error}.")

    return read


def _working_capital(books: Statements) -> Reading:
    years = []
    for back in range(WORKING_CAPITAL_YEARS):
        month = books.year_back(back)
        change = _line(books, Statement.CASH_FLOW, FundamentalLine.CHANGE_IN_WC, month)
        income = _line(books, Statement.CASH_FLOW, FundamentalLine.INCOME_BEFORE_WC_CHANGES, month)
        if income <= 0:
            raise _NoDataError(
                f"income before working capital changes is not positive in {month_text(month)}"
            )
        years.append((month, change, income, -change * 100 / income))
    detail = "; ".join(
        f"{month_text(month)}: change in working capital {_crore(change)} against "
        f"{_crore(income)} of income before it ({_text(share)}% absorbed)"
        for month, change, income, share in years
    )
    raised = all(change < 0 and share > WORKING_CAPITAL_SHARE for _, change, _, share in years)
    return Reading(FlagStatus.RAISED if raised else FlagStatus.CLEAR, f"{detail}.")


def _growth(start: Decimal, end: Decimal, name: str, start_month: date) -> Decimal:
    if start <= 0:
        raise _NoDataError(f"{name} is not positive in {month_text(start_month)}")
    return (end / start - 1) * 100


def _current_assets(books: Statements) -> Reading:
    months = (books.year_back(CURRENT_ASSETS_YEARS), books.year)
    assets = [
        _line(books, Statement.BALANCE_SHEET, FundamentalLine.CURRENT_ASSETS, month)
        for month in months
    ]
    revenue = [_line(books, Statement.INCOME, FundamentalLine.REVENUE, month) for month in months]
    cash = [
        books.lines.get((Statement.CASH_FLOW, month, FundamentalLine.CASH_END_OF_YEAR))
        for month in months
    ]
    lacking = [month for month, value in zip(months, cash, strict=True) if value is None]
    if lacking:
        # Both years on the old measure: subtracting cash from only one would skew the growth.
        name = "current assets"
        note = (
            " No cash at the end of the year is stored for "
            f"{' or '.join(month_text(month) for month in lacking)}, so this reads current "
            "assets with their cash."
        )
    else:
        name = "current assets less cash"
        assets = [
            value - held for value, held in zip(assets, cash, strict=True) if held is not None
        ]
        note = ""
    assets_growth = _growth(assets[0], assets[1], name, months[0])
    revenue_growth = _growth(revenue[0], revenue[1], "revenue", months[0])
    gap = assets_growth - revenue_growth
    detail = (
        f"From {month_text(months[0])} to {month_text(months[1])} {name} grew "
        f"{_signed(assets_growth)}% and revenue {_signed(revenue_growth)}%, a gap of "
        f"{_signed(gap)} percentage points.{note}"
    )
    raised = gap >= CURRENT_ASSETS_GAP_POINTS
    return Reading(FlagStatus.RAISED if raised else FlagStatus.CLEAR, detail)


def _auditor(inputs: FlagInputs) -> Reading:
    concern = inputs.concern
    if concern is None:
        return Reading(FlagStatus.CLEAR, "No auditor concern is set.")
    day = concern.set_at.astimezone(IST).date()
    return Reading(FlagStatus.RAISED, f"Set on {day.day} {day:%b %Y}: {concern.reason}")


RULES: tuple[FlagRule, ...] = (
    FlagRule(
        "promoter_falling",
        "Promoter holding falling",
        f"Promoters' percent falls by {PROMOTER_FALL_POINTS} percentage point or more from the "
        f"oldest to the newest of the latest {PROMOTER_PATTERNS} stored shareholding patterns.",
        None,
        _promoters,
    ),
    FlagRule(
        "working_capital_absorbing",
        "Working capital absorbing cash",
        "The cash flow's change in working capital is negative and larger than "
        f"{WORKING_CAPITAL_SHARE}% of income before working capital changes in each of the last "
        f"{WORKING_CAPITAL_YEARS} stored years.",
        "rising receivables or inventory days: Upstox sends neither",
        _with_books(_working_capital),
        non_financial_only=True,
    ),
    FlagRule(
        "current_assets_outgrowing",
        "Current assets less cash growing faster than revenue",
        "Current assets less the cash flow's cash at the end of the year grow "
        f"{CURRENT_ASSETS_GAP_POINTS} percentage points or more faster than revenue over the last "
        f"{CURRENT_ASSETS_YEARS} stored years. Where a year's cash is not stored, current assets "
        "with their cash are read for both years.",
        "rising receivables or inventory days: Upstox sends neither",
        _with_books(_current_assets),
        non_financial_only=True,
    ),
    FlagRule(
        "auditor_concern",
        "Auditor concern",
        "An auditor concern you set by hand on the Screen screen.",
        None,
        _auditor,
    ),
    FlagRule(
        "pledge",
        "Promoter pledge",
        "No data source: Upstox sends no pledge figure.",
        None,
        None,
    ),
    FlagRule(
        "related_party",
        "Related-party notes",
        "Needs annual report extraction, which is not built.",
        None,
        None,
    ),
    FlagRule(
        "auditor_change",
        "Auditor changes",
        "Needs annual report extraction, which is not built.",
        None,
        None,
    ),
)


def flags(inputs: FlagInputs) -> list[Flag]:
    found = []
    for rule in RULES:
        if rule.check is None:
            reading = Reading(FlagStatus.NOT_BUILT, rule.rule)
        elif rule.non_financial_only and inputs.financial:
            reading = Reading(
                FlagStatus.NOT_APPLICABLE,
                "Does not apply to banks, NBFCs, insurers or capital-market firms, whose working "
                "capital is their lending and deposits.",
            )
        else:
            reading = rule.check(inputs)
        found.append(Flag(rule, reading))
    return found
