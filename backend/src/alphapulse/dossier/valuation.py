"""A company's P/E and earnings yield against its own history, and a reverse DCF.

Month ends are those factor 5 reads (`scoring.valuation.month_ends`): the last days of the
complete months before today, at most 120. At each, the close is the latest bar up to 7 days
before it (`sector_index.member_closes`), and EPS is the newest yearly basic EPS on the
company's one basis whose year ended at least 2 months before it (results are due within 60
days), none once that year ended more than 18 months before. EPS is on the share basis of the
newest year across the stored bonuses and splits (`eps_basis`), and Upstox's closes are adjusted
for both, so a past P/E is on today's shares. The history runs back from the newest month end
until a close or an EPS is missing. Where the years it reads are not on one share basis, there is
no history.

The reverse DCF treats EPS as the cash a share earns: the price equals EPS growing at g for 10
years, then a terminal value growing at the terminal rate, all discounted at the discount rate.
"""

import decimal
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.companies import metrics
from alphapulse.companies.eps_basis import month_text
from alphapulse.companies.metrics import Missing
from alphapulse.models import AuditLog, PriceBar, UserSettings
from alphapulse.models.enums import PerShareLine, StatementBasis, Timeframe
from alphapulse.scoring import earnings, sector_index
from alphapulse.scoring import valuation as sector_valuation

PLACES = Decimal("0.0001")
_PRECISION = 60
YEARS = 10
# The growth searched, in basis points: -50% to +100% a year.
GROWTH_LOW_BP = -5000
GROWTH_HIGH_BP = 10000
SETTINGS_KEY = "dossier"
DISCOUNT_RANGE = (Decimal(1), Decimal(30))
TERMINAL_RANGE = (Decimal(0), Decimal(10))
_PERCENT_TEXT = re.compile(r"\d{1,2}(\.\d{1,2})?")
_CENT = Decimal("0.01")


class InvalidDossierSettingsError(ValueError):
    pass


def _round(value: Decimal) -> Decimal:
    return value.quantize(PLACES, rounding=decimal.ROUND_HALF_EVEN) + 0


def _percent(text: str, what: str, bounds: tuple[Decimal, Decimal]) -> Decimal:
    trimmed = text.strip()
    low, high = bounds
    if not _PERCENT_TEXT.fullmatch(trimmed) or not low <= Decimal(trimmed) <= high:
        raise InvalidDossierSettingsError(
            f"The {what} {text!r} is not allowed. Use a percent from {low} to {high} with at "
            "most 2 decimal places."
        )
    return Decimal(trimmed).quantize(_CENT)


@dataclass(frozen=True)
class DcfSettings:
    # Percent a year.
    discount_rate: Decimal = Decimal("12.00")
    terminal_growth: Decimal = Decimal("5.00")

    @classmethod
    def parse(cls, *, discount_rate: str, terminal_growth: str) -> "DcfSettings":
        rate = _percent(discount_rate, "discount rate", DISCOUNT_RANGE)
        terminal = _percent(terminal_growth, "terminal growth", TERMINAL_RANGE)
        if rate <= terminal:
            raise InvalidDossierSettingsError(
                f"The discount rate ({rate}%) must be above the terminal growth ({terminal}%), "
                "or the terminal value has no finite worth."
            )
        return cls(rate, terminal)

    def as_json(self) -> dict[str, Any]:
        return {
            "discount_rate": f"{self.discount_rate:f}",
            "terminal_growth": f"{self.terminal_growth:f}",
        }


def dossier_settings(session: Session) -> DcfSettings:
    """The settings Kushagra saved, or the defaults when he has saved none."""
    found = session.get(UserSettings, SETTINGS_KEY)
    if found is None:
        return DcfSettings()
    return DcfSettings(
        Decimal(found.value["discount_rate"]), Decimal(found.value["terminal_growth"])
    )


def set_dossier_settings(session: Session, settings: DcfSettings, *, now: datetime) -> None:
    """Replace the settings in the caller's transaction. The same settings again change nothing."""
    before = dossier_settings(session)
    if before == settings:
        return
    value = settings.as_json()
    statement = insert(UserSettings).values(key=SETTINGS_KEY, value=value, updated_at=now)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[UserSettings.key], set_={"value": value, "updated_at": now}
        )
    )
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="set_dossier",
            entity_type="user_settings",
            entity_id=SETTINGS_KEY,
            before=before.as_json(),
            after=value,
        )
    )


def present_value(eps: Decimal, growth: Decimal, discount: Decimal, terminal: Decimal) -> Decimal:
    """Today's worth of `eps` growing at `growth` for `YEARS` years and at `terminal` after,
    discounted at `discount`. Rates are fractions, such as 0.12.
    """
    with decimal.localcontext(prec=_PRECISION):
        ratio = (1 + growth) / (1 + discount)
        factor, total = Decimal(1), Decimal(0)
        for _ in range(YEARS):
            factor *= ratio
            total += eps * factor
        return total + eps * factor * (1 + terminal) / (discount - terminal)


def implied_growth(price: Decimal, eps: Decimal, settings: DcfSettings) -> Decimal | Missing:
    """The growth a year, in percent to 2 places, that the price assumes: the lowest, in whole
    basis points, at which the present value reaches the price, found by bisection.
    """
    if eps <= 0:
        return Missing(f"EPS is ₹{eps:.2f}, and a reverse DCF needs positive earnings")
    discount, terminal = settings.discount_rate / 100, settings.terminal_growth / 100

    def reaches(basis_points: int) -> bool:
        return present_value(eps, Decimal(basis_points) / 10000, discount, terminal) >= price

    low, high = GROWTH_LOW_BP, GROWTH_HIGH_BP
    if not reaches(high):
        return Missing(f"the price needs EPS growth above {high // 100}% a year")
    if reaches(low):
        return Missing(f"the price is covered even with EPS falling {-low // 100}% a year")
    while high - low > 1:
        middle = (low + high) // 2
        if reaches(middle):
            high = middle
        else:
            low = middle
    return Decimal(high) / 100


@dataclass(frozen=True)
class ReverseDcf:
    settings: DcfSettings
    years: int
    # Percent a year, 2 places. None with the reason.
    growth: Decimal | None
    missing: str | None


@dataclass(frozen=True)
class Eps:
    # The first day of the month the year ends in, as stored.
    year: date
    # Rupees per share on the newest year's share basis.
    rupees: Decimal


@dataclass(frozen=True)
class MonthEnd:
    month_end: date
    close: Decimal
    # The session the close is from.
    close_day: date
    eps: Eps
    # None when EPS is not positive.
    pe: Decimal | None
    # Percent.
    earnings_yield: Decimal


@dataclass(frozen=True)
class Standing:
    """The current value against the month ends: their median, and the percent of them at or
    below it.
    """

    median: Decimal
    percentile: Decimal
    months: int


@dataclass(frozen=True)
class Valuation:
    basis: StatementBasis | None
    # The latest stored close, None without a bar.
    price: sector_index.Close | None
    # EPS known today.
    eps: Eps | None
    pe: Decimal | None
    earnings_yield: Decimal | None
    # Why there is no current value.
    missing: str | None
    # Oldest first.
    history: tuple[MonthEnd, ...]
    history_missing: str | None
    # Which bonuses and splits changed the EPS the history reads.
    note: str | None
    pe_standing: Standing | None
    earnings_yield_standing: Standing | None
    reverse_dcf: ReverseDcf


def _index(day: date) -> int:
    return day.year * 12 + day.month - 1


def known_eps(per_share: Mapping[date, Decimal], at: date) -> Eps | None:
    """The newest yearly EPS public at `at`, or None once it is stale."""
    public = [
        year
        for year in per_share
        if _index(at) - _index(year) >= sector_valuation.REPORTING_LAG_MONTHS
    ]
    if not public:
        return None
    year = max(public)
    if _index(at) - _index(year) > earnings.STALE_MONTHS:
        return None
    return Eps(year, per_share[year])


def _ratios(close: Decimal, eps: Decimal) -> tuple[Decimal | None, Decimal]:
    with decimal.localcontext(prec=_PRECISION):
        pe = _round(close / eps) if eps > 0 else None
        return pe, _round(eps / close * 100)


def _standing(now: Decimal | None, history: list[Decimal]) -> Standing | None:
    if now is None or not history:
        return None
    ordered = sorted(history)
    middle = len(ordered) // 2
    with decimal.localcontext(prec=_PRECISION):
        median = (
            ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
        )
        at_or_below = sum(1 for value in ordered if value <= now)
        return Standing(
            _round(median), _round(Decimal(at_or_below) * 100 / len(ordered)), len(ordered)
        )


def latest_close(session: Session, instrument_id: int, now: datetime) -> sector_index.Close | None:
    found = session.execute(
        select(PriceBar.starts_at, PriceBar.close)
        .where(
            PriceBar.instrument_id == instrument_id,
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at <= now,
        )
        .order_by(PriceBar.starts_at.desc())
        .limit(1)
    ).one_or_none()
    if found is None:
        return None
    return sector_index.Close(found.starts_at.astimezone(IST).date(), found.close)


def _history(
    session: Session, instrument_id: int, per_share: Mapping[date, Decimal], today: date
) -> list[MonthEnd]:
    """Month ends newest first, until a close or an EPS is missing."""
    ends = sector_valuation.month_ends(today)
    closes = sector_index.member_closes(session, [instrument_id], ends)
    found = []
    for end in ends:
        close = closes[end].get(instrument_id)
        eps = known_eps(per_share, end)
        if close is None or eps is None:
            break
        pe, earnings_yield = _ratios(close.close, eps.rupees)
        found.append(MonthEnd(end, close.close, close.day, eps, pe, earnings_yield))
    return found


def value(
    session: Session,
    company: metrics.Company,
    settings: DcfSettings,
    now: datetime,
) -> Valuation:
    """`company`'s valuation now, `company` being read by `metrics.companies` at `now`."""
    price = latest_close(session, company.instrument_id, now)
    books = company.statements

    def without(reason: str, basis: StatementBasis | None = None) -> Valuation:
        return Valuation(
            basis=basis,
            price=price,
            eps=None,
            pe=None,
            earnings_yield=None,
            missing=reason,
            history=(),
            history_missing=reason,
            note=None,
            pe_standing=None,
            earnings_yield_standing=None,
            reverse_dcf=ReverseDcf(settings, YEARS, None, reason),
        )

    if isinstance(books, Missing):
        return without(f"No statements to read: {books.reason}")
    per_share = {
        month: rupees
        for (month, line), rupees in books.eps_basis.per_share.items()
        if line == PerShareLine.EPS_BASIC
    }
    today = now.astimezone(IST).date()
    eps = known_eps(per_share, today)
    if eps is None:
        return without(
            f"No basic EPS for a year ended {sector_valuation.REPORTING_LAG_MONTHS} to "
            f"{earnings.STALE_MONTHS} months before this month",
            books.basis,
        )
    if price is None:
        return without("No daily bar is stored", books.basis)
    pe, earnings_yield = _ratios(price.close, eps.rupees)
    growth = implied_growth(price.close, eps.rupees, settings)
    dcf = ReverseDcf(
        settings,
        YEARS,
        None if isinstance(growth, Missing) else growth,
        growth.reason if isinstance(growth, Missing) else None,
    )

    months = _history(session, company.instrument_id, per_share, today)
    years = {month.eps.year for month in months} | {eps.year}
    first, last = min(years), max(years)
    problem = books.eps_basis.problem(first, last)
    reason: str | None
    if problem:
        reason = (
            f"EPS from {month_text(first)} to {month_text(last)} is not on one share basis: "
            f"{problem}"
        )
        months, note = [], None
    else:
        reason = None if months else "No month end has both a close and a known EPS"
        note = books.eps_basis.note(first, last)
    return Valuation(
        basis=books.basis,
        price=price,
        eps=eps,
        pe=pe,
        earnings_yield=earnings_yield,
        missing=None,
        history=tuple(reversed(months)),
        history_missing=reason,
        note=note,
        pe_standing=_standing(pe, [m.pe for m in months if m.pe is not None]),
        earnings_yield_standing=_standing(earnings_yield, [m.earnings_yield for m in months]),
        reverse_dcf=dcf,
    )
