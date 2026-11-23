"""Headline market indices tracked by the daily bars job, live feed and market strip.

Nifty 50 is the only tracked headline index. The Nifty 500 remains a separate internal
research benchmark, with its own daily bars and universe membership.
"""

from dataclasses import dataclass

from alphapulse.upstox.keys import IndexKey


@dataclass(frozen=True)
class MarketIndex:
    code: str
    name: str
    key: IndexKey


NIFTY_50 = MarketIndex("NIFTY 50", "Nifty 50", IndexKey("Nifty 50"))
MARKET_INDICES = (NIFTY_50,)
