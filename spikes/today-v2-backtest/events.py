"""Iteration 6, the event study: what a stock Today would buy did next, by its distance from the
52-week high at the signal. Forward returns are close to close from the session after the signal,
less the mean of the 200-stock pool over the same days, so a rising market is not counted.
A stock counts once per spell in the top 15, at its first day there, so days do not repeat it.
`n` counts the signals; the newest have no full forward window yet and drop out of its mean.
Before slots, fills, tax and costs.
"""
import numpy as np
import pandas as pd
import bt

s0 = int(bt.DAYS.searchsorted(pd.Timestamp("2006-06-01")))
P = pd.DataFrame(bt.PX).ffill(limit=5).values
pool = bt.RANKS["t2"] < bt.OUT
R = bt.RANKS["t2"]
up = (bt.CL > bt.E200) & (bt.E50 > bt.E200) & bt.ELIG
gate = (bt.N500 > bt.N500E)[:, None]
HS = (21, 63, 126, 252)


def fwd(h):
    f = np.full(P.shape, np.nan)
    f[: -h - 1] = P[h + 1 :] / P[1:-h] - 1
    m = np.nanmean(np.where(pool, f, np.nan), axis=1, keepdims=True)
    return f * 100, (f - m) * 100


F = {h: fwd(h) for h in HS}
BINS = [(-1, 1, "at the high (within 1%)"), (-5, -1, "1-5% under"), (-10, -5, "5-10% under"), (-20, -10, "10-20% under"), (-100, -20, "over 20% under")]


def table(sig, title):
    first = sig.copy()
    prev = pd.DataFrame(sig).shift(1).rolling(21, min_periods=1).max().fillna(0).values > 0
    first &= ~prev
    first[:s0] = False
    print(f"\n{title}: {int(first.sum())} signals")
    print(f"{'from high':26}{'n':>6}" + "".join(f"{f'{h}d ex':>9}{'win%':>6}" for h in HS) + f"{'t(126d)':>9}{'raw252':>8}{'worst10%':>9}")
    for lo, hi, name in [(-100, 1, "all"), *BINS]:
        m = first & (bt.FROM_HIGH >= lo) & (bt.FROM_HIGH < hi if hi <= 0 else True)
        row = f"{name:26}{int(m.sum()):>6}"
        for h in HS:
            x = F[h][1][m]
            x = x[np.isfinite(x)]
            row += f"{x.mean() if len(x) else np.nan:>9.1f}{(x > 0).mean() * 100 if len(x) else np.nan:>6.0f}"
        # one mean a quarter, so signals of one market spell count once
        i, j = np.nonzero(m)
        q = pd.Series(F[126][1][i, j], index=bt.DAYS[i]).dropna()
        q = q.groupby(q.index.to_period("Q")).mean()
        t = q.mean() / (q.std() / np.sqrt(len(q))) if len(q) > 2 else np.nan
        raw = F[252][0][m]
        raw = raw[np.isfinite(raw)]
        row += f"{t:>9.1f}{raw.mean() if len(raw) else np.nan:>8.1f}{np.percentile(raw, 10) if len(raw) else np.nan:>9.1f}"
        print(row)


buy = (R <= 15) & up & gate
table(buy, "Every stock Today would buy (rank 15, uptrend, market gate)")
half = int(bt.DAYS.searchsorted(pd.Timestamp("2016-06-01")))
a = buy.copy(); a[half:] = False
table(a, "2006-16")
b = buy.copy(); b[:half] = False
table(b, "2016-26")
bank = (bt.SECTOR == "banks")[None, :]
table(buy & bank, "Banks Today would buy")
print("\nshare of buy signals at the high:", round(float((buy[s0:] & (bt.FROM_HIGH[s0:] >= -1)).sum() / buy[s0:].sum() * 100), 1), "% of stock-days")
# how fast the list turns: names in the top 15 at a close that were not there the close before
n = [len(set(np.flatnonzero(buy[i])) - set(np.flatnonzero(buy[i - 1]))) for i in range(s0 + 1, bt.T) if gate[i, 0] and gate[i - 1, 0]]
print("new names in the buy list a day:", round(float(np.mean(n)), 2), "; days with none:", round(float(np.mean(np.array(n) == 0) * 100)), "%")
