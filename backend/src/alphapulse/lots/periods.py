"""Holding-period date maths for lots, by calendar months rather than day counts.

Interpretation of "held for more than N months", to be confirmed by a CA: a sale on the
date N calendar months after acquisition has been held for exactly N months, which is not
more than N, so it is short-term. The first long-term sale date is the day after. Bought
15 Mar 2024 and sold 15 Mar 2025 is short-term; sold 16 Mar 2025 is long-term.

When the corresponding day does not exist, the month ends on its last day, so 12 months
after 29 Feb 2024 is 28 Feb 2025 and 1 month after 31 Jan 2025 is 28 Feb 2025.
"""

import calendar
from datetime import date, timedelta

ELSS_LOCK_MONTHS = 36


def add_months(start: date, months: int) -> date:
    month_index = start.year * 12 + start.month - 1 + months
    year, month = divmod(month_index, 12)
    last_day = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(start.day, last_day))


def months_held(acquired_on: date, sold_on: date) -> int:
    if sold_on < acquired_on:
        raise ValueError(f"sold on {sold_on} before acquisition on {acquired_on}")
    months = (sold_on.year - acquired_on.year) * 12 + sold_on.month - acquired_on.month
    if add_months(acquired_on, months) > sold_on:
        months -= 1
    return months


def first_long_term_date(acquired_on: date, threshold_months: int) -> date:
    return add_months(acquired_on, threshold_months) + timedelta(days=1)


def is_long_term(acquired_on: date, sold_on: date, threshold_months: int) -> bool:
    return sold_on >= first_long_term_date(acquired_on, threshold_months)


def days_to_long_term(acquired_on: date, as_of: date, threshold_months: int) -> int:
    """Days from `as_of` until a sale counts as long-term, or 0 if it already does."""
    return max(0, (first_long_term_date(acquired_on, threshold_months) - as_of).days)


def elss_locked_until(acquired_on: date) -> date:
    """The first date ELSS units allotted on `acquired_on` can be redeemed."""
    return add_months(acquired_on, ELSS_LOCK_MONTHS)
