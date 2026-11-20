"""The market indices the Market screen's strip shows, fetched by the daily bars job.

Each is stored in `index_bar` under its code, like the Nifty 500, and nothing else reads it:
sector scoring and the backtest read the Nifty 500 by name. Upstox's NSE instruments file names
the NSE ones (19 Nov 2026). The Sensex is a BSE index, and the instruments AlphaPulse keeps are
NSE's, so its key is taken as given; its daily history goes back to 3 Jan 2000 (21 Nov 2026).
"""

from dataclasses import dataclass

from alphapulse.upstox.keys import IndexKey


@dataclass(frozen=True)
class MarketIndex:
    code: str
    name: str
    key: IndexKey


NIFTY_50 = MarketIndex("NIFTY 50", "Nifty 50", IndexKey("Nifty 50"))
SENSEX = MarketIndex("SENSEX", "BSE Sensex", IndexKey("SENSEX", "BSE_INDEX"))
INDIA_VIX = MarketIndex("INDIA VIX", "India VIX", IndexKey("India VIX"))
MARKET_INDICES = (
    NIFTY_50,
    SENSEX,
    MarketIndex("NIFTY BANK", "Nifty Bank", IndexKey("Nifty Bank")),
    MarketIndex("NIFTY MIDCAP 150", "Nifty Midcap 150", IndexKey("NIFTY MIDCAP 150")),
    MarketIndex("NIFTY SMALLCAP 250", "Nifty Smallcap 250", IndexKey("NIFTY SMLCAP 250")),
    INDIA_VIX,
)
