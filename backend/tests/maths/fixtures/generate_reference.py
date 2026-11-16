# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "ta-lib", "pyxirr", "scipy"]
# ///
"""Regenerate the maths fixtures from independent reference libraries.

Run from anywhere with `uv run backend/tests/maths/fixtures/generate_reference.py`. The libraries
above are pulled into a throwaway environment by uv and are not project dependencies.

Writes next to this file:
- ohlcv.csv: a seeded synthetic price series. It is not real market data.
- reference_indicators.csv: TA-Lib values for each indicator, empty during warm-up.
- reference_xirr.json: cash-flow cases with the rate from pyxirr and from scipy's brentq.
"""

import csv
import importlib
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

np: Any = importlib.import_module("numpy")
talib: Any = importlib.import_module("talib")
pyxirr: Any = importlib.import_module("pyxirr")
brentq: Any = importlib.import_module("scipy.optimize").brentq

HERE = Path(__file__).parent
SEED = 20260601
BARS = 320
CENT = Decimal("0.01")


def synthetic_bars() -> list[tuple[str, str, str, str, int]]:
    rng = np.random.default_rng(SEED)
    drift = np.where(np.arange(BARS) < 160, 0.0006, -0.0004)
    vol = np.where((np.arange(BARS) // 40) % 2 == 0, 0.012, 0.022)
    closes = 250.0 * np.exp(np.cumsum(drift + vol * rng.standard_normal(BARS)))
    rows: list[tuple[str, str, str, str, int]] = []
    previous = 250.0
    for i in range(BARS):
        open_ = previous * (1 + 0.004 * rng.standard_normal())
        close = closes[i]
        high = max(open_, close) * (1 + abs(0.006 * rng.standard_normal()))
        low = min(open_, close) * (1 - abs(0.006 * rng.standard_normal()))
        volume = int(1_000_000 * np.exp(0.35 * rng.standard_normal()))
        if i % 53 == 17:
            volume *= 4
        q = [Decimal(str(v)).quantize(CENT) for v in (open_, high, low, close)]
        open_q, high_q, low_q, close_q = q
        high_q = max(high_q, open_q, close_q)
        low_q = min(low_q, open_q, close_q)
        rows.append((str(open_q), str(high_q), str(low_q), str(close_q), volume))
        previous = float(close_q)
    return rows


def write_indicators(rows: list[tuple[str, str, str, str, int]]) -> None:
    high = np.array([float(r[1]) for r in rows])
    low = np.array([float(r[2]) for r in rows])
    close = np.array([float(r[3]) for r in rows])
    columns: dict[str, Any] = {}
    for n in (5, 20, 50):
        columns[f"sma_{n}"] = talib.SMA(close, n)
    for n in (9, 21, 50):
        columns[f"ema_{n}"] = talib.EMA(close, n)
    for n in (7, 14):
        columns[f"rsi_{n}"] = talib.RSI(close, n)
    for n in (5, 14):
        columns[f"atr_{n}"] = talib.ATR(high, low, close, n)
    for fast, slow, signal in ((12, 26, 9), (5, 13, 4)):
        line = talib.EMA(close, fast) - talib.EMA(close, slow)
        first = int(np.argmax(~np.isnan(line)))
        signal_line = np.full(BARS, np.nan)
        signal_line[first:] = talib.EMA(line[first:], signal)
        tag = f"{fast}_{slow}_{signal}"
        columns[f"macd_line_{tag}"] = line
        columns[f"macd_signal_{tag}"] = signal_line
        columns[f"macd_hist_{tag}"] = line - signal_line
        native_line, native_signal, native_hist = talib.MACD(close, fast, slow, signal)
        columns[f"talib_macd_line_{tag}"] = native_line
        columns[f"talib_macd_signal_{tag}"] = native_signal
        columns[f"talib_macd_hist_{tag}"] = native_hist
    columns["rolling_high_20"] = talib.MAX(high, 20)
    columns["rolling_high_252"] = talib.MAX(high, 252)
    columns["rolling_low_252"] = talib.MIN(low, 252)
    columns["drawdown"] = close / np.maximum.accumulate(close) - 1
    diff = columns["ema_9"] - columns["ema_21"]
    signs = np.where(np.isnan(diff), 0, np.sign(diff))
    cross = np.full(BARS, np.nan)
    last = 0.0
    for i in range(BARS):
        if signs[i] == 0:
            continue
        if last != 0 and signs[i] != last:
            cross[i] = signs[i]
        last = signs[i]
    columns["cross_ema_9_21"] = cross
    with (HERE / "reference_indicators.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["bar", *columns])
        for i in range(BARS):
            writer.writerow(
                [i, *("" if np.isnan(c[i]) else repr(float(c[i])) for c in columns.values())]
            )


def xirr_cases() -> list[dict[str, Any]]:
    rng = np.random.default_rng(SEED + 1)
    cases: list[tuple[str, list[tuple[date, str]]]] = [
        (
            "excel_documentation_example",
            [
                (date(2008, 1, 1), "-10000"),
                (date(2008, 3, 1), "2750"),
                (date(2008, 10, 30), "4250"),
                (date(2009, 2, 15), "3250"),
                (date(2009, 4, 1), "2750"),
            ],
        ),
        ("doubles_in_365_days", [(date(2023, 1, 1), "-100"), (date(2024, 1, 1), "200")]),
        ("loss_over_two_years", [(date(2021, 3, 1), "-5000"), (date(2023, 3, 1), "3600.50")]),
    ]
    sip = [(date(2021 + (m // 12), m % 12 + 1, 5), "-10000") for m in range(30)]
    cases.append(("monthly_sip_30_months", [*sip, (date(2023, 7, 14), "362500.75")]))
    with_redemption = [
        *sip[:12],
        (date(2022, 3, 10), "60000"),
        *sip[12:],
        (date(2023, 7, 14), "300000"),
    ]
    cases.append(("sip_with_partial_redemption", with_redemption))
    for i in range(30):
        n = int(rng.integers(3, 60))
        start = date(2018, 1, 1) + timedelta(days=int(rng.integers(0, 900)))
        offsets = np.sort(rng.choice(np.arange(1, 2400), size=n, replace=False))
        flows = [(start, str(-int(rng.integers(1000, 50000))))]
        flows += [
            (start + timedelta(days=int(d)), str(-int(rng.integers(1000, 50000))))
            for d in offsets[:-1]
        ]
        invested = -sum(int(a) for _, a in flows)
        growth = float(np.exp(rng.normal(0.35, 0.6)))
        end = start + timedelta(days=int(offsets[-1]) + 1)
        flows.append((end, str(int(invested * growth))))
        cases.append((f"random_{i:02d}", flows))

    out: list[dict[str, Any]] = []
    for name, flows in cases:
        dates = [d for d, _ in flows]
        amounts = [float(a) for _, a in flows]
        reference = float(pyxirr.xirr(dates, amounts))
        d0 = min(dates)
        years = [(d - d0).days / 365 for d in dates]

        def npv(rate: float, years: list[float] = years, amounts: list[float] = amounts) -> float:
            return float(sum(a / (1 + rate) ** t for a, t in zip(amounts, years, strict=True)))

        second = float(brentq(npv, -0.99, 1e4, xtol=1e-15, rtol=1e-14, maxiter=500))
        assert abs(reference - second) < 1e-9, (name, reference, second)
        out.append(
            {
                "name": name,
                "flows": [[d.isoformat(), a] for d, a in flows],
                "pyxirr": repr(reference),
                "scipy_brentq": repr(second),
            }
        )
    return out


def main() -> None:
    rows = synthetic_bars()
    with (HERE / "ohlcv.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["bar", "open", "high", "low", "close", "volume"])
        for i, row in enumerate(rows):
            writer.writerow([i, *row])
    write_indicators(rows)
    (HERE / "reference_xirr.json").write_text(json.dumps(xirr_cases(), indent=1) + "\n")


if __name__ == "__main__":
    main()
