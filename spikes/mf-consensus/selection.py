"""Score the base list and pick a draft portfolio. Pure functions, no files.

The draft is mechanical on purpose, so every pick can be traced to numbers on the
Shortlist tab. It is given only when the data is complete: while any stock that clears
the ownership screen lacks a metric its sector's set weighs, there is no draft at all,
because a ranking that leaves out the stocks it cannot measure misleads.
"""

import dataclasses

PORTFOLIO_SIZE = 20
# The funnel's 30% sector cap, in names of an equal-weight 20.
MAX_PER_INDUSTRY_GROUP = 6
# A small category puts thinly held stocks in its top 25. The draft wants names many managers own.
MIN_SCHEMES_PCT = 10.0
WAITING = "Waiting for data"


@dataclasses.dataclass(frozen=True)
class Candidate:
    isin: str
    schemes_pct: float
    average_weight: float
    net_buyer_share: float | None
    # The app's within-sector score, or None when it has no fundamentals for the stock.
    composite_z: float | None
    # Tier A metrics the sector's set weighs, and those of them with no score, each with its reason.
    required: int
    missing: tuple[str, ...]
    industry_group: str
    foreign: bool

    @property
    def complete(self) -> bool:
        # Zero required metrics means the app said nothing about the stock, which is not completeness.
        return self.composite_z is not None and self.required > 0 and not self.missing


@dataclasses.dataclass(frozen=True)
class Scored:
    candidate: Candidate
    ownership: float
    fundamentals: float | None
    combined: float | None
    verdict: str


@dataclasses.dataclass(frozen=True)
class Draft:
    picks: list[Scored]
    # Stocks that clear the ownership screen but lack a metric. Any of them withholds the draft.
    waiting: list[Scored]


def _percentiles(values: dict[str, float]) -> dict[str, float]:
    """Each key's share of the other values it beats or ties, 0 to 100."""
    ordered = sorted(values.values())
    count = len(ordered)
    if count < 2:
        return dict.fromkeys(values, 50.0)
    return {key: 100 * sum(1 for other in ordered if other <= value) / count for key, value in values.items()}


def score(candidates: list[Candidate]) -> list[Scored]:
    breadth = _percentiles({c.isin: c.schemes_pct for c in candidates})
    conviction = _percentiles({c.isin: c.average_weight for c in candidates})
    flow = _percentiles({c.isin: c.net_buyer_share for c in candidates if c.net_buyer_share is not None})
    quality = _percentiles({c.isin: c.composite_z for c in candidates if c.complete and c.composite_z is not None})
    out = []
    for c in candidates:
        parts = [breadth[c.isin], conviction[c.isin]] + ([flow[c.isin]] if c.isin in flow else [])
        ownership = sum(parts) / len(parts)
        fundamentals = quality.get(c.isin)
        if c.foreign:
            verdict = "Not eligible: listed abroad"
        elif c.schemes_pct < MIN_SCHEMES_PCT:
            verdict = f"Screened out: held by under {MIN_SCHEMES_PCT:.0f}% of schemes"
        elif c.required == 0:
            verdict = f"{WAITING}: no fundamentals on file"
        elif not c.complete:
            verdict = f"{WAITING}: {len(c.missing)} of {c.required} metrics missing"
        elif c.composite_z < 0:
            verdict = "Screened out: below its sector's median on fundamentals"
        else:
            verdict = "Eligible"
        combined = None if fundamentals is None else (ownership + fundamentals) / 2
        out.append(Scored(c, ownership, fundamentals, combined, verdict))
    return out


def draft(scored: list[Scored]) -> Draft:
    """The top eligible names by combined score, with no industry group above its cap.

    No names at all while a stock that clears the ownership screen is waiting for data.
    """
    waiting = sorted((s for s in scored if s.verdict.startswith(WAITING)), key=lambda s: (-s.candidate.schemes_pct, s.candidate.isin))
    if waiting:
        return Draft([], waiting)
    chosen: list[Scored] = []
    per_group: dict[str, int] = {}
    eligible = sorted((s for s in scored if s.verdict == "Eligible"), key=lambda s: (-(s.combined or 0), s.candidate.isin))
    for s in eligible:
        group = s.candidate.industry_group
        if per_group.get(group, 0) >= MAX_PER_INDUSTRY_GROUP:
            continue
        chosen.append(s)
        per_group[group] = per_group.get(group, 0) + 1
        if len(chosen) == PORTFOLIO_SIZE:
            break
    return Draft(chosen, [])
