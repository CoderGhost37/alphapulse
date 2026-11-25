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


def share_change(before: Position, now: Position, share_multiple: float = 1.0) -> float | None:
    """The change in share count as a fraction, adjusted for a split or bonus. None without both counts."""
    if before.quantity and now.quantity:
        return now.quantity / (before.quantity * share_multiple) - 1
    return None


def classify(before: Position | None, now: Position | None, share_multiple: float = 1.0) -> str:
    if before is None:
        return ADDED
    if now is None:
        return REMOVED
    change = share_change(before, now, share_multiple)
    if change is not None:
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


def fund_consensus(
    month: str,
    previous_month: str | None,
    current: dict[SchemeKey, dict[str, Position]],
    previous: dict[SchemeKey, dict[str, Position]],
    changes: dict[SchemeKey, dict[str, str]],
    stocks: dict[str, Stock],
    ranked_tabs: list[str],
    expected: dict[str, int],
) -> dict[str, object]:
    """The month as AlphaPulse ingests it (`fund-consensus-<month>.json`, format 1): every stock a
    ranked scheme held in either month, so the previous month's ranking follows from this file
    alone, with the ISIN renames already applied to `previous`.
    """
    now = {key: held for key, held in current.items() if key[0] in ranked_tabs}
    before = {key: held for key, held in previous.items() if key[0] in ranked_tabs} if previous_month else {}
    compared = [key for key in changes if key[0] in ranked_tabs]
    holders: dict[str, list[Position]] = defaultdict(list)
    earlier: dict[str, list[Position]] = defaultdict(list)
    for key, held in now.items():
        for isin, p in held.items():
            holders[isin].append(p)
    for key, held in before.items():
        for isin, p in held.items():
            earlier[isin].append(p)
    all_value = sum(p.value_lakh or 0 for held in now.values() for p in held.values())
    rows = []
    for isin in sorted(holders.keys() | earlier.keys()):
        held = holders.get(isin, [])
        counts = Counter(changes[key][isin] for key in compared if isin in changes[key])
        value = sum(p.value_lakh or 0 for p in held)
        stock = stocks[isin]
        rows.append(
            {
                "isin": isin,
                "name": stock.name,
                "industry": stock.industry,
                "foreign": stock.foreign,
                "total_weight_pct": f"{sum(p.weight_pct for p in held):.4f}",
                "schemes": len(held),
                "amcs": len({p.amc for p in held}),
                "value_crore": f"{value / 100:.2f}",
                "share_pct": f"{100 * value / all_value if all_value else 0.0:.4f}",
                "added": counts.get(ADDED, 0),
                "increased": counts.get(INCREASED, 0),
                "reduced": counts.get(REDUCED, 0),
                "removed": counts.get(REMOVED, 0),
                "previous_total_weight_pct": f"{sum(p.weight_pct for p in earlier.get(isin, [])):.4f}" if previous_month else None,
                "previous_schemes": len(earlier.get(isin, [])) if previous_month else None,
            }
        )
    return {
        "format": 1,
        "month": month,
        "previous_month": previous_month,
        "schemes_read": len(now),
        "schemes_expected": sum(expected.get(tab, 0) for tab in ranked_tabs),
        "schemes_compared": len(compared),
        "stocks": rows,
    }


def _weight(position: Position | None) -> str | None:
    return None if position is None else f"{position.weight_pct:.4f}"


def scheme_change_document(
    month: str,
    previous_month: str,
    current: dict[SchemeKey, dict[str, Position]],
    previous: dict[SchemeKey, dict[str, Position]],
    changes: dict[SchemeKey, dict[str, str]],
    share_multiples: dict[str, float],
    stocks: dict[str, Stock],
    ranked_tabs: list[str],
    expected: dict[str, int],
    equity_amcs: set[str],
) -> dict[str, object]:
    """The month scheme by scheme as AlphaPulse ingests it (`fund-scheme-changes-<month>.json`,
    format 1): every scheme of every equity category read in both months, with each stock it held
    in either month, its status and both weights.
    """
    schemes = []
    for key in sorted(changes):
        rows = []
        for isin in sorted(changes[key]):
            before, now = previous[key].get(isin), current[key].get(isin)
            change = share_change(before, now, share_multiples.get(isin, 1.0)) if before and now else None
            rows.append(
                {
                    "isin": isin,
                    "status": changes[key][isin].lower(),
                    "previous_weight_pct": _weight(before),
                    "weight_pct": _weight(now),
                    "shares_change_pct": None if change is None else f"{100 * change:.4f}",
                }
            )
        amc = next(iter(current[key].values())).amc
        schemes.append({"category": key[0], "amc": amc, "scheme": key[1], "diversified": key[0] in ranked_tabs, "changes": rows})
    isins = sorted({isin for held in changes.values() for isin in held})
    return {
        "format": 1,
        "month": month,
        "previous_month": previous_month,
        "schemes_expected": sum(expected.values()),
        "amcs_not_compared": sorted(equity_amcs - {scheme["amc"] for scheme in schemes}),
        "stocks": [{"isin": isin, "name": stocks[isin].name, "industry": stocks[isin].industry, "foreign": stocks[isin].foreign} for isin in isins],
        "schemes": schemes,
    }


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
