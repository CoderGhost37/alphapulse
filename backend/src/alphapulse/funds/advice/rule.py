"""The mutual fund rule, as pure functions. Change the fund rule only here.

The design record is the council of 7 Dec 2026 (`.data/council-2026-12-07-funds/DECISIONS.md` in
the main checkout). Money he may need goes in one of four goals by when it is needed. Each goal
has roles, each a SEBI category or an index, and each role a short list of funds:

- Debt and arbitrage roles rank by the last 12 months' return, among funds with 36 whole months
  of NAVs, no month that lost money, and a TER at or below their category's median. Debt rank
  persisted from one year to the next in the council's test, because cost and portfolio policy
  persist.
- Index roles take funds tracking the same index with a year of NAVs, cheapest TER first: funds
  tracking one index hold the same shares, so cost explains most of the gap between them, though
  each tracks it a little differently.
- Active small cap and flexi cap take funds with 60 whole months and a TER at or below their
  category's median, cheapest first. Their past returns are shown and never ranked on, since past
  returns did not predict the next period's rank in the test.

A held fund gets one verdict. An active equity fund is never sold for lagging. Every list and
verdict is worked out when read from the stored NAVs, TERs, lots and goals; nothing derived is
stored.

Money is Decimal throughout. A return is a fraction, 0.071 for 7.1%; a TER is percent a year, as
AMFI states it.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from itertools import pairwise

from alphapulse.funds.categories import SebiCategory
from alphapulse.funds.rolling import cagr, pays_out, percentile
from alphapulse.models.enums import FundBucket, SchemePlan, SchemeTaxClass

C = SebiCategory
B = FundBucket

# Goals. The emergency goal has no horizon: the money may be needed any day.
DEFAULT_HORIZON_YEARS: Mapping[FundBucket, Decimal | None] = {
    B.EMERGENCY: None,
    B.SHORT: Decimal(2),
    B.MEDIUM: Decimal(5),
    B.LONG: Decimal(10),
}
# The years a goal's horizon may take, lowest inclusive and highest exclusive. The long goal has
# no upper bound of its own, only the stored column's 60 years.
HORIZON_RANGE: Mapping[FundBucket, tuple[Decimal, Decimal | None]] = {
    B.SHORT: (Decimal("0.5"), Decimal(3)),
    B.MEDIUM: (Decimal(3), Decimal(7)),
    B.LONG: (Decimal(7), None),
}
MAX_HORIZON_YEARS = Decimal(60)
DAYS_A_YEAR = Decimal("365.25")
# Equity in a goal with fewer years left than this is a misfit.
EQUITY_FLOOR_YEARS = Decimal(3)
# The medium goal's equity share by years left, in percent: judgment, not evidence, and the
# screen says so. Equity comes from the long goal's index core, the rest from the short goal.
MEDIUM_EQUITY_BANDS: tuple[tuple[Decimal, Decimal, Decimal, Decimal], ...] = (
    (Decimal(3), Decimal(5), Decimal(30), Decimal(40)),
    (Decimal(5), Decimal(7), Decimal(50), Decimal(60)),
)

# History, in month ends read back from the latest.
LOOKBACK_MONTHS = 60
SAFE_MONTHS = 36
INDEX_MONTHS = 12
ACTIVE_MONTHS = 60
# A NAV that did not move over this many month ends is a placeholder, not a fund.
FLAT_MONTHS = 3
SHOW = 3
# An index fund this much dearer a year than the cheapest same-index peer is replaced.
INDEX_TER_GAP_PCT = Decimal("0.20")
# A quartile among fewer peers than this is not judged.
MIN_QUARTILE_PEERS = 8
QUARTILE = Decimal("0.25")

JUNK_NAME = re.compile(r"unclaimed|\bi\.?e\.?f\b|\bsegregated\b", re.IGNORECASE)
# Positive evidence of a growth option. "Cumulative" is an older name for it.
_GROWTH_WORD = re.compile(r"\b(growth|cumulative)\b", re.IGNORECASE)
# "Dividend Yield" names a category, not a payout.
_DIVIDEND_YIELD = re.compile(r"dividend\s+yield", re.IGNORECASE)


def growth_option(option: str | None, name: str) -> bool:
    """True only on positive evidence of a growth option: the option says growth and nothing of a
    payout, or, when AMFI states no option, the name does.
    """
    text = option if option is not None and option.strip() else _DIVIDEND_YIELD.sub("", name)
    return bool(_GROWTH_WORD.search(text)) and not pays_out(text)


ACTIVE_EQUITY = frozenset(
    {
        C.LARGE_CAP,
        C.LARGE_MID_CAP,
        C.MID_CAP,
        C.SMALL_CAP,
        C.MULTI_CAP,
        C.FLEXI_CAP,
        C.FOCUSED,
        C.VALUE,
        C.CONTRA,
        C.DIVIDEND_YIELD,
        C.ELSS,
    }
)
# Debt with credit exposure, which waits until credit quality is stored. Ultra short has no
# credit floor either: its tail losses in the council's data came from credit events.
CREDIT_EXPOSED = frozenset(
    {
        C.ULTRA_SHORT,
        C.CORPORATE_BOND,
        C.BANKING_PSU,
        C.SHORT_DURATION,
        C.LOW_DURATION,
        C.MEDIUM_DURATION,
        C.MEDIUM_LONG_DURATION,
        C.LONG_DURATION,
        C.DYNAMIC_BOND,
        C.DEBT_SECTORAL,
    }
)
# Debt categories whose rank persisted a year ahead (rank correlation +0.45 to +0.76).
PERSISTENT_DEBT = frozenset({C.OVERNIGHT, C.LIQUID, C.MONEY_MARKET})
# The goal a held scheme serves until he picks one.
DEFAULT_BUCKET: Mapping[SebiCategory, FundBucket] = {
    C.OVERNIGHT: B.EMERGENCY,
    C.LIQUID: B.EMERGENCY,
    C.MONEY_MARKET: B.SHORT,
    C.ULTRA_SHORT: B.SHORT,
    C.ARBITRAGE: B.SHORT,
    C.LOW_DURATION: B.SHORT,
    C.FLOATER: B.SHORT,
    C.SHORT_DURATION: B.SHORT,
    C.FIXED_TERM: B.SHORT,
    C.CONSERVATIVE_HYBRID: B.MEDIUM,
    C.EQUITY_SAVINGS: B.MEDIUM,
    C.BALANCED_ADVANTAGE: B.MEDIUM,
    C.MULTI_ASSET: B.MEDIUM,
    C.BALANCED_HYBRID: B.MEDIUM,
    C.CORPORATE_BOND: B.MEDIUM,
    C.BANKING_PSU: B.MEDIUM,
    C.MEDIUM_DURATION: B.MEDIUM,
    C.DYNAMIC_BOND: B.MEDIUM,
    C.DEBT_SECTORAL: B.MEDIUM,
    C.GILT: B.MEDIUM,
}


def default_bucket(category: SebiCategory | None) -> FundBucket:
    if category is None:
        return B.LONG
    return DEFAULT_BUCKET.get(category, B.LONG)


def horizon_problem(bucket: FundBucket, years: Decimal | None) -> str | None:
    """Why `years` cannot be the goal's horizon, or None."""
    if years is None:
        return None
    if bucket is B.EMERGENCY:
        return "The emergency goal has no horizon: its money may be needed any day."
    low, high = HORIZON_RANGE[bucket]
    if high is None:
        if not low <= years <= MAX_HORIZON_YEARS:
            return f"The {bucket.value} goal's horizon is from {low} to {MAX_HORIZON_YEARS} years."
    elif not low <= years < high:
        return f"The {bucket.value} goal's horizon is from {low} years and under {high} years."
    return None


def years_left(horizon: Decimal | None, set_on: date | None, today: date) -> Decimal | None:
    """The years left of a horizon set on `set_on`, to one place and never below zero. An assumed
    horizon, with no day set, does not count down.
    """
    if horizon is None:
        return None
    if set_on is None:
        return horizon
    gone = Decimal((today - set_on).days) / DAYS_A_YEAR
    return max(Decimal(0), horizon - gone).quantize(Decimal("0.1"))


def medium_equity_band(years: Decimal) -> tuple[Decimal, Decimal] | None:
    for low, high, share_low, share_high in MEDIUM_EQUITY_BANDS:
        if low <= years < high:
            return share_low, share_high
    return None


# The indices an index fund can be a same-index peer under. A fund is placed by its name only
# when the index stands alone in it: "Nifty 50 Equal Weight", "Nifty Next 50", "Nifty500
# Momentum 50" and other variants track another index, and an index fund the registry does not
# recognise is no one's peer.
class TrackedIndex(StrEnum):
    NIFTY_50 = "nifty_50"
    NIFTY_100 = "nifty_100"
    NIFTY_500 = "nifty_500"
    NIFTY_MIDCAP_150 = "nifty_midcap_150"


_INDEX_TOKENS = (
    (TrackedIndex.NIFTY_MIDCAP_150, re.compile(r"\bnifty midcap ?150\b")),
    (TrackedIndex.NIFTY_500, re.compile(r"\bnifty ?500\b")),
    (TrackedIndex.NIFTY_100, re.compile(r"\bnifty ?100\b")),
    (TrackedIndex.NIFTY_50, re.compile(r"\bnifty ?50\b")),
)
# Words that may follow the index in the name: the rest of "Index Fund - Direct Plan - Growth"
# or "- Payout of Income Distribution cum Capital Withdrawal (IDCW)".
_AFTER_WORDS = frozenset(
    {"index", "fund", "plan", "direct", "regular", "growth", "option", "idcw", "dividend"}
    | {"payout", "reinvestment", "of", "income", "distribution", "cum", "capital", "withdrawal"}
)
# Words before the index that make it a variant of another index.
_VARIANT_WORDS = frozenset({"elss", "tax", "saver", "equal", "weight", "etf", "fof"})


def tracked_index(name: str, category: SebiCategory | None) -> TrackedIndex | None:
    if category is not C.INDEX_FUND:
        return None
    text = " ".join(re.findall(r"[a-z0-9]+", name.casefold()))
    found = set()
    for index, token in _INDEX_TOKENS:
        for match in token.finditer(text):
            before = set(text[: match.start()].split())
            after = set(text[match.end() :].split())
            if after <= _AFTER_WORDS and not before & _VARIANT_WORDS:
                found.add(index)
    return found.pop() if len(found) == 1 else None


@dataclass(frozen=True)
class History:
    """A scheme's NAV at each month end, oldest first: the last NAV on or before the month end
    and at most 7 days older, else None. `first_nav` is its earliest stored NAV of all.
    """

    month_ends: tuple[date, ...]
    navs: tuple[Decimal | None, ...]
    first_nav: date | None

    @property
    def as_of(self) -> date:
        return self.month_ends[-1]

    @property
    def live(self) -> bool:
        return self.navs[-1] is not None

    @property
    def recent(self) -> bool:
        """A NAV at one of the last few month ends: a fund that is still running, though its
        latest NAV may be missing.
        """
        return any(nav is not None for nav in self.navs[-1 - FLAT_MONTHS :])

    def whole_months(self) -> int:
        """Monthly returns in the unbroken run of month ends that ends at the latest."""
        run = 0
        for nav in reversed(self.navs):
            if nav is None:
                break
            run += 1
        return max(0, run - 1)

    def back(self, months: int) -> Decimal | None:
        if months >= len(self.navs):
            return None
        return self.navs[-1 - months]

    def change(self, months: int) -> Decimal | None:
        """The return over the last `months` month ends."""
        end, start = self.navs[-1], self.back(months)
        if end is None or start is None:
            return None
        return end / start - 1

    def cagr(self, years: int) -> Decimal | None:
        end, start = self.navs[-1], self.back(12 * years)
        if end is None or start is None:
            return None
        return cagr(start, end, years)

    def losing_months(self, months: int) -> int:
        recent = self.navs[-1 - months :]
        return sum(
            1
            for before, after in pairwise(recent)
            if before is not None and after is not None and after < before
        )

    def worst_12_months(self) -> Decimal | None:
        """The lowest 12-month return over the unbroken run that ends at the latest."""
        start = len(self.navs) - 1 - self.whole_months()
        run = [nav for nav in self.navs[start:] if nav is not None]
        changes = [run[i] / run[i - 12] - 1 for i in range(12, len(run))]
        return min(changes) if changes else None

    def flat(self) -> bool:
        recent = self.navs[-FLAT_MONTHS:]
        return len(recent) == FLAT_MONTHS and None not in recent and len(set(recent)) == 1

    def gap(self, months: int) -> "Why | None":
        """Why the history cannot give `months` whole months, or None when it can."""
        if self.whole_months() >= months:
            return None
        needed_from = self.month_ends[-1 - months] if months < len(self.month_ends) else None
        if self.first_nav is not None and needed_from is not None and self.first_nav <= needed_from:
            return Why.NAV_HOLES
        return Why.SHORT_HISTORY


@dataclass(frozen=True)
class Fund:
    scheme_id: int
    amfi_code: int
    name: str
    amc: str
    plan: SchemePlan | None
    option: str | None
    category: SebiCategory | None
    history: History
    # The plan's own TER for the TER month, percent a year.
    ter_pct: Decimal | None
    # Kushagra's override, else the class the category gives.
    tax_class: SchemeTaxClass | None

    @property
    def index(self) -> TrackedIndex | None:
        return tracked_index(self.name, self.category)

    @property
    def growth(self) -> bool:
        return growth_option(self.option, self.name)

    @property
    def junk_name(self) -> bool:
        """Unclaimed, IEF or segregated, in the name or in AMFI's option text."""
        return bool(JUNK_NAME.search(f"{self.name} {self.option or ''}"))

    @property
    def junk(self) -> bool:
        return self.junk_name or self.history.flat()


class Why(StrEnum):
    """Why a fund in a role's categories is not on its list. The first that applies wins."""

    JUNK_NAME = "junk_name"
    FLAT_NAV = "flat_nav"
    NO_RECENT_NAV = "no_recent_nav"
    NAV_HOLES = "nav_holes"
    SHORT_HISTORY = "short_history"
    NO_TER = "no_ter"
    LOST_A_MONTH = "lost_a_month"
    TER_ABOVE_MEDIAN = "ter_above_median"
    TAX_CLASS = "tax_class"


# Missing data, rather than a failed test: the fund may pass once the data is stored.
WITHHELD = frozenset(
    {Why.NO_RECENT_NAV, Why.NAV_HOLES, Why.SHORT_HISTORY, Why.NO_TER, Why.TAX_CLASS}
)


class Ranking(StrEnum):
    RETURN = "return"
    INDEX_COST = "index_cost"
    COST = "cost"


@dataclass(frozen=True)
class Role:
    key: str
    categories: frozenset[SebiCategory]
    ranking: Ranking
    months: int
    index: TrackedIndex | None = None
    no_losing_month: bool = False
    ter_at_or_below_median: bool = False
    # Arbitrage is equity-taxed only with 65% in domestic equity, which its category does not
    # state, so a fund waits for Kushagra's tax class.
    needs_equity_class: bool = False
    optional: bool = False


def _safe(key: str, category: SebiCategory, *, needs_equity_class: bool = False) -> Role:
    return Role(
        key,
        frozenset({category}),
        Ranking.RETURN,
        SAFE_MONTHS,
        no_losing_month=True,
        ter_at_or_below_median=True,
        needs_equity_class=needs_equity_class,
    )


def _index(key: str, index: TrackedIndex) -> Role:
    return Role(key, frozenset({C.INDEX_FUND}), Ranking.INDEX_COST, INDEX_MONTHS, index=index)


ROLES: Mapping[str, Role] = {
    role.key: role
    for role in (
        _safe("overnight", C.OVERNIGHT),
        _safe("liquid", C.LIQUID),
        _safe("money_market", C.MONEY_MARKET),
        _safe("arbitrage", C.ARBITRAGE, needs_equity_class=True),
        _index("nifty_50", TrackedIndex.NIFTY_50),
        _index("nifty_100", TrackedIndex.NIFTY_100),
        _index("nifty_500", TrackedIndex.NIFTY_500),
        _index("nifty_midcap_150", TrackedIndex.NIFTY_MIDCAP_150),
        Role(
            "small_cap",
            frozenset({C.SMALL_CAP}),
            Ranking.COST,
            ACTIVE_MONTHS,
            ter_at_or_below_median=True,
        ),
        Role(
            "flexi_cap",
            frozenset({C.FLEXI_CAP}),
            Ranking.COST,
            ACTIVE_MONTHS,
            ter_at_or_below_median=True,
            optional=True,
        ),
    )
}


class Part(StrEnum):
    ALL = "all"
    EQUITY = "equity"
    SAFE = "safe"


BUCKET_ROLES: Mapping[FundBucket, tuple[tuple[Part, tuple[str, ...]], ...]] = {
    B.EMERGENCY: ((Part.ALL, ("overnight", "liquid")),),
    B.SHORT: ((Part.ALL, ("arbitrage", "money_market", "liquid")),),
    B.MEDIUM: (
        (Part.EQUITY, ("nifty_50", "nifty_100", "nifty_500")),
        (Part.SAFE, ("arbitrage", "money_market", "liquid")),
    ),
    B.LONG: (
        (
            Part.ALL,
            ("nifty_50", "nifty_100", "nifty_500", "nifty_midcap_150", "small_cap", "flexi_cap"),
        ),
    ),
}


def candidates(role: Role, funds: Iterable[Fund]) -> list[Fund]:
    """The running direct growth plans in the role's categories, and of its index. One whose
    latest NAV is missing is a candidate, so the list counts it as waiting for data.
    """
    return [
        f
        for f in funds
        if f.category in role.categories
        and f.plan is SchemePlan.DIRECT
        and f.growth
        and f.history.recent
        and (role.index is None or f.index is role.index)
    ]


def median_ter(category: SebiCategory, funds: Iterable[Fund]) -> Decimal | None:
    """The median TER of the category's live direct growth plans that have one, junk left out."""
    ters = sorted(
        f.ter_pct
        for f in funds
        if f.category is category
        and f.plan is SchemePlan.DIRECT
        and f.growth
        and f.history.live
        and not f.junk
        and f.ter_pct is not None
    )
    return percentile(ters, Decimal("0.5")) if ters else None


def why_not(role: Role, fund: Fund, median: Decimal | None) -> Why | None:
    history = fund.history
    if fund.junk_name:
        return Why.JUNK_NAME
    if history.flat():
        return Why.FLAT_NAV
    if not history.live:
        return Why.NO_RECENT_NAV
    if (gap := history.gap(role.months)) is not None:
        return gap
    if fund.ter_pct is None:
        return Why.NO_TER
    if role.no_losing_month and history.losing_months(role.months):
        return Why.LOST_A_MONTH
    if role.ter_at_or_below_median and (median is None or fund.ter_pct > median):
        return Why.TER_ABOVE_MEDIAN
    if role.needs_equity_class and fund.tax_class is not SchemeTaxClass.EQUITY_ORIENTED_FUND:
        return Why.TAX_CLASS
    return None


@dataclass(frozen=True)
class Listed:
    fund: Fund
    ter_pct: Decimal
    return_1y: Decimal | None
    cagr_3y: Decimal | None
    cagr_5y: Decimal | None
    worst_12_months: Decimal | None
    whole_months: int


def listed(fund: Fund, ter_pct: Decimal) -> Listed:
    history = fund.history
    return Listed(
        fund=fund,
        ter_pct=ter_pct,
        return_1y=history.change(12),
        cagr_3y=history.cagr(3),
        cagr_5y=history.cagr(5),
        worst_12_months=history.worst_12_months(),
        whole_months=history.whole_months(),
    )


def _order(role: Role, row: Listed) -> tuple[Decimal, Decimal, str]:
    one_year = row.return_1y if row.return_1y is not None else Decimal("-Infinity")
    match role.ranking:
        case Ranking.RETURN:
            return -one_year, row.ter_pct, row.fund.name
        case Ranking.INDEX_COST:
            return row.ter_pct, -one_year, row.fund.name
        case Ranking.COST:
            return row.ter_pct, Decimal(0), row.fund.name


@dataclass(frozen=True)
class RoleList:
    role: Role
    # Every fund that passed, in order. The screen shows the first `SHOW`.
    passed: tuple[Listed, ...]
    # Funds that pass every test but wait for Kushagra's tax class, in the same order.
    awaiting_tax_class: tuple[Listed, ...]
    left_out: Mapping[Why, int]
    candidates: int
    median_ter_pct: Decimal | None

    @property
    def shown(self) -> tuple[Listed, ...]:
        return self.passed[:SHOW]

    @property
    def withheld(self) -> int:
        return sum(n for why, n in self.left_out.items() if why in WITHHELD)


def role_list(role: Role, funds: Sequence[Fund]) -> RoleList:
    category = next(iter(role.categories))
    median = median_ter(category, funds) if role.ter_at_or_below_median else None
    found = candidates(role, funds)
    passed, waiting, left_out = [], [], Counter[Why]()
    for fund in found:
        why = why_not(role, fund, median)
        if why is None and fund.ter_pct is not None:
            passed.append(listed(fund, fund.ter_pct))
        elif why is not None:
            left_out[why] += 1
            if why is Why.TAX_CLASS and fund.ter_pct is not None:
                waiting.append(listed(fund, fund.ter_pct))
    return RoleList(
        role=role,
        passed=tuple(sorted(passed, key=lambda row: _order(role, row))),
        awaiting_tax_class=tuple(sorted(waiting, key=lambda row: _order(role, row))),
        left_out=dict(left_out),
        candidates=len(found),
        median_ter_pct=median,
    )


def role_lists(funds: Sequence[Fund]) -> dict[str, RoleList]:
    return {key: role_list(role, funds) for key, role in ROLES.items()}


# Verdicts on his funds.
class FundVerdict(StrEnum):
    KEEP = "keep"
    SWITCH_TO_DIRECT = "switch_to_direct"
    REPLACE_CHEAPER = "replace_cheaper"
    EXIT_MISFIT = "exit_misfit"
    CONSOLIDATE = "consolidate"
    WITHHELD = "withheld"


SELLS = frozenset(
    {FundVerdict.SWITCH_TO_DIRECT, FundVerdict.REPLACE_CHEAPER, FundVerdict.EXIT_MISFIT}
)
# The order verdicts are listed and their sales planned in, so each sale's tax counts the
# allowance the sales before it use.
VERDICT_ORDER: tuple[FundVerdict, ...] = (
    FundVerdict.EXIT_MISFIT,
    FundVerdict.REPLACE_CHEAPER,
    FundVerdict.SWITCH_TO_DIRECT,
    FundVerdict.CONSOLIDATE,
    FundVerdict.KEEP,
    FundVerdict.WITHHELD,
)


class FundReason(StrEnum):
    UNMAPPED_CATEGORY = "unmapped_category"
    # The latest CAS import blocked the holding or did not list it, so its units may be stale.
    CAS_NOT_RECONCILED = "cas_not_reconciled"
    NO_NAV = "no_nav"
    LOTS_DO_NOT_ADD_UP = "lots_do_not_add_up"
    JUNK = "junk"
    FLAT_NAV = "flat_nav"
    SECTORAL_THEMATIC = "sectoral_thematic"
    CREDIT_RISK = "credit_risk"
    EQUITY_TOO_SOON = "equity_too_soon"
    REGULAR_PLAN = "regular_plan"
    NO_DIRECT_TWIN = "no_direct_twin"
    TWIN_IS_GROWTH = "twin_is_growth"
    CREDIT_NOT_STORED = "credit_not_stored"
    NOT_JUDGED = "not_judged"
    INDEX_UNKNOWN = "index_unknown"
    NO_TER = "no_ter"
    NO_PEER = "no_peer"
    INDEX_DEARER = "index_dearer"
    INDEX_CHEAP_ENOUGH = "index_cheap_enough"
    SHORT_HISTORY = "short_history"
    NOT_GROWTH = "not_growth"
    FEW_PEERS = "few_peers"
    DEBT_BOTTOM_QUARTILE = "debt_bottom_quartile"
    DESTINATION_PENDING = "destination_pending"
    DEBT_RANK_FINE = "debt_rank_fine"
    ARBITRAGE_FITS = "arbitrage_fits"
    ACTIVE_EQUITY = "active_equity"
    ELSS_NO_NEW_MONEY = "elss_no_new_money"
    # Consolidation: the kept fund had the lower TER, the higher 12-month return in a debt
    # category whose rank persists, or, with TERs tied or unknown, the larger holding.
    SAME_CATEGORY = "same_category"
    SAME_CATEGORY_RETURN = "same_category_return"
    SAME_CATEGORY_LARGER = "same_category_larger"


@dataclass(frozen=True)
class Held:
    """One scheme he holds in one folio, as the rule reads it."""

    account_id: int
    fund: Fund
    bucket: FundBucket
    years_left: Decimal | None
    value: Decimal
    # The direct plan of the same scheme on AMFI's TER line, and its TER month's gap, for a
    # regular plan.
    direct_twin: Fund | None = None
    regular_less_direct_pct: Decimal | None = None
    # False when its transactions do not add up, so its units and tax are not known.
    lots_ok: bool = True
    # False when the latest CAS import blocked it or left it out, so its units may be stale.
    cas_ok: bool = True


@dataclass(frozen=True)
class Judged:
    verdict: FundVerdict
    reason: FundReason
    peer: Fund | None = None
    ter_gap_pct: Decimal | None = None
    # Further things the verdict could not judge or must say, such as the fund's credit quality.
    also: tuple[FundReason, ...] = ()
    figures: Mapping[str, Decimal] = field(default_factory=dict)


def _equity(fund: Fund) -> bool:
    if fund.category in ACTIVE_EQUITY or fund.category is C.SECTORAL_THEMATIC:
        return True
    # Every index the registry recognises is an Indian equity index, whatever tax class AMFI's
    # heading gives the fund.
    if fund.index is not None:
        return True
    return (
        fund.category in (C.INDEX_FUND, C.ETF)
        and fund.tax_class is SchemeTaxClass.EQUITY_ORIENTED_FUND
    )


def _unjudged(fund: Fund) -> FundReason | None:
    """Why the rule cannot say whether the fund itself suits its goal."""
    category = fund.category
    if category in CREDIT_EXPOSED:
        return FundReason.CREDIT_NOT_STORED
    if category is C.INDEX_FUND and fund.index is None:
        return FundReason.INDEX_UNKNOWN
    if category in ACTIVE_EQUITY or category in PERSISTENT_DEBT or category is C.ARBITRAGE:
        return None
    if category is C.INDEX_FUND:
        return None
    return FundReason.NOT_JUDGED


def _cheapest(lists: Mapping[str, RoleList], index: TrackedIndex) -> Listed | None:
    role = next(r for r in ROLES.values() if r.index is index)
    found = lists.get(role.key)
    return found.passed[0] if found is not None and found.passed else None


def _twin(held: Held) -> Fund | None:
    """The held regular plan's direct twin when it can take the money: a live direct plan of the
    same scheme and AMC, not junk, and a growth plan when the held plan is one.
    """
    twin = held.direct_twin
    if (
        twin is None
        or twin.plan is not SchemePlan.DIRECT
        or twin.amc != held.fund.amc
        or not twin.history.live
        or twin.junk
    ):
        return None
    if held.fund.growth and not twin.growth:
        return None
    return twin


def _destination(held: Held, lists: Mapping[str, RoleList]) -> Fund | None:
    """The top fund of the goal's list for the held fund's category, other than itself."""
    for _, keys in BUCKET_ROLES[held.bucket]:
        for key in keys:
            if held.fund.category not in ROLES[key].categories:
                continue
            found = lists.get(key)
            passed = found.passed if found is not None else ()
            return next(
                (row.fund for row in passed if row.fund.scheme_id != held.fund.scheme_id), None
            )
    return None


def _debt_quartile(held: Held, funds: Sequence[Fund], lists: Mapping[str, RoleList]) -> Judged:
    fund = held.fund
    history = fund.history
    # A payout plan's NAV drops at each payout, so its return is not the fund's return.
    if not fund.growth:
        return Judged(FundVerdict.WITHHELD, FundReason.NOT_GROWTH)
    if history.gap(SAFE_MONTHS) is not None:
        return Judged(FundVerdict.WITHHELD, FundReason.SHORT_HISTORY)
    peers = [
        f
        for f in funds
        if f.category is fund.category
        and f.plan is SchemePlan.DIRECT
        and f.growth
        and not f.junk
        and f.history.gap(SAFE_MONTHS) is None
    ]
    if fund not in peers:
        peers.append(fund)
    if len(peers) < MIN_QUARTILE_PEERS:
        return Judged(
            FundVerdict.WITHHELD, FundReason.FEW_PEERS, figures={"peers": Decimal(len(peers))}
        )
    one = sorted(change for f in peers if (change := f.history.change(12)) is not None)
    three = sorted(change for f in peers if (change := f.history.change(36)) is not None)
    cut_one, cut_three = percentile(one, QUARTILE), percentile(three, QUARTILE)
    mine_one, mine_three = history.change(12), history.change(36)
    figures = {"cut_1y": cut_one, "cut_3y": cut_three, "peers": Decimal(len(peers))}
    if mine_one is not None and mine_three is not None:
        figures |= {"return_1y": mine_one, "return_3y": mine_three}
        if mine_one <= cut_one and mine_three <= cut_three:
            destination = _destination(held, lists)
            return Judged(
                FundVerdict.REPLACE_CHEAPER,
                FundReason.DEBT_BOTTOM_QUARTILE,
                peer=destination,
                also=() if destination is not None else (FundReason.DESTINATION_PENDING,),
                figures=figures,
            )
    return Judged(FundVerdict.KEEP, FundReason.DEBT_RANK_FINE, figures=figures)


def judge(held: Held, funds: Sequence[Fund], lists: Mapping[str, RoleList]) -> Judged:
    """The verdict on one holding, before duplicates within a goal are looked at."""
    fund = held.fund
    category = fund.category
    # Units a newer statement disagrees with, or cannot confirm, size no switch, sale or tax.
    if not held.cas_ok:
        return Judged(FundVerdict.WITHHELD, FundReason.CAS_NOT_RECONCILED)
    if category is None:
        return Judged(FundVerdict.WITHHELD, FundReason.UNMAPPED_CATEGORY)
    if not held.lots_ok:
        return Judged(FundVerdict.WITHHELD, FundReason.LOTS_DO_NOT_ADD_UP)
    if not fund.history.live:
        return Judged(FundVerdict.WITHHELD, FundReason.NO_NAV)
    if fund.junk_name:
        return Judged(FundVerdict.WITHHELD, FundReason.JUNK)
    if fund.history.flat():
        return Judged(FundVerdict.WITHHELD, FundReason.FLAT_NAV)
    if category is C.SECTORAL_THEMATIC:
        return Judged(FundVerdict.EXIT_MISFIT, FundReason.SECTORAL_THEMATIC)
    if category is C.CREDIT_RISK:
        return Judged(FundVerdict.EXIT_MISFIT, FundReason.CREDIT_RISK)
    years = held.years_left if held.years_left is not None else Decimal(0)
    if _equity(fund) and years < EQUITY_FLOOR_YEARS:
        return Judged(
            FundVerdict.EXIT_MISFIT, FundReason.EQUITY_TOO_SOON, figures={"years_left": years}
        )
    # He is on the new tax regime, so no new money goes into any ELSS plan, regular or direct.
    if category is C.ELSS:
        return Judged(FundVerdict.KEEP, FundReason.ELSS_NO_NEW_MONEY)
    unjudged = _unjudged(fund)
    also = () if unjudged is None else (unjudged,)
    if fund.plan is SchemePlan.REGULAR:
        twin = _twin(held)
        if twin is None:
            return Judged(FundVerdict.WITHHELD, FundReason.NO_DIRECT_TWIN, also=also)
        if not fund.growth and twin.growth:
            also = (*also, FundReason.TWIN_IS_GROWTH)
        return Judged(
            FundVerdict.SWITCH_TO_DIRECT,
            FundReason.REGULAR_PLAN,
            peer=twin,
            ter_gap_pct=held.regular_less_direct_pct,
            also=also,
        )
    if unjudged is not None:
        return Judged(FundVerdict.WITHHELD, unjudged)
    if category is C.INDEX_FUND and fund.index is not None:
        if fund.ter_pct is None:
            return Judged(FundVerdict.WITHHELD, FundReason.NO_TER)
        cheapest = _cheapest(lists, fund.index)
        if cheapest is None:
            return Judged(FundVerdict.WITHHELD, FundReason.NO_PEER)
        gap = fund.ter_pct - cheapest.ter_pct
        if gap >= INDEX_TER_GAP_PCT and cheapest.fund.scheme_id != fund.scheme_id:
            return Judged(
                FundVerdict.REPLACE_CHEAPER,
                FundReason.INDEX_DEARER,
                peer=cheapest.fund,
                ter_gap_pct=gap,
            )
        return Judged(
            FundVerdict.KEEP, FundReason.INDEX_CHEAP_ENOUGH, peer=cheapest.fund, ter_gap_pct=gap
        )
    if category in PERSISTENT_DEBT:
        return _debt_quartile(held, funds, lists)
    if category is C.ARBITRAGE:
        return Judged(FundVerdict.KEEP, FundReason.ARBITRAGE_FITS)
    return Judged(FundVerdict.KEEP, FundReason.ACTIVE_EQUITY)


def _peer_key(fund: Fund) -> object:
    return fund.index if fund.category is C.INDEX_FUND else fund.category


_LOWEST = Decimal("-Infinity")
_HIGHEST = Decimal("Infinity")


def _consolidation(keeper: Fund, other: Fund) -> tuple[FundReason, dict[str, Decimal]]:
    """Why `keeper` stays rather than `other`, and the figures that say so."""
    if keeper.category in PERSISTENT_DEBT:
        mine, theirs = other.history.change(12), keeper.history.change(12)
        if mine is not None and theirs is not None and theirs > mine:
            return FundReason.SAME_CATEGORY_RETURN, {"return_1y": mine, "peer_return_1y": theirs}
    if keeper.ter_pct is not None and other.ter_pct is not None and keeper.ter_pct < other.ter_pct:
        return FundReason.SAME_CATEGORY, {}
    return FundReason.SAME_CATEGORY_LARGER, {}


def _strength(holdings: Sequence[Held], members: Sequence[int]) -> tuple[Decimal, ...]:
    """A scheme's place among kept schemes of one group, strongest lowest."""
    fund = holdings[members[0]].fund
    value = sum((holdings[i].value for i in members), Decimal(0))
    ter = fund.ter_pct if fund.ter_pct is not None else _HIGHEST
    one_year = fund.history.change(12) if fund.category in PERSISTENT_DEBT else None
    return (-(one_year if one_year is not None else _LOWEST), ter, -value)


def judge_all(
    holdings: Sequence[Held], funds: Sequence[Fund], lists: Mapping[str, RoleList]
) -> list[Judged]:
    """Each holding's verdict. Of two kept schemes of one category (one index for index funds) in
    one goal, the weaker stops taking new money; nothing is sold for it. Two folios of one scheme
    are one fund. In a debt category whose rank persists the higher 12-month return stays;
    elsewhere the cheaper TER; then the larger holding. No ELSS takes new money, so ELSS is never
    a keeper.
    """
    judged = [judge(held, funds, lists) for held in holdings]
    groups: dict[tuple[FundBucket, object], dict[int, list[int]]] = {}
    for i, (held, verdict) in enumerate(zip(holdings, judged, strict=True)):
        if verdict.verdict is FundVerdict.KEEP and held.fund.category is not C.ELSS:
            key = (held.bucket, _peer_key(held.fund))
            groups.setdefault(key, {}).setdefault(held.fund.scheme_id, []).append(i)
    for schemes in groups.values():
        if len(schemes) < 2:
            continue
        keeper_id = min(schemes, key=lambda scheme_id: _strength(holdings, schemes[scheme_id]))
        keeper = holdings[schemes[keeper_id][0]].fund
        for scheme_id, members in schemes.items():
            if scheme_id == keeper_id:
                continue
            reason, figures = _consolidation(keeper, holdings[members[0]].fund)
            for i in members:
                judged[i] = Judged(FundVerdict.CONSOLIDATE, reason, peer=keeper, figures=figures)
    return judged


# When to act on a verdict that sells.
class WhenKind(StrEnum):
    NOW = "now"
    # Sell `units_now` now, the oldest units, and the rest from `on`.
    SPLIT = "split"
    AFTER = "after"
    NEXT_ALLOWANCE = "next_allowance"
    STOP_NEW_MONEY = "stop_new_money"
    NOTHING = "nothing"
    TAX_UNKNOWN = "tax_unknown"


class WaitFor(StrEnum):
    LOCK = "lock"
    LONG_TERM = "long_term"
    EXIT_LOAD = "exit_load"
    ALLOWANCE = "allowance"


# Fund units are stated to 3 places; a part sale is rounded down to them.
UNIT_PLACES = Decimal("0.001")


@dataclass(frozen=True)
class SaleOption:
    """Selling every unit free to sell on one day, as the tax preview works it."""

    on: date
    # What the sale adds to the year's tax, after set-off; None when it cannot be worked out.
    tax: Decimal | None
    # None when no exit load schedule is entered: the load is unknown and counts as nothing.
    load: Decimal | None
    # What has happened by this day that selling today would miss.
    wait_for: tuple[WaitFor, ...] = ()

    @property
    def cost(self) -> Decimal | None:
        if self.tax is None:
            return None
        return self.tax + (self.load if self.load is not None else Decimal(0))


@dataclass(frozen=True)
class SaleLot:
    """One lot's part of selling every unit today, oldest first, as a redemption takes them."""

    units: Decimal
    # After the exit load.
    gain: Decimal
    # For a short-term lot at a gain, the day it turns long-term.
    long_term_on: date | None
    # Its gain falls under the yearly allowance (a long-term equity fund gain).
    in_allowance: bool
    locked_until: date | None


@dataclass(frozen=True)
class SaleFacts:
    """Selling every unit today and on the days that might cost less, from the tax preview."""

    now: SaleOption
    later: tuple[SaleOption, ...]
    lots: tuple[SaleLot, ...]
    # What is left of this financial year's allowance; None when none applies or it is unknown.
    allowance_left: Decimal | None
    next_allowance_on: date


@dataclass(frozen=True)
class When:
    kind: WhenKind
    # The day to sell on, or for a split the day the rest can go.
    on: date | None = None
    wait_for: tuple[WaitFor, ...] = ()
    # For a split, the oldest units to sell now.
    units_now: Decimal | None = None
    # What staying in the costlier plan or fund costs over the years left, against the tax.
    cost_of_staying: Decimal | None = None
    # What waiting saves against selling every unit today.
    saving: Decimal | None = None


def next_allowance(today: date) -> date:
    """1 April after today: the start of the next financial year and its allowance."""
    return date(today.year if today.month < 4 else today.year + 1, 4, 1)


def _cheapest_later(facts: SaleFacts, now: Decimal) -> SaleOption | None:
    """The day that costs least, the earliest of equals, when it costs less than today."""
    found = [o for o in facts.later if o.cost is not None and o.cost < now]
    return min(found, key=lambda o: (o.cost, o.on)) if found else None


def _part(lot: SaleLot, gain: Decimal) -> Decimal:
    """The units of `lot` whose gain comes to `gain`, rounded down."""
    return (lot.units * gain / lot.gain).quantize(UNIT_PLACES, ROUND_DOWN)


def allowance_units(lots: Sequence[SaleLot], allowance: Decimal) -> Decimal:
    """The oldest units whose long-term gain fits `allowance`, stopping at the first lot that is
    locked, short-term at a gain, or taxed outside the allowance.
    """
    units, left = Decimal(0), allowance
    for lot in lots:
        if lot.locked_until is not None:
            break
        if lot.gain <= 0:
            units += lot.units
            continue
        if lot.long_term_on is not None or not lot.in_allowance:
            break
        if lot.gain <= left:
            units += lot.units
            left -= lot.gain
            continue
        units += _part(lot, left)
        break
    return units


def free_now(
    lots: Sequence[SaleLot], allowance: Decimal | None, next_allowance_on: date
) -> tuple[Decimal, date | None, tuple[WaitFor, ...]]:
    """The oldest units that can go now with no more tax than waiting would bring (at a loss,
    long-term inside the allowance, or taxed the same whenever sold), the day the rest can go,
    and what they wait for. A redemption takes the oldest units first, so the first lot that
    must wait holds back every lot after it.
    """
    units = Decimal(0)
    left = allowance
    rest: list[tuple[date, WaitFor]] = []
    blocked = False
    for lot in lots:
        if not blocked:
            if lot.locked_until is not None or lot.long_term_on is not None:
                blocked = True
            elif lot.gain <= 0 or not lot.in_allowance:
                units += lot.units
                continue
            elif left is not None and lot.gain <= left:
                units += lot.units
                left -= lot.gain
                continue
            else:
                if left is not None and left > 0:
                    units += _part(lot, left)
                blocked = True
        if lot.locked_until is not None:
            rest.append((lot.locked_until, WaitFor.LOCK))
        elif lot.long_term_on is not None:
            rest.append((lot.long_term_on, WaitFor.LONG_TERM))
        elif lot.gain > 0 and lot.in_allowance:
            rest.append((next_allowance_on, WaitFor.ALLOWANCE))
    on = max((day for day, _ in rest), default=None)
    return units, on, tuple(dict.fromkeys(why for _, why in rest))


def _exit(facts: SaleFacts, now: Decimal) -> When:
    """An exit sells what can go now and says when the rest can go: one recent lot does not hold
    back the whole holding.
    """
    total = sum((lot.units for lot in facts.lots), Decimal(0))
    locked = any(lot.locked_until is not None for lot in facts.lots)
    if not locked and (now <= 0 or _cheapest_later(facts, now) is None):
        return When(WhenKind.NOW)
    units, on, waits = free_now(facts.lots, facts.allowance_left, facts.next_allowance_on)
    if units >= total or on is None:
        return When(WhenKind.NOW)
    if units <= 0:
        return When(WhenKind.AFTER, on, waits)
    return When(WhenKind.SPLIT, on, waits, units_now=units)


def when(
    judged: Judged, held: Held, facts: SaleFacts | None, today: date, years_left: Decimal | None
) -> When:
    if judged.verdict is FundVerdict.CONSOLIDATE or judged.reason is FundReason.ELSS_NO_NEW_MONEY:
        return When(WhenKind.STOP_NEW_MONEY)
    if judged.verdict not in SELLS:
        return When(WhenKind.NOTHING)
    if judged.verdict is FundVerdict.REPLACE_CHEAPER and judged.peer is None:
        # Nowhere to move the money to yet.
        return When(WhenKind.STOP_NEW_MONEY)
    now = facts.now.cost if facts is not None else None
    if facts is None or now is None:
        return When(WhenKind.TAX_UNKNOWN)
    if judged.verdict is FundVerdict.EXIT_MISFIT:
        return _exit(facts, now)
    if now <= 0:
        return When(WhenKind.NOW)
    yearly = None
    if judged.ter_gap_pct is not None:
        yearly = held.value * judged.ter_gap_pct / 100
    best = _cheapest_later(facts, now)
    if best is not None and best.cost is not None:
        saving = now - best.cost
        waiting = Decimal(0)
        if yearly is not None:
            # What the costlier plan or fund costs while he waits.
            waiting = yearly * Decimal((best.on - today).days) / DAYS_A_YEAR
        allowance = facts.allowance_left
        if saving > waiting and WaitFor.ALLOWANCE in best.wait_for:
            # Waiting for next year's allowance must not waste what is left of this year's: the
            # oldest units that fit it go now, the rest from 1 April.
            units = Decimal(0)
            if allowance is not None and allowance > 0:
                units = allowance_units(facts.lots, allowance)
            if units > 0:
                return When(WhenKind.SPLIT, best.on, best.wait_for, units_now=units)
            if best.on == facts.next_allowance_on:
                return When(WhenKind.NEXT_ALLOWANCE, best.on, best.wait_for, saving=saving)
        if saving > waiting:
            return When(WhenKind.AFTER, best.on, best.wait_for, saving=saving)
    if judged.reason is FundReason.DEBT_BOTTOM_QUARTILE:
        # Debt bought from April 2023 is taxed at the slab whenever sold.
        return When(WhenKind.NOW)
    staying = None
    if yearly is not None and years_left is not None:
        staying = yearly * years_left
    if judged.verdict is FundVerdict.SWITCH_TO_DIRECT and staying is not None and staying > now:
        return When(WhenKind.NOW, cost_of_staying=staying)
    # Selling costs more than it saves: keep the units and send no new money.
    return When(WhenKind.STOP_NEW_MONEY, cost_of_staying=staying)
