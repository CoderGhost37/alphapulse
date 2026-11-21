"""Month-on-month changes and cross-scheme totals over parsed holdings. Pure functions, no files."""

import dataclasses
import re
from collections import Counter, defaultdict

ADDED, INCREASED, REDUCED, REMOVED, HELD = "Added", "Increased", "Reduced", "Removed", "Held"
STATUSES = [ADDED, INCREASED, REDUCED, REMOVED, HELD]
# A quantity that moves less than this is rounding or a stray lot, not a decision.
QUANTITY_TOLERANCE = 0.01
# Without quantities, weight is the only signal, and price moves shift it. Below this it stays Held.
WEIGHT_TOLERANCE_PP = 0.25


@dataclasses.dataclass(frozen=True)
class Position:
    category: str
    amc: str
    scheme: str
    isin: str
    weight_pct: float
    quantity: float | None
    value_lakh: float | None


@dataclasses.dataclass(frozen=True)
class Stock:
    isin: str
    name: str
    industry: str
    foreign: bool


SchemeKey = tuple[str, str]


def _name_key(name: str) -> str:
    return re.sub(r"\b(limited|ltd|the)\b|[^a-z0-9]", "", name.lower())


def stock_table(rows: list[dict[str, str]]) -> dict[str, Stock]:
    """One name and one industry per ISIN: the spelling most schemes use."""
    names: dict[str, Counter[str]] = defaultdict(Counter)
    industries: dict[str, Counter[str]] = defaultdict(Counter)
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    foreign: dict[str, bool] = {}
    for row in rows:
        names[row["isin"]][row["name"]] += 1
        industry = row["industry"].strip()
        if industry:
            industries[row["isin"]][industry.casefold()] += 1
            spellings[industry.casefold()][industry] += 1
        foreign[row["isin"]] = row["foreign"] == "1"

    def industry_of(isin: str) -> str:
        if not industries[isin]:
            return ""
        return _display(spellings[industries[isin].most_common(1)[0][0]])

    return {isin: Stock(isin, counts.most_common(1)[0][0], industry_of(isin), foreign[isin]) for isin, counts in names.items()}


def _display(spellings: Counter[str]) -> str:
    """The most common spelling that is not all capitals, so "IT - Software" wins over "IT - SOFTWARE"."""
    mixed = [(count, text) for text, count in spellings.items() if text != text.upper()]
    return max(mixed)[1] if mixed else spellings.most_common(1)[0][0].title()


def positions(rows: list[dict[str, str]]) -> dict[SchemeKey, dict[str, Position]]:
    out: dict[SchemeKey, dict[str, Position]] = defaultdict(dict)
    for row in rows:
        out[(row["category"], row["scheme"])][row["isin"]] = Position(
            row["category"],
            row["amc"],
            row["scheme"],
            row["isin"],
            float(row["weight_pct"]),
            float(row["quantity"]) if row["quantity"] else None,
            float(row["value_lakh"]) if row["value_lakh"] else None,
        )
    return out


def renamed_isins(previous: list[dict[str, str]], current: list[dict[str, str]]) -> dict[str, str]:
    """Old ISIN to new ISIN for a company whose ISIN changed, as after a face-value split.

    Such a company would otherwise show as removed by every holder and added by every holder.
    """
    old = {row["isin"]: _name_key(row["name"]) for row in previous}
    new = {row["isin"]: _name_key(row["name"]) for row in current}
    gone = {name: isin for isin, name in old.items() if isin not in new}
    arrived = {name: isin for isin, name in new.items() if isin not in old}
    return {gone[name]: arrived[name] for name in gone.keys() & arrived.keys() if name}


def corporate_action_ratios(
    previous: dict[SchemeKey, dict[str, Position]], current: dict[SchemeKey, dict[str, Position]]
) -> dict[str, float]:
    """Per ISIN, the share-count multiple that most holders show at once, as after a split or bonus."""
    ratios: dict[str, list[float]] = defaultdict(list)
    for key, held in current.items():
        for isin, now in held.items():
            before = previous.get(key, {}).get(isin)
            if before and before.quantity and now.quantity:
                ratios[isin].append(now.quantity / before.quantity)
    out = {}
    for isin, values in ratios.items():
        if len(values) < 3:
            continue
        values.sort()
        median = values[len(values) // 2]
        if abs(median - 1) <= 0.05:
            continue
        agreeing = sum(1 for v in values if abs(v / median - 1) <= 0.005)
        if agreeing / len(values) >= 0.7:
            out[isin] = median
    return out


def classify(before: Position | None, now: Position | None, share_multiple: float = 1.0) -> str:
    if before is None:
        return ADDED
    if now is None:
        return REMOVED
    if before.quantity and now.quantity:
        change = now.quantity / (before.quantity * share_multiple) - 1
        if change > QUANTITY_TOLERANCE:
            return INCREASED
        if change < -QUANTITY_TOLERANCE:
            return REDUCED
        return HELD
    change_pp = now.weight_pct - before.weight_pct
    if change_pp > WEIGHT_TOLERANCE_PP:
        return INCREASED
    if change_pp < -WEIGHT_TOLERANCE_PP:
        return REDUCED
    return HELD


def scheme_changes(
    previous: dict[SchemeKey, dict[str, Position]],
    current: dict[SchemeKey, dict[str, Position]],
    share_multiples: dict[str, float],
) -> dict[SchemeKey, dict[str, str]]:
    """Status of every stock in every scheme that has both months. A scheme with one month has no entry."""
    out: dict[SchemeKey, dict[str, str]] = {}
    for key, held in current.items():
        if key not in previous:
            continue
        before = previous[key]
        out[key] = {
            isin: classify(before.get(isin), held.get(isin), share_multiples.get(isin, 1.0)) for isin in held.keys() | before.keys()
        }
    return out
