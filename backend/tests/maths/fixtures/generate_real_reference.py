# /// script
# requires-python = ">=3.12"
# dependencies = ["pandas"]
# ///
"""Reference indicator values for real stored closes, from pandas rather than alphapulse.maths.

Run with `uv run backend/tests/maths/fixtures/generate_real_reference.py`. uv installs pandas into
a throwaway environment; it is not a project dependency. Reads `real_bars.csv` next to this file
(or the first argument) and writes `real_reference.csv` (or the second argument).

The recursions use pandas' `ewm(adjust=False)` and the windows `rolling().mean()`. pandas seeds an
EWM with the first value, while the house convention (and TA-Lib's) seeds it with the simple
average of the first n values. `seeded_ewm` therefore feeds pandas that average as its first value,
so the two agree from the first defined bar instead of only after the seed has decayed.
"""

import importlib
import sys
from pathlib import Path
from typing import Any

pd: Any = importlib.import_module("pandas")

HERE = Path(__file__).parent


def seeded_ewm(series: Any, n: int, alpha: float) -> Any:
    """EWM with the given alpha, seeded with the mean of the first n defined values."""
    defined = series.dropna()
    out = pd.Series(float("nan"), index=series.index)
    if len(defined) < n:
        return out
    head = pd.Series([defined.iloc[:n].mean()], index=[defined.index[n - 1]])
    recursion = pd.concat([head, defined.iloc[n:]]).ewm(alpha=alpha, adjust=False)
    out[defined.index[n - 1 :]] = recursion.mean()
    return out


def ema(series: Any, n: int) -> Any:
    return seeded_ewm(series, n, 2 / (n + 1))


def wilder(series: Any, n: int) -> Any:
    return seeded_ewm(series, n, 1 / n)


def indicators(bars: Any) -> Any:
    close, high, low = bars["close"], bars["high"], bars["low"]
    out = pd.DataFrame({"series": bars["series"], "day": bars["day"]})
    for n in (20, 200):
        out[f"sma_{n}"] = close.rolling(n).mean()
        out[f"ema_{n}"] = ema(close, n)
    change = close.diff()
    avg_gain = wilder(change.clip(lower=0), 14)
    avg_loss = wilder((-change).clip(lower=0), 14)
    out["rsi_14"] = 100 * avg_gain / (avg_gain + avg_loss)
    previous = close.shift()
    true_range = pd.concat(
        [high - low, (high - previous).abs(), (low - previous).abs()], axis=1
    ).max(axis=1, skipna=False)
    out["atr_14"] = wilder(true_range, 14)
    line = ema(close, 12) - ema(close, 26)
    signal = ema(line, 9)
    out["macd_line"] = line
    out["macd_signal"] = signal
    out["macd_hist"] = line - signal
    return out


def main() -> None:
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "real_bars.csv"
    target = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "real_reference.csv"
    bars = pd.read_csv(source, dtype={"series": str, "day": str})
    groups = bars.groupby("series", sort=False)
    frames = [indicators(group.reset_index(drop=True)) for _, group in groups]
    pd.concat(frames).to_csv(target, index=False, float_format=lambda v: repr(float(v)))


if __name__ == "__main__":
    main()
