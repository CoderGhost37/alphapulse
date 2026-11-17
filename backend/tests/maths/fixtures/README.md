# Maths fixtures

The indicator and XIRR tests compare against values produced by libraries that are not project dependencies.

- `ohlcv.csv` is a seeded synthetic 320-bar series. It is not real market data.
- `reference_indicators.csv` holds TA-Lib values (and numpy for drawdown and crossings) for that series. An empty cell is TA-Lib's warm-up NaN.
- `reference_xirr.json` holds cash-flow cases with the rate from pyxirr and from scipy's `brentq`.
- `hand_checks.json` holds small worked examples as exact fractions.

Regenerate the first three with `uv run backend/tests/maths/fixtures/generate_reference.py`. uv installs numpy, ta-lib, pyxirr and scipy into a throwaway environment from the script's inline metadata. Regenerate the last with `python3 backend/tests/maths/fixtures/generate_hand_checks.py`, which needs only the standard library.

TA-Lib's own `MACD` seeds the fast EMA at bar `slow - fast`, so it differs from the convention used here (each EMA seeded with the SMA of its own first N values) for the first bars and converges (about 1e-13 apart over the last 50 bars). `generate_reference.py` therefore builds the MACD reference from `talib.EMA` and writes TA-Lib's native MACD to the `talib_macd_*` columns for comparison only.
