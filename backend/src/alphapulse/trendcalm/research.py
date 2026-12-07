"""What the council's research found about each rule, in the page's words.

Every figure the page works out comes from the app's own record. These sentences carry the
research lab's figures instead, measured once on an export of the same prices: on 27 Nov 2026
for Trend 20 and on 7 Dec 2026 for Midcap Trend 20. Each says where its figure comes from. A
row changes only when the research is done again.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from alphapulse.trendcalm.rule import MIDCAP20, TREND20


@dataclass(frozen=True)
class Notes:
    """Sentences the page shows beside what each qualifies. None where a rule has none."""

    # Beside the exact rule: what the pool is.
    pool: str | None = None
    # Beside the members.
    members: str | None = None
    # Beside the record's headline figures.
    record: str | None = None
    # Beside the record's worst fall, wherever the page states it.
    fall: str | None = None


@dataclass(frozen=True)
class Findings:
    notes: Notes
    # Caveats of the record, each group placed among the record's own by `backtest.caveats`:
    # after the line on missing companies, after the line on tax, and where falls are named.
    survivors: tuple[str, ...]
    tax: tuple[str, ...]
    falls: tuple[str, ...]


_MIDCAP_FALLS = (
    "Since 2012 the replay's worst fall was about 35% on these dates (about 50% on the worst "
    "timing). The record leaves out 2008: the same rule fell about 72% then, and the real "
    "Midcap 150 fell 73%."
)

FINDINGS: Mapping[str, Findings] = {
    TREND20.key: Findings(
        Notes(),
        survivors=(
            "Measured on 27 Nov 2026: a copy of NSE's Nifty200 Momentum 30 index built on the "
            "200 most traded of today's members made about 25% a year from August 2020, where "
            "the real index made about 15%, no more than the Nifty 500. Read every figure here "
            "with that gap in mind.",
        ),
        tax=(),
        falls=(
            "Nothing in the rule limits how far the book can fall. Selling when the market "
            "broke its trend, and stop-losses, were tested on 27 Nov 2026 and cost more than "
            "they saved.",
        ),
    ),
    MIDCAP20.key: Findings(
        Notes(
            pool="Ranks 101 to 300 by traded value among eligible stocks of today's Nifty 500. "
            "It picks by liquidity, not by NSE's midcap list, so it can hold a large company "
            "that trades little. About 8 of its 20 stocks are usually in Trend 20 too.",
            members="About 8 of its 20 stocks are usually in Trend 20 too; each rule counts "
            "your whole Groww book as its own.",
            record="Research replay from May 2012, May and November reviews, sold and taxed: "
            "30.6% a year. A random 20 of the same stocks: 23.1%. The real Nifty Midcap 150: "
            "17.7% (before tax). Trend 20 over the same years: 24.8%. The record on this page "
            "runs about 2 points higher, because it ranks what each stock traded on the prices "
            "of the day, where the research used today's adjusted prices.",
            fall=_MIDCAP_FALLS,
        ),
        survivors=(
            "Today's survivors flatter this slice by about 5 to 6 points a year since 2012. "
            "Expect much less than the replay.",
            "Over six review dates its lead over a random 20 matched Trend 20's (about 10.7 "
            "against 10.6 points a year). On the May and November dates it was smaller (7.5 "
            "against 10.2).",
            "In 2022-26 the replay beat a random 20 by about 10 points a year, but NSE's real "
            "midcap momentum index trailed its parent (13.9% against 14.4%). Trend 20 shows "
            "the same gap. Trust the recent replay least.",
            "The record starts in May 2012, when this pool first held nearly 200 stocks (179 "
            "then, 200 from May 2016).",
        ),
        tax=(
            "The record assumes this rule has your whole ₹1.25 lakh long-term allowance; you "
            "have one allowance across your Groww book.",
        ),
        falls=(_MIDCAP_FALLS,),
    ),
}
