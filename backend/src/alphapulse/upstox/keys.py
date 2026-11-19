from dataclasses import dataclass


@dataclass(frozen=True)
class EquityKey:
    isin: str

    def wire(self) -> str:
        return f"NSE_EQ|{self.isin}"


@dataclass(frozen=True)
class IndexKey:
    """An NSE index. `name` is the key's suffix in Upstox's spelling, such as `Nifty 500`."""

    name: str

    def wire(self) -> str:
        return f"NSE_INDEX|{self.name}"


UpstoxKey = EquityKey | IndexKey
