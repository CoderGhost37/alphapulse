"""A company's yearly EPS put on one share basis across bonuses and splits.

Upstox states each year's EPS on the share count of the filing it took that year from: the
year's own annual results or the next year's, each due within `FILING_MONTHS` of its year end,
and a filing restates the years it shows for every bonus or split before it. Which of the two a
year comes from cannot be told from dates: on 20 Nov 2026, of the 10 bonuses and splits with an
ex-date between the Mar 2025 and Mar 2026 results, the Mar 2025 EPS already reflected 7 and not
3, the years before it reflected none, and none of the 7 with a later ex-date showed in any year.
So a stored bonus or split is placed where the data shows it: at the pair of consecutive years
whose older year ended before the ex-date and whose newer year's filing could have come after
it, and whose implied shares (profit after tax ÷ basic EPS) rise by the action's ratio within
`TOLERANCE`, or by the product of the ratios of all actions placed there, such as a bonus and a
split on one day. Every year up to the older of that pair is then divided by the ratio, which
puts it on the share basis of the newest year. An action with no such pair either came after the
newest filing or before every stored year's, and changes nothing. Where the actions fit the data
in more than one way, the way that leaves the fewest unexplained rises wins.

What cannot be placed is not guessed. An action that could fall in two years, or one that must
fall within the stored years (its ex-date is after the oldest year's filing and within the newest
year) where no rise shows its ratio, marks a break, and so do implied shares that still rise by
`JUMP` or more between two years with no stored action to explain it: EPS before and after a
break is not compared. Upstox lists only the last 12 months of actions, so an older bonus whose
unadjusted year is still stored is such a break until an uploaded NSE file states it or that
year leaves the metrics' window. A bonus or split whose sources disagree is a break at every pair
of years it could fall between.
"""

import calendar
import decimal
import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from math import gcd

from alphapulse.models.enums import ListedAction, PerShareLine

TOLERANCE = Decimal("0.12")
# SEBI's deadline for a listed company's audited annual results is 60 days after the year end.
FILING_MONTHS = 2
JUMP = Decimal("1.2")
_PRECISION = 60


def month_text(month: date) -> str:
    return month.strftime("%b %Y")


def _year_end(month: date, months_after: int = 0) -> date:
    """The last day of the month `months_after` months after `month`."""
    year, index = divmod(month.year * 12 + month.month - 1 + months_after, 12)
    return date(year, index + 1, calendar.monthrange(year, index + 1)[1])


def _filed_by(month: date, newest: date) -> date:
    """The latest a filing that states `month`'s EPS can be: its own results for the newest
    year, the next year's for an older one.
    """
    return _year_end(month, FILING_MONTHS + (12 if month < newest else 0))


@dataclass(frozen=True)
class ShareAction:
    """A bonus or split: for every `ratio_from` shares held, a bonus adds `ratio_to` and a
    split leaves `ratio_to` in their place.
    """

    kind: ListedAction
    ex_date: date
    ratio_from: int
    ratio_to: int

    @property
    def factor(self) -> Decimal:
        """How many times the share count grows."""
        shares = self.ratio_to + (self.ratio_from if self.kind is ListedAction.BONUS else 0)
        return Decimal(shares) / Decimal(self.ratio_from)

    def text(self) -> str:
        if self.kind is ListedAction.BONUS:
            ratio = f"{self.ratio_to}:{self.ratio_from} bonus"
        else:
            common = gcd(self.ratio_to, self.ratio_from)
            ratio = f"{self.ratio_to // common}-for-{self.ratio_from // common} split"
        return f"{ratio}, ex-date {self.ex_date.day} {self.ex_date:%b %Y}"


@dataclass(frozen=True)
class Disputed:
    """A bonus or split whose sources disagree on its ex-date or ratio, so it is not used, and
    why.
    """

    ex_dates: tuple[date, ...]
    reason: str


@dataclass(frozen=True)
class Adjustment:
    """`action` divided the EPS of every stored year up to and including `through`."""

    action: ShareAction
    through: date


@dataclass(frozen=True)
class EpsBasis:
    """EPS by year and line on the share basis of the newest stored year, the actions that put
    it there, the years whose implied shares could be read, and the breaks: each year whose EPS
    cannot be compared with the years before it, with the reason.
    """

    per_share: Mapping[tuple[date, PerShareLine], Decimal]
    adjustments: tuple[Adjustment, ...]
    checked: frozenset[date]
    breaks: Mapping[date, str]

    def problem(self, first: date, last: date) -> str | None:
        """Why EPS of `first` and `last` cannot be compared, or None when it can."""
        for month in (first, last):
            if month not in self.checked:
                return (
                    f"the share basis of {month_text(month)}'s EPS cannot be checked: profit "
                    "after tax or basic EPS is not positive"
                )
        reasons = dict.fromkeys(
            reason for month, reason in sorted(self.breaks.items()) if first < month <= last
        )
        return "; ".join(reasons) or None

    def note(self, first: date, last: date) -> str | None:
        """Which actions changed EPS of `first` against `last`, or None."""
        changed = [a.action.text() for a in self.adjustments if first <= a.through < last]
        return f"Adjusted for {', '.join(changed)}" if changed else None


def _implied_shares(
    per_share: Mapping[tuple[date, PerShareLine], Decimal],
    profit: Mapping[date, Decimal],
    month: date,
) -> Decimal | None:
    eps, earned = per_share.get((month, PerShareLine.EPS_BASIC)), profit.get(month)
    if eps is None or earned is None or eps <= 0 or earned <= 0:
        return None
    return earned / eps


Rise = tuple[date, date, Decimal]


def _rises(
    per_share: Mapping[tuple[date, PerShareLine], Decimal], profit: Mapping[date, Decimal]
) -> list[Rise]:
    """Each pair of consecutive years with implied shares, and how many times they grow."""
    months = sorted({month for month, _ in per_share})
    shares = [(m, s) for m in months if (s := _implied_shares(per_share, profit, m)) is not None]
    return [(a, b, sb / sa) for (a, sa), (b, sb) in itertools.pairwise(shares)]


def _could_fall(rise: Rise, ex_date: date, newest: date) -> bool:
    before, after, _ = rise
    return _year_end(before) < ex_date <= _filed_by(after, newest)


def _placements(
    rises: Sequence[Rise], actions: Sequence[ShareAction], newest: date
) -> list[tuple[int | None, ...]]:
    """The placements that explain the most rises: for each action, the index of the rise it
    falls at, or None where no stored year is on its older basis. At a rise with actions, the
    rise must match their combined ratio within `TOLERANCE`.
    """
    options = [
        [None, *(i for i, rise in enumerate(rises) if _could_fall(rise, action.ex_date, newest))]
        for action in actions
    ]
    best: list[tuple[int | None, ...]] = []
    fewest = len(rises) + 1
    for placement in itertools.product(*options):
        residual = [ratio for _, _, ratio in rises]
        for action, at in zip(actions, placement, strict=True):
            if at is not None:
                residual[at] /= action.factor
        placed = {at for at in placement if at is not None}
        if any(abs(residual[at] - 1) > TOLERANCE for at in placed):
            continue
        left = sum(1 for ratio in residual if ratio >= JUMP)
        if left < fewest:
            best, fewest = [placement], left
        elif left == fewest:
            best.append(placement)
    return best


def _must_fall(rises: Sequence[Rise], action: ShareAction, newest: date) -> bool:
    """Whether the oldest year with implied shares is on the action's older share basis and
    the newest on its newer one.
    """
    return _filed_by(rises[0][0], newest) < action.ex_date <= _year_end(rises[-1][1])


def one_basis(
    per_share: Mapping[tuple[date, PerShareLine], Decimal],
    profit: Mapping[date, Decimal],
    actions: Sequence[ShareAction],
    disputed: Sequence[Disputed] = (),
) -> EpsBasis:
    """`per_share` (rupees by year month and line) on the newest year's share basis, given
    each year's profit after tax and the company's bonuses and splits. A disputed action is a
    break at every pair of years it could fall between.
    """
    actions = sorted(actions, key=lambda action: action.ex_date)
    adjusted = dict(per_share)
    adjustments: list[Adjustment] = []
    breaks: dict[date, str] = {}
    newest = max((month for month, _ in per_share), default=None)
    with decimal.localcontext(prec=_PRECISION):
        rises = _rises(per_share, profit)
        for dispute in disputed:
            for rise in rises:
                if newest and any(_could_fall(rise, day, newest) for day in dispute.ex_dates):
                    breaks.setdefault(rise[1], dispute.reason)
        placements = _placements(rises, actions, newest) if newest else [(None,) * len(actions)]
        for n, action in enumerate(actions):
            found = {placement[n] for placement in placements}
            if len(found) > 1:
                for index in sorted(i for i in found if i is not None):
                    breaks.setdefault(
                        rises[index][1],
                        f"the {action.text()} could fall in more than one year, so it cannot "
                        "be placed",
                    )
                continue
            (placed,) = found
            if placed is None:
                if newest and rises and _must_fall(rises, action, newest):
                    first, last = rises[0][0], rises[-1][1]
                    for before, after, _ in rises:
                        if _could_fall((before, after, Decimal(1)), action.ex_date, newest):
                            breaks.setdefault(
                                after,
                                f"the {action.text()} falls between {month_text(first)} and "
                                f"{month_text(last)}, but no year's implied shares rise by its "
                                "ratio, so it cannot be placed",
                            )
                continue
            through = rises[placed][0]
            for (month, line), value in adjusted.items():
                if month <= through:
                    adjusted[month, line] = value / action.factor
            adjustments.append(Adjustment(action, through))
        for before, after, ratio in _rises(adjusted, profit):
            if ratio >= JUMP and after not in breaks:
                breaks[after] = (
                    f"implied shares (profit after tax ÷ basic EPS) rise {ratio:.2f} times from "
                    f"{month_text(before)} to {month_text(after)}, as a bonus or split would, and "
                    "no stored bonus or split explains it"
                )
        checked = frozenset(
            month for month, _ in adjusted if _implied_shares(adjusted, profit, month) is not None
        )
    return EpsBasis(adjusted, tuple(adjustments), checked, breaks)
