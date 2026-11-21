"""Score the base list and pick a draft portfolio. Pure functions, no files.

The draft is mechanical on purpose, so every pick can be traced to numbers on the
Shortlist tab. It is a starting point for judgment, not a recommendation.
"""

import dataclasses

PORTFOLIO_SIZE = 20
# The funnel's 30% sector cap, in names of an equal-weight 20.
MAX_PER_INDUSTRY_GROUP = 6
# A composite built from fewer metrics says too little about the company.
MIN_METRICS = 4
# A small category puts thinly held stocks in its top 25. The draft wants names many managers own.
MIN_SCHEMES_PCT = 10.0


@dataclasses.dataclass(frozen=True)
class Candidate:
    isin: str
    schemes_pct: float
    average_weight: float
    net_buyer_share: float | None
    composite_z: float | None
    metrics_used: int
    industry_group: str
    foreign: bool


@dataclasses.dataclass(frozen=True)
class Scored:
    candidate: Candidate
    ownership: float
    fundamentals: float | None
    combined: float | None
    verdict: str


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
    rated = {c.isin: c.composite_z for c in candidates if c.composite_z is not None and c.metrics_used >= MIN_METRICS}
    quality = _percentiles(rated)
    out = []
    for c in candidates:
        parts = [breadth[c.isin], conviction[c.isin]] + ([flow[c.isin]] if c.isin in flow else [])
        ownership = sum(parts) / len(parts)
        fundamentals = quality.get(c.isin)
        if c.foreign:
            verdict = "Not eligible: listed abroad"
        elif c.schemes_pct < MIN_SCHEMES_PCT:
            verdict = f"Screened out: held by under {MIN_SCHEMES_PCT:.0f}% of schemes"
        elif c.composite_z is None:
            verdict = "Not scored: no fundamentals on file"
        elif c.metrics_used < MIN_METRICS:
            verdict = f"Not scored: only {c.metrics_used} metrics available"
        elif c.composite_z < 0:
            verdict = "Screened out: below its sector's median on fundamentals"
        else:
            verdict = "Eligible"
        combined = None if fundamentals is None else (ownership + fundamentals) / 2
        out.append(Scored(c, ownership, fundamentals, combined, verdict))
    return out


def pick(scored: list[Scored]) -> list[Scored]:
    """The top eligible names by combined score, with no industry group above its cap."""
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
    return chosen
