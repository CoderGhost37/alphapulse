"""Every enumeration the schema stores.

Columns typed with these enums are VARCHAR plus a CHECK constraint (see `alphapulse.db.Base`),
so adding a value is a migration that swaps one constraint, not an `ALTER TYPE`.
"""

from enum import StrEnum


class AssetClass(StrEnum):
    """What a listed instrument tracks. Funds are schemes, so they have no value here."""

    EQUITY = "equity"
    GOLD = "gold"
    SILVER = "silver"


class AccountKind(StrEnum):
    DEMAT = "demat"
    FOLIO = "folio"


class SchemePlan(StrEnum):
    DIRECT = "direct"
    REGULAR = "regular"


class FundBucket(StrEnum):
    """What money in a mutual fund is for, by when it is needed: the fund rule's four goals."""

    EMERGENCY = "emergency"
    SHORT = "short"
    MEDIUM = "medium"
    LONG = "long"


class Source(StrEnum):
    """Who asserted a ledger or price fact."""

    AMFI = "amfi"
    UPSTOX = "upstox"
    GROWW = "groww"
    CAS = "cas"
    MANUAL = "manual"
    SIP_ESTIMATE = "sip_estimate"
    WORLD_BANK = "world_bank"
    IMF = "imf"
    MOSPI = "mospi"
    NSE_INDICES = "nse_indices"
    FRED = "fred"
    SEBI = "sebi"
    RBI = "rbi"
    PIB = "pib"
    # A corporate actions file Kushagra downloaded from nseindia.com and uploaded.
    NSE_FILE = "nse_file"


class Provider(StrEnum):
    """An external service the worker holds a login session for."""

    UPSTOX = "upstox"
    GROWW = "groww"


class LoginStatus(StrEnum):
    """What the latest check found about a provider's login."""

    OK = "ok"
    # Works, and expires within 14 days.
    EXPIRING = "expiring"
    EXPIRED = "expired"
    # The provider answered 401 or 403: replaced, revoked or never valid.
    REJECTED = "rejected"
    # Groww refused to log in with the approval key, which may want a click on its keys page.
    NEEDS_APPROVAL = "needs_approval"
    # No login file, or no setting naming one.
    MISSING = "missing"
    # The file cannot be read, or does not hold a JWT with an expiry.
    UNREADABLE = "unreadable"
    # The provider did not answer whether the login works: a network error, 429 or 5xx.
    UNCONFIRMED = "unconfirmed"


class TransactionType(StrEnum):
    BUY = "buy"
    SELL = "sell"
    SWITCH_IN = "switch_in"
    SWITCH_OUT = "switch_out"
    DIVIDEND_REINVESTMENT = "dividend_reinvestment"


class CashFlowKind(StrEnum):
    """Money that moves without units moving. Buys and sells are transactions."""

    DIVIDEND = "dividend"
    CHARGE = "charge"


class CorporateActionType(StrEnum):
    SPLIT = "split"
    BONUS = "bonus"
    DEMERGER = "demerger"


class Timeframe(StrEnum):
    DAY = "day"
    MINUTE_15 = "15m"
    MINUTE_5 = "5m"
    MINUTE_1 = "1m"


class JobTrigger(StrEnum):
    SCHEDULED = "scheduled"
    RETRY = "retry"
    MANUAL = "manual"


class JobStatus(StrEnum):
    """Where a run is in its life. `alphapulse.jobs.ledger.NEXT` lists the legal moves."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class MarketDayKind(StrEnum):
    """How a day departs from the regular Monday to Friday session."""

    HOLIDAY = "holiday"
    SPECIAL_SESSION = "special_session"


class MacroFrequency(StrEnum):
    """How often a macro series has a value. A period is named by its first day. Years and
    quarters count from the series' `year_start_month`.
    """

    ANNUAL = "annual"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"


class SectorBasis(StrEnum):
    """Why an instrument sits in its sector."""

    # The sector follows from NSE's industry with no judgement.
    INDUSTRY = "industry"
    # A name rule proposed it. Kushagra confirms or changes it.
    NAME_RULE = "name_rule"
    # Kushagra set it. Imports leave it alone.
    MANUAL = "manual"


class CapCategory(StrEnum):
    """SEBI's market-cap category for a rank on AMFI's list: 1 to 100 large, 101 to 250 mid,
    251 on small (Master Circular for Mutual Funds, clause 3.9.1).
    """

    LARGE = "large"
    MID = "mid"
    SMALL = "small"


class HistoryWindowStatus(StrEnum):
    """Where one AMFI history download window is. A failed window is retried on the next run."""

    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class ThemeGeography(StrEnum):
    """Where a theme acts."""

    GLOBAL = "global"
    INDIA = "india"


class ThemeDriver(StrEnum):
    """The kind of macro force behind a theme."""

    RATES = "rates"
    INFLATION = "inflation"
    GROWTH = "growth"
    COMMODITY = "commodity"
    CURRENCY = "currency"
    TRADE = "trade"
    FISCAL = "fiscal"
    REGULATION = "regulation"
    GEOPOLITICS = "geopolitics"
    WEATHER = "weather"


class ThemeDirection(StrEnum):
    UP = "up"
    DOWN = "down"


class ThemeHorizon(StrEnum):
    """How long Kushagra expects a theme to matter."""

    UNDER_6_MONTHS = "under_6_months"
    MONTHS_6_TO_18 = "6_to_18_months"
    OVER_18_MONTHS = "over_18_months"


class ThemeStage(StrEnum):
    """Where a theme is in its own life, as Kushagra reads it."""

    EMERGING = "emerging"
    UNDERWAY = "underway"
    MATURE = "mature"
    FADING = "fading"


class ThemeStatus(StrEnum):
    """Only an active theme counts. A retired one is kept with its evidence."""

    ACTIVE = "active"
    RETIRED = "retired"


class ExtractionStatus(StrEnum):
    """Where one extraction run is. `sending` is written before the request goes out, so a run
    found in it after a crash may have been billed and is never sent again by itself.
    """

    QUEUED = "queued"
    SENDING = "sending"
    DONE = "done"
    FAILED = "failed"


class ExtractionOutcome(StrEnum):
    """Why a run ended as it did. Only `proposals` carries themes."""

    PROPOSALS = "proposals"
    EMPTY = "empty"
    API_ERROR = "api_error"
    INCOMPLETE = "incomplete"
    REFUSAL = "refusal"
    MALFORMED = "malformed"
    SCHEMA_INVALID = "schema_invalid"
    # Nothing was sent: this month's spend plus the run's reservation would pass the cap.
    OVER_CAP = "over_cap"
    # Nothing was sent: the document is no longer marked as safe to send.
    NOT_SENDABLE = "not_sendable"
    # Nothing was sent: the request is above the input size its rates and reservation cover.
    TOO_LONG = "too_long"
    # Sent, but no answer was recorded. OpenAI may have billed it, so its reservation counts.
    NO_ANSWER = "no_answer"


class ProposalStatus(StrEnum):
    AWAITING_REVIEW = "awaiting_review"
    AUTO_REJECTED = "auto_rejected"
    # Kushagra made it a new theme.
    ACCEPTED = "accepted"
    # Kushagra added its quotes to a theme that already existed.
    ADDED_TO_THEME = "added_to_theme"
    REJECTED = "rejected"


class Factor(StrEnum):
    """The funnel's seven sector factors in plan order, built or not. Every scoring table's
    CHECK holds all seven, so building a later factor needs no migration.
    """

    MACRO_TAILWIND = "macro_tailwind"
    ACTIVITY_ACCELERATION = "activity_acceleration"
    EARNINGS_MOMENTUM = "earnings_momentum"
    RELATIVE_STRENGTH = "relative_strength"
    VALUATION = "valuation"
    BREADTH = "breadth"
    FOREIGN_FLOWS = "foreign_flows"


class FactorRunStatus(StrEnum):
    """What one factor gave in one research run."""

    NOT_BUILT = "not_built"
    SCORED = "scored"
    TOO_FEW = "too_few"
    NO_SPREAD = "no_spread"


class ScaleRule(StrEnum):
    """How a scored factor's scale was found."""

    MAD = "mad"
    MEAN_AD = "mean_ad"
    # Scored against each sector's own history: every sector has its own scale and its own
    # rule, MAD or mean AD, which its value's inputs name.
    PER_SECTOR = "per_sector"


class ZKind(StrEnum):
    """What a factor's Z compares a sector with."""

    ACROSS_SECTORS = "across_sectors"
    OWN_HISTORY = "own_history"


class ValueStatus(StrEnum):
    """What one sector's value of one built factor gave in a research run."""

    SCORED = "scored"
    UNSCORED = "unscored"
    SKIPPED = "skipped"
    MISSING = "missing"


class SectorStage(StrEnum):
    """Whether a sector's move against the Nifty 500 has started, from its RS trend, RS momentum
    and the weeks its RS trend has been above 1. See `alphapulse.scoring.stage`.
    """

    NOT_STARTED = "not_started"
    STARTING = "starting"
    JUST_STARTED = "just_started"
    UNDERWAY = "underway"
    FADING = "fading"


class UpstoxSegment(StrEnum):
    NSE_EQ = "NSE_EQ"
    NSE_INDEX = "NSE_INDEX"


class StatementBasis(StrEnum):
    """Whose accounts a statement covers: the group's, or the listed company's alone."""

    CONSOLIDATED = "consolidated"
    STANDALONE = "standalone"


class PeriodKind(StrEnum):
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class Statement(StrEnum):
    INCOME = "income"
    BALANCE_SHEET = "balance_sheet"
    CASH_FLOW = "cash_flow"


class FundamentalLine(StrEnum):
    """A line of a statement in crore. Upstox sends a short summary and, for a year, a full
    statement of line items. Summary lines keep Upstox's own key; line items are its label in
    snake case. The two disagree in places (ABREL's Mar 2024 summary revenue is 1,148.71 crore,
    its total revenue line 4,570.01), so neither stands in for the other.
    """

    # Income summary.
    REVENUE = "revenue"
    OPERATING_PROFIT = "operating_profit"
    NET_PROFIT = "net_profit"
    # Income line items. "Revenue" is total revenue less other income.
    REVENUE_FROM_OPERATIONS = "revenue_from_operations"
    OTHER_INCOME = "other_income"
    TOTAL_REVENUE = "total_revenue"
    TOTAL_EXPENSES = "total_expenses"
    PROFIT_BEFORE_TAX = "profit_before_tax"
    TAX = "tax"
    PROFIT_AFTER_TAX = "profit_after_tax"
    # Balance sheet summary.
    TOTAL_ASSET = "total_asset"
    TOTAL_LIABILITY = "total_liability"
    # Balance sheet line items. "Equity Capital" is total equity, total assets less
    # total_liability, not share capital.
    NON_CURRENT_ASSETS = "non_current_assets"
    CURRENT_ASSETS = "current_assets"
    TOTAL_ASSETS = "total_assets"
    CURRENT_LIABILITIES = "current_liabilities"
    NET_CURRENT_ASSET = "net_current_asset"
    NON_CURRENT_LIABILITIES = "non_current_liabilities"
    EQUITY_CAPITAL = "equity_capital"
    TOTAL_EQUITY_AND_LIABILITIES = "total_equity_and_liabilities"
    # Cash flow summary.
    OPERATING = "operating"
    INVESTING = "investing"
    FINANCING = "financing"
    # Cash flow line items, with PROFIT_BEFORE_TAX, which can differ from the income line.
    INCOME_BEFORE_WC_CHANGES = "income_before_wc_changes"
    CHANGE_IN_ASSETS = "change_in_assets"
    CHANGE_IN_LIABILITIES = "change_in_liabilities"
    CHANGE_IN_WC = "change_in_wc"
    CASH_FLOW_FROM_OPERATIONS = "cash_flow_from_operations"
    CASH_FLOW_FROM_INVESTING = "cash_flow_from_investing"
    CASH_FLOW_FROM_FINANCING = "cash_flow_from_financing"
    TOTAL_CASH_FLOW = "total_cash_flow"
    CASH_START_OF_YEAR = "cash_start_of_year"
    CASH_END_OF_YEAR = "cash_end_of_year"


class PerShareLine(StrEnum):
    """An income statement line item in rupees per share, not crore."""

    EPS_BASIC = "eps_basic"
    EPS_DILUTED = "eps_diluted"


class ListedAction(StrEnum):
    """A corporate action as Upstox's feed names it, for any listed company. Only bonuses and
    splits change the share count EPS is stated on; the ledger's `CorporateActionType` is the
    subset Kushagra confirms against his own lots.
    """

    DIVIDEND = "dividend"
    BONUS = "bonus"
    SPLIT = "split"
    RIGHTS = "rights"


class Holder(StrEnum):
    """A holder category of Upstox's quarterly shareholding pattern."""

    PROMOTERS = "promoters"
    FII = "fii"
    OTHER_DII = "other_dii"
    MUTUAL_FUNDS = "mutual_funds"
    RETAIL_AND_OTHER = "retail_and_other"


class CandidateState(StrEnum):
    """Where a company Kushagra started researching stands. A shortlisted company he has not
    started is screened, which is worked out when read and never stored.
    """

    RESEARCHING = "researching"
    CANDIDATE = "candidate"
    WATCHLIST = "watchlist"
    REJECTED = "rejected"


class ReportRating(StrEnum):
    """The bucket a broker's own rating word falls in. The word is kept as typed beside it."""

    BUY = "buy"
    # Add or accumulate.
    ADD = "add"
    # Hold or neutral.
    HOLD = "hold"
    REDUCE = "reduce"
    SELL = "sell"
    NOT_RATED = "not_rated"


class ReportFigureKind(StrEnum):
    """What a cited figure of a research report states. Thesis points, risks, Tier B KPIs and
    management guidance will be later kinds.
    """

    RATING = "rating"
    TARGET = "target"
    ESTIMATE = "estimate"


class EstimateMetric(StrEnum):
    """A broker's estimate for one fiscal year. EPS is in rupees, the others in crore."""

    REVENUE = "revenue"
    EBITDA = "ebitda"
    PAT = "pat"
    EPS = "eps"


class TaxAssetClass(StrEnum):
    """What a tax rule applies to. Gains on these are taxed by different sections and holding
    periods, so the sell preview reads the class of the instrument or scheme sold.
    """

    # Listed equity shares sold with STT paid.
    LISTED_EQUITY_SHARE = "listed_equity_share"
    EQUITY_ORIENTED_FUND = "equity_oriented_fund"
    # A debt-oriented fund, the "specified mutual fund" of section 50AA.
    SPECIFIED_DEBT_FUND = "specified_debt_fund"
    # A fund that is neither equity-oriented nor specified, by whether its units are listed.
    OTHER_FUND_LISTED = "other_fund_listed"
    OTHER_FUND_UNLISTED = "other_fund_unlisted"
    GOLD_SILVER_ETF = "gold_silver_etf"


class TaxTerm(StrEnum):
    SHORT = "short"
    LONG = "long"


class ExitLoadUnit(StrEnum):
    """How a scheme document states an exit load's holding period."""

    DAYS = "days"
    MONTHS = "months"


class TaxRateKind(StrEnum):
    PERCENT = "percent"
    # The investor's own income-tax slab rate.
    SLAB = "slab"


class TaxRuleStatus(StrEnum):
    """Whether a rule was confirmed from a cited official page. A rule that needs review is
    shown but never used to estimate tax.
    """

    VERIFIED = "verified"
    NEEDS_REVIEW = "needs_review"


class SchemeTaxClass(StrEnum):
    """The tax class of a mutual fund scheme: a fund `TaxAssetClass`, or needs review when its
    SEBI category alone does not settle it.
    """

    EQUITY_ORIENTED_FUND = "equity_oriented_fund"
    SPECIFIED_DEBT_FUND = "specified_debt_fund"
    OTHER_FUND_LISTED = "other_fund_listed"
    OTHER_FUND_UNLISTED = "other_fund_unlisted"
    GOLD_SILVER_ETF = "gold_silver_etf"
    NEEDS_REVIEW = "needs_review"


class TaxResidency(StrEnum):
    RESIDENT = "resident"
    NON_RESIDENT = "non_resident"


class TaxRegime(StrEnum):
    NEW = "new"
    OLD = "old"


class WatchlistBook(StrEnum):
    """The book a watched name would be bought into, which decides the rules it is offered. A
    rule names the book it is for too.
    """

    LONG_TERM = "long_term"
    SHORT_TERM = "short_term"


class WatchlistOrigin(StrEnum):
    """How a name joined the watchlist. A candidate name leaves it only from the candidate board."""

    CANDIDATE = "candidate"
    MANUAL = "manual"


class NewsSource(StrEnum):
    """Where a news item came from: Upstox's news for an instrument, or one official RSS feed."""

    UPSTOX = "upstox"
    SEBI = "sebi"
    RBI_PRESS_RELEASES = "rbi_press_releases"
    RBI_NOTIFICATIONS = "rbi_notifications"
    PIB_PRESS_RELEASES = "pib_press_releases"


class FlowParticipant(StrEnum):
    """Who bought and sold in the cash market, as NSE groups them."""

    FII = "fii"
    DII = "dii"


class RuleCondition(StrEnum):
    """What a rule looks for in a name's daily bars. The parameters are in `rules.conditions`."""

    PRICE_CROSS = "price_cross"
    NEAR_52W = "near_52w"
    DRAWDOWN = "drawdown"
    EMA_CROSS = "ema_cross"
    RSI_REENTRY = "rsi_reentry"
    MACD_CROSS = "macd_cross"
    VOLUME_SPIKE = "volume_spike"


class RuleScope(StrEnum):
    """The names a rule watches: one instrument, or each name on the watchlist (in the rule's
    book), held in an open lot, or in research or candidate state on the candidate board.
    """

    INSTRUMENT = "instrument"
    WATCHLIST = "watchlist"
    HOLDINGS = "holdings"
    CANDIDATES = "candidates"


class RuleCadence(StrEnum):
    """When a rule is evaluated. Live rules wait for the feed (main plan items 26 and 28)."""

    END_OF_DAY = "end_of_day"


class AlertTrigger(StrEnum):
    CONDITION = "condition"
    STOP = "stop"


class RulePhase(StrEnum):
    """Where a rule stands for one name: armed to fire, fired and waiting for its condition to
    clear, or cleared but inside its cooldown.
    """

    ARMED = "armed"
    FIRED = "fired"
    COOLING_DOWN = "cooling_down"


class SuggestionKind(StrEnum):
    """What a suggestion was built from: a rule's event, a data-health check such as a failed
    job or an Upstox token near its expiry, a month of fund holdings ingested, or an alert on a
    holding or a Today buy (`alphapulse.alerts`).
    """

    RULE = "rule"
    DATA_HEALTH = "data_health"
    FUND_PICKS = "fund_picks"
    ALERT = "alert"


class SuggestionState(StrEnum):
    """Where Kushagra left a suggestion. Only an open or snoozed one moves (`suggestions.store`)."""

    OPEN = "open"
    # Out of the way until `snoozed_until`, then shown as open again.
    SNOOZED = "snoozed"
    DISMISSED = "dismissed"
    # Kushagra acted on it or the app verified its resolution.
    ACTED = "acted"


class NotificationChannel(StrEnum):
    """Where a suggestion is sent."""

    IN_APP = "in_app"
    TELEGRAM = "telegram"
    # Kushagra's Grok Bot routine, through a signed webhook (`alphapulse.grok`).
    GROK_BOT = "grok_bot"


class NotificationStatus(StrEnum):
    DELIVERED = "delivered"
    FAILED = "failed"


class SchemeChangeStatus(StrEnum):
    """What one fund scheme did with a stock against the previous month, as the mutual fund
    consensus build judged it on split-adjusted share counts. The app never judges it again.
    """

    ADDED = "added"
    INCREASED = "increased"
    REDUCED = "reduced"
    REMOVED = "removed"
    HELD = "held"


class PlanAction(StrEnum):
    """One line of a stored fund picks plan, as `picks.method` named it on build day."""

    SELL = "sell"
    TRIM = "trim"
    BUY = "buy"
    ADD = "add"
    HOLD = "hold"
    KEEP = "keep"


class PlanSizing(StrEnum):
    """How a planned buy was sized. A plan is built only when every buy is priced."""

    SHARES = "shares"
    BELOW_ONE_SHARE = "below_one_share"


class PlanTaxRefusal(StrEnum):
    """Why a planned sale has no tax estimate. `trades`: its trades are missing or do not match
    Groww, so uploading them fixes it. `lot`: a lot or a rule cannot be estimated, or the lots
    do not add up, and the reason says what to fix.
    """

    TRADES = "trades"
    LOT = "lot"


class PlanHoldWhy(StrEnum):
    """Why a held pick is left as it is, as `picks.method.HoldWhy` says. A plan has no unpriced
    holding, so `no_price` never appears.
    """

    WITHIN_BAND = "within_band"
    UNDER_ONE_SHARE = "under_one_share"
