from dataclasses import dataclass


@dataclass(frozen=True)
class EquityKey:
    isin: str

    def wire(self) -> str:
        return f"NSE_EQ|{self.isin}"


@dataclass(frozen=True)
class IndexKey:
    """An index. `name` is the key's suffix in Upstox's spelling, such as `Nifty 500`, and
    `segment` its exchange's index segment.
    """

    name: str
    segment: str = "NSE_INDEX"

    def wire(self) -> str:
        return f"{self.segment}|{self.name}"


UpstoxKey = EquityKey | IndexKey
