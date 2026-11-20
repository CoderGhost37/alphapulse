"""Tier A company metrics, computed from the yearly statements, EPS and shareholding patterns
the `fundamentals` job stores, as they were known at a moment.

Every value read is the latest `known_from` at or before that moment, so a later restatement is
ignored. A company's basis and latest year Y are the ones earnings momentum (funnel factor 3)
uses: each basis offers its newest year with revenue and net profit for it and the year before,
the newer wins, consolidated on a tie, and every metric reads that one basis. A Y that ended
more than 18 months before the moment makes every statement metric missing. EPS is put on the
share basis of Y across the bonuses and splits stored by then (`eps_basis`), and an EPS metric
whose years straddle a rise in implied shares that no stored action explains has no value.

Upstox sends no borrowings, interest, depreciation, capex, cash balance or share count, so some
metrics stand in for the usual measure; each says which. Every value is rounded once, half-even,
to 4 places.
"""

import decimal
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.companies.eps_basis import EpsBasis, ShareAction, one_basis
from alphapulse.models import (
    FundamentalSnapshot,
    ListedActionSnapshot,
    PerShareSnapshot,
    ShareholdingSnapshot,
)
from alphapulse.models.enums import (
    FundamentalLine,
    Holder,
    ListedAction,
    PeriodKind,
    PerShareLine,
    Statement,
    StatementBasis,
)
from alphapulse.scoring import earnings
from alphapulse.upstox import fundamentals

PLACES = Decimal("0.0001")
_PRECISION = 60
# Rupees in a crore, to turn crore over rupees per share into a number of shares.
_CRORE = Decimal(10) ** 7
# How far back a promoter holding is compared, in months.
_HOLDING_MONTHS = 12


class MetricUnit(StrEnum):
    PERCENT = "percent"
    PERCENTAGE_POINTS = "percentage_points"
    RATIO = "ratio"


class MetricDirection(StrEnum):
    HIGHER = "higher"
    LOWER = "lower"


class Applies(StrEnum):
    """The sectors a metric means something in. Banks, NBFCs, insurers and capital-market firms
    are financials: their revenue, margins, leverage and cash flow work differently.
    """

    FINANCIALS = "financials"
    NON_FINANCIALS = "non_financials"
    ALL = "all"


@dataclass(frozen=True)
class Missing:
    reason: str


Reading = Decimal | Missing


class _NoValueError(Exception):
    """A metric has no value for a company; the message is the reason."""


StatementLine = tuple[Statement, FundamentalLine]

REVENUE = (Statement.INCOME, FundamentalLine.REVENUE)
OPERATING_PROFIT = (Statement.INCOME, FundamentalLine.OPERATING_PROFIT)
PROFIT_AFTER_TAX = (Statement.INCOME, FundamentalLine.PROFIT_AFTER_TAX)
EQUITY = (Statement.BALANCE_SHEET, FundamentalLine.EQUITY_CAPITAL)
TOTAL_ASSETS = (Statement.BALANCE_SHEET, FundamentalLine.TOTAL_ASSETS)
TOTAL_LIABILITY = (Statement.BALANCE_SHEET, FundamentalLine.TOTAL_LIABILITY)
OPERATING_CASH_FLOW = (Statement.CASH_FLOW, FundamentalLine.OPERATING)

_NAMES: Mapping[StatementLine, str] = {
    REVENUE: "revenue",
    OPERATING_PROFIT: "operating profit",
    PROFIT_AFTER_TAX: "profit after tax",
    EQUITY: "equity",
    TOTAL_ASSETS: "total assets",
    TOTAL_LIABILITY: "total liabilities",
    OPERATING_CASH_FLOW: "operating cash flow",
}
_PER_SHARE_NAMES: Mapping[PerShareLine, str] = {
    PerShareLine.EPS_BASIC: "basic EPS",
    PerShareLine.EPS_DILUTED: "diluted EPS",
}


def month_text(month: date) -> str:
    return month.strftime("%b %Y")


def _months_back(month: date, months: int) -> date:
    year, index = divmod(month.year * 12 + month.month - 1 - months, 12)
    return date(year, index + 1, 1)


@dataclass(frozen=True)
class Statements:
    """A company's yearly statements on its one basis, in crore, and EPS in rupees on the share
    basis of Y.
    """

    basis: StatementBasis
    # The first day of the month Y ends in, as stored.
    year: date
    # Consecutive years ending at Y with revenue in the income statement.
    history: int
    lines: Mapping[tuple[Statement, date, FundamentalLine], Decimal]
    eps_basis: EpsBasis

    def year_back(self, years: int) -> date:
        return _months_back(self.year, 12 * years)

    def line(self, line: StatementLine, years_back: int = 0) -> Decimal:
        month = self.year_back(years_back)
        value = self.lines.get((line[0], month, line[1]))
        if value is None:
            raise _NoValueError(f"no {_NAMES[line]} for {month_text(month)}")
        return value

    def eps(self, line: PerShareLine, years_back: int = 0) -> Decimal:
        month = self.year_back(years_back)
        value = self.eps_basis.per_share.get((month, line))
        if value is None:
            raise _NoValueError(f"no {_PER_SHARE_NAMES[line]} for {month_text(month)}")
        return value

    def comparable_eps(self, years_back: int) -> None:
        """Raises unless EPS of Y and `years_back` years before it are on one share basis."""
        problem = self.eps_basis.problem(self.year_back(years_back), self.year)
        if problem:
            raise _NoValueError(problem)

    def eps_note(self, years_back: int) -> str | None:
        return self.eps_basis.note(self.year_back(years_back), self.year)


@dataclass(frozen=True)
class Holding:
    """The promoters' percent in each stored shareholding pattern, by pattern month."""

    newest: date
    promoters: Mapping[date, Decimal]


@dataclass(frozen=True)
class Company:
    instrument_id: int
    statements: Statements | Missing
    holding: Holding | Missing

    def books(self) -> Statements:
        if isinstance(self.statements, Missing):
            raise _NoValueError(self.statements.reason)
        return self.statements

    def shares_held(self) -> Holding:
        if isinstance(self.holding, Missing):
            raise _NoValueError(self.holding.reason)
        return self.holding


@dataclass(frozen=True)
class Metric:
    id: str
    label: str
    unit: MetricUnit
    direction: MetricDirection
    applies: Applies
    # Years of yearly statements the formula reads, Y and before; 0 when it reads none.
    min_years: int
    formula: str
    # The usual measure this one stands in for because Upstox lacks a line, or None.
    stand_in: str | None
    value: Callable[[Company], Decimal]
    # How a value was adjusted, such as for a bonus issue, or None.
    notes: Callable[[Company], str | None] | None = None

    def read(self, company: Company, min_years: int) -> Reading:
        """The metric for `company`, needing at least `min_years` years of statements."""
        try:
            if self.min_years:
                books = company.books()
                if books.history < min_years:
                    raise _NoValueError(
                        f"needs {min_years} years of statements, has {books.history}"
                    )
            with decimal.localcontext(prec=_PRECISION):
                value = self.value(company)
        except _NoValueError as error:
            return Missing(str(error))
        return value.quantize(PLACES, rounding=decimal.ROUND_HALF_EVEN) + 0

    def note(self, company: Company) -> str | None:
        """How the metric's value for `company` was adjusted, when it has one."""
        if self.notes is None or isinstance(company.statements, Missing):
            return None
        return self.notes(company)


def _positive(value: Decimal, what: str) -> Decimal:
    if value <= 0:
        raise _NoValueError(f"{what} is not positive")
    return value


def _cagr(end: Decimal, start: Decimal, what: str, start_month: date, end_month: date) -> Decimal:
    if start <= 0 or end <= 0:
        raise _NoValueError(
            f"{what} is not positive in both {month_text(start_month)} and {month_text(end_month)}"
        )
    return ((end / start) ** (Decimal(1) / 3) - 1) * 100


def _line_cagr(company: Company, line: StatementLine) -> Decimal:
    books = company.books()
    return _cagr(
        books.line(line), books.line(line, 3), _NAMES[line], books.year_back(3), books.year
    )


def _revenue_cagr(company: Company) -> Decimal:
    return _line_cagr(company, REVENUE)


def _eps_cagr(company: Company) -> Decimal:
    books = company.books()
    end, start = books.eps(PerShareLine.EPS_DILUTED), books.eps(PerShareLine.EPS_DILUTED, 3)
    growth = _cagr(end, start, "diluted EPS", books.year_back(3), books.year)
    books.comparable_eps(3)
    return growth


def _on_average(company: Company, line: StatementLine) -> Decimal:
    books = company.books()
    average = (books.line(line) + books.line(line, 1)) / 2
    _positive(average, f"average {_NAMES[line]}")
    return books.line(PROFIT_AFTER_TAX) * 100 / average


def _roe(company: Company) -> Decimal:
    return _on_average(company, EQUITY)


def _roa(company: Company) -> Decimal:
    return _on_average(company, TOTAL_ASSETS)


def _margin(books: Statements, years_back: int) -> Decimal:
    revenue = books.line(REVENUE, years_back)
    _positive(revenue, f"revenue for {month_text(books.year_back(years_back))}")
    return books.line(OPERATING_PROFIT, years_back) * 100 / revenue


def _operating_margin(company: Company) -> Decimal:
    return _margin(company.books(), 0)


def _operating_margin_trend(company: Company) -> Decimal:
    books = company.books()
    return _margin(books, 0) - _margin(books, 3)


def _liabilities_to_equity(company: Company) -> Decimal:
    books = company.books()
    return books.line(TOTAL_LIABILITY) / _positive(books.line(EQUITY), "equity")


def _cash_conversion(company: Company) -> Decimal:
    books = company.books()
    cash = sum((books.line(OPERATING_CASH_FLOW, back) for back in range(3)), Decimal(0))
    profit = sum((books.line(OPERATING_PROFIT, back) for back in range(3)), Decimal(0))
    return cash / _positive(profit, "operating profit over the 3 years")


def _implied_shares(books: Statements, years_back: int) -> Decimal:
    profit = books.line(PROFIT_AFTER_TAX, years_back)
    eps = books.eps(PerShareLine.EPS_BASIC, years_back)
    if profit <= 0 or eps <= 0:
        raise _NoValueError(
            "profit after tax or basic EPS is not positive for "
            + month_text(books.year_back(years_back))
        )
    return profit * _CRORE / eps


def _share_dilution(company: Company) -> Decimal:
    books = company.books()
    dilution = (_implied_shares(books, 0) / _implied_shares(books, 3) - 1) * 100
    books.comparable_eps(3)
    return dilution


def _eps_note(company: Company) -> str | None:
    return company.books().eps_note(3)


def _promoter_change(company: Company) -> Decimal:
    holding = company.shares_held()
    target = _months_back(holding.newest, _HOLDING_MONTHS)
    earlier = [month for month in holding.promoters if month <= target]
    if not earlier:
        raise _NoValueError(
            f"no shareholding pattern {_HOLDING_MONTHS} months before {month_text(holding.newest)}"
        )
    return holding.promoters[holding.newest] - holding.promoters[max(earlier)]


def _book_value_cagr(company: Company) -> Decimal:
    return _line_cagr(company, EQUITY)


_OPERATING_PROFIT_NOTE = (
    "Upstox's yearly operating profit equals profit before tax in most statements"
)

METRICS: Mapping[str, Metric] = {
    metric.id: metric
    for metric in (
        Metric(
            "revenue_cagr_3y",
            "Revenue growth, 3-year CAGR",
            MetricUnit.PERCENT,
            MetricDirection.HIGHER,
            Applies.NON_FINANCIALS,
            4,
            "(revenue Y ÷ revenue Y-3)^(1/3) - 1, from the income statement summary",
            None,
            _revenue_cagr,
        ),
        Metric(
            "eps_cagr_3y",
            "EPS growth, 3-year CAGR",
            MetricUnit.PERCENT,
            MetricDirection.HIGHER,
            Applies.ALL,
            4,
            "(diluted EPS Y ÷ diluted EPS Y-3)^(1/3) - 1, EPS put on the share basis of Y "
            "across stored bonuses and splits",
            None,
            _eps_cagr,
            _eps_note,
        ),
        Metric(
            "roe",
            "Return on equity",
            MetricUnit.PERCENT,
            MetricDirection.HIGHER,
            Applies.ALL,
            2,
            "profit after tax Y ÷ the mean of total equity at Y and Y-1",
            None,
            _roe,
        ),
        Metric(
            "roa",
            "Return on assets",
            MetricUnit.PERCENT,
            MetricDirection.HIGHER,
            Applies.ALL,
            2,
            "profit after tax Y ÷ the mean of total assets at Y and Y-1",
            None,
            _roa,
        ),
        Metric(
            "operating_margin",
            "Operating margin",
            MetricUnit.PERCENT,
            MetricDirection.HIGHER,
            Applies.NON_FINANCIALS,
            1,
            "operating profit Y ÷ revenue Y, from the income statement summary",
            f"EBITDA margin: no depreciation is sent. {_OPERATING_PROFIT_NOTE}, so this is close "
            "to a pre-tax margin",
            _operating_margin,
        ),
        Metric(
            "operating_margin_trend",
            "Operating margin trend, 3 years",
            MetricUnit.PERCENTAGE_POINTS,
            MetricDirection.HIGHER,
            Applies.NON_FINANCIALS,
            4,
            "operating margin Y - operating margin Y-3",
            "EBITDA margin trend: no depreciation is sent",
            _operating_margin_trend,
        ),
        Metric(
            "liabilities_to_equity",
            "Liabilities to equity",
            MetricUnit.RATIO,
            MetricDirection.LOWER,
            Applies.NON_FINANCIALS,
            1,
            "total liabilities Y ÷ total equity Y, from the balance sheet",
            "debt to equity: no borrowings are sent, so every liability counts",
            _liabilities_to_equity,
        ),
        Metric(
            "cash_conversion_3y",
            "Cash conversion, 3 years",
            MetricUnit.RATIO,
            MetricDirection.HIGHER,
            Applies.NON_FINANCIALS,
            3,
            "Σ operating cash flow ÷ Σ operating profit over Y-2 to Y, both from summaries",
            f"operating cash flow ÷ EBITDA: no depreciation is sent. {_OPERATING_PROFIT_NOTE}",
            _cash_conversion,
        ),
        Metric(
            "share_dilution_3y",
            "Share dilution, 3 years",
            MetricUnit.PERCENT,
            MetricDirection.LOWER,
            Applies.NON_FINANCIALS,
            4,
            "change in implied shares from Y-3 to Y, implied shares being profit after tax "
            "(crore x 10^7) ÷ basic EPS (rupees) on the share basis of Y",
            "change in share count: no share count is sent",
            _share_dilution,
            _eps_note,
        ),
        Metric(
            "promoter_change_4q",
            "Promoter holding change, 4 quarters",
            MetricUnit.PERCENTAGE_POINTS,
            MetricDirection.HIGHER,
            Applies.ALL,
            0,
            "promoters' percent in the newest pattern - in the newest pattern at least 12 "
            "months before it",
            None,
            _promoter_change,
        ),
        Metric(
            "book_value_cagr_3y",
            "Book value growth, 3-year CAGR",
            MetricUnit.PERCENT,
            MetricDirection.HIGHER,
            Applies.FINANCIALS,
            4,
            "(total equity Y ÷ total equity Y-3)^(1/3) - 1",
            None,
            _book_value_cagr,
        ),
    )
}


def _statements(
    lines: Mapping[tuple[Statement, StatementBasis, date, FundamentalLine], Decimal],
    per_share: Mapping[tuple[StatementBasis, date, PerShareLine], Decimal],
    actions: Sequence[ShareAction],
    at: datetime,
) -> Statements | Missing:
    income = {
        (basis, month, line): value
        for (statement, basis, month, line), value in lines.items()
        if statement == Statement.INCOME and line in earnings.LINES
    }
    pair = earnings.newest_pair(income)
    if pair is None:
        return Missing("no two consecutive years with revenue and net profit")
    if earnings.is_stale(pair.year, at):
        return Missing(
            f"the newest year, to {month_text(pair.year)}, ended more than "
            f"{earnings.STALE_MONTHS} months before"
        )
    history = 0
    while (pair.basis, _months_back(pair.year, 12 * history), REVENUE[1]) in income:
        history += 1
    on_basis = {
        (statement, month, line): value
        for (statement, basis, month, line), value in lines.items()
        if basis == pair.basis
    }
    profit = {
        month: value
        for (statement, month, line), value in on_basis.items()
        if (statement, line) == PROFIT_AFTER_TAX
    }
    eps = {
        (month, line): value
        for (basis, month, line), value in per_share.items()
        if basis == pair.basis and month <= pair.year
    }
    return Statements(
        basis=pair.basis,
        year=pair.year,
        history=history,
        lines=on_basis,
        eps_basis=one_basis(eps, profit, actions),
    )


def _holding(promoters: Mapping[date, Decimal], at: datetime) -> Holding | Missing:
    if not promoters:
        return Missing("no shareholding pattern")
    newest = max(promoters)
    if fundamentals.is_stale(newest, PeriodKind.QUARTERLY, at):
        months = fundamentals.STALE_MONTHS[PeriodKind.QUARTERLY]
        return Missing(
            f"the newest shareholding pattern, {month_text(newest)}, is more than {months} "
            "months old"
        )
    return Holding(newest, promoters)


def companies(session: Session, instrument_ids: Collection[int], at: datetime) -> list[Company]:
    """Each company's stored data as known at `at`, in the order of `instrument_ids`."""
    if not instrument_ids:
        return []
    # Each query is ordered by when a value became known, so a restatement replaces it.
    lines: dict[int, dict[tuple[Statement, StatementBasis, date, FundamentalLine], Decimal]] = {}
    for instrument_id, statement, basis, month, line, value in session.execute(
        select(
            FundamentalSnapshot.instrument_id,
            FundamentalSnapshot.statement,
            FundamentalSnapshot.basis,
            FundamentalSnapshot.period_month,
            FundamentalSnapshot.line,
            FundamentalSnapshot.value,
        )
        .where(
            FundamentalSnapshot.instrument_id.in_(instrument_ids),
            FundamentalSnapshot.period_kind == PeriodKind.YEARLY,
            FundamentalSnapshot.known_from <= at,
        )
        .order_by(FundamentalSnapshot.known_from)
    ):
        lines.setdefault(instrument_id, {})[statement, basis, month, line] = value

    per_share: dict[int, dict[tuple[StatementBasis, date, PerShareLine], Decimal]] = {}
    for instrument_id, basis, month, per_share_line, rupees in session.execute(
        select(
            PerShareSnapshot.instrument_id,
            PerShareSnapshot.basis,
            PerShareSnapshot.period_month,
            PerShareSnapshot.line,
            PerShareSnapshot.rupees,
        )
        .where(
            PerShareSnapshot.instrument_id.in_(instrument_ids),
            PerShareSnapshot.known_from <= at,
        )
        .order_by(PerShareSnapshot.known_from)
    ):
        per_share.setdefault(instrument_id, {})[basis, month, per_share_line] = rupees

    # Bonuses and splits with an ex-date by the moment, the latest terms of each.
    held: dict[int, dict[tuple[ListedAction, date, date], ShareAction]] = {}
    for instrument_id, kind, ex_date, announced_on, ratio_from, ratio_to in session.execute(
        select(
            ListedActionSnapshot.instrument_id,
            ListedActionSnapshot.kind,
            ListedActionSnapshot.ex_date,
            ListedActionSnapshot.announced_on,
            ListedActionSnapshot.ratio_from,
            ListedActionSnapshot.ratio_to,
        )
        .where(
            ListedActionSnapshot.instrument_id.in_(instrument_ids),
            ListedActionSnapshot.kind.in_((ListedAction.BONUS, ListedAction.SPLIT)),
            ListedActionSnapshot.ex_date <= at.astimezone(IST).date(),
            ListedActionSnapshot.known_from <= at,
        )
        .order_by(ListedActionSnapshot.known_from)
    ):
        if ratio_from is not None and ratio_to is not None:
            held.setdefault(instrument_id, {})[kind, ex_date, announced_on] = ShareAction(
                kind, ex_date, ratio_from, ratio_to
            )

    promoters: dict[int, dict[date, Decimal]] = {}
    for instrument_id, month, percent in session.execute(
        select(
            ShareholdingSnapshot.instrument_id,
            ShareholdingSnapshot.period_month,
            ShareholdingSnapshot.percent,
        )
        .where(
            ShareholdingSnapshot.instrument_id.in_(instrument_ids),
            ShareholdingSnapshot.holder == Holder.PROMOTERS,
            ShareholdingSnapshot.known_from <= at,
        )
        .order_by(ShareholdingSnapshot.known_from)
    ):
        promoters.setdefault(instrument_id, {})[month] = percent

    return [
        Company(
            instrument_id,
            _statements(
                lines.get(instrument_id, {}),
                per_share.get(instrument_id, {}),
                list(held.get(instrument_id, {}).values()),
                at,
            ),
            _holding(promoters.get(instrument_id, {}), at),
        )
        for instrument_id in instrument_ids
    ]
