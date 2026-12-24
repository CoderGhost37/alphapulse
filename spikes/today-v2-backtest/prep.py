"""Precompute every per-session array the Today v2 backtest reads, once, into prep.npz.

Inputs (all already on the VPS, nothing fetched): Trend 20's cleaned, demerger-adjusted closes and
volumes (council-1126 export via final3.py), the stored Upstox daily high/low/close (hlc.parquet,
exported read-only from price_bar) and the stored NIFTY 500 / INDIA VIX closes (index.parquet).
Research code: floats.
"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, "/home/kushagra/.cache/council-strat")
import final3 as F  # noqa: E402

DAYS = F.DAYS
CLOSE = F.CLOSE
cols = list(CLOSE.columns)
T, N = CLOSE.shape
PX = F.PX
C = CLOSE.values

# eligibility, as Trend 20's board: 240 closes in the last 253, a close in the last 5, price >= 5,
# no one-day move past -30% / +45% in the last 252.
notna = CLOSE.notna()
cnt = notna.rolling(253, min_periods=1).sum().values
recent = notna.rolling(5, min_periods=1).max().values > 0
ret = F.RET
jump = ((ret.rolling(252, min_periods=1).min() < F.JUMP_DOWN) | (ret.rolling(252, min_periods=1).max() > F.JUMP_UP)).values
sigma = (F.LOGR.rolling(252, min_periods=200).std() * np.sqrt(252)).values
trv = (CLOSE * F.VOL).rolling(126, min_periods=20).median().values
pxv = PX.values
r12 = pxv / PX.shift(252).values - 1
r6 = pxv / PX.shift(126).values - 1
r3 = pxv / PX.shift(63).values - 1
elig = (cnt >= 240) & recent & (pxv >= 5) & ~jump & (sigma > 0) & np.isfinite(r12) & np.isfinite(r6) & np.isfinite(trv)
elig[:253] = False


def ema(frame, n):
    out = frame.copy()
    for k in out:
        x = frame[k].dropna()
        if len(x) < n:
            out[k] = np.nan
            continue
        y = x.iloc[n - 1:].copy()
        y.iloc[0] = x.iloc[:n].mean()
        out[k] = y.ewm(span=n, adjust=False).mean()
    return out.ffill(limit=60).values


ema50 = ema(CLOSE, 50)
ema200 = ema(CLOSE, 200)

# weekly 40-week EMA on each week's last close, held forward through the next week
week_end = np.r_[DAYS.to_period("W")[1:] != DAYS.to_period("W")[:-1], True]
wclose = CLOSE.ffill(limit=5)[week_end]
w40 = ema(wclose, 40)
w40f = pd.DataFrame(w40, index=wclose.index, columns=cols).reindex(DAYS).ffill(limit=10).values

# ATR(14), Wilder, on the stored high/low scaled to the cleaned close of the same session
hlc = pd.read_parquet("/home/kushagra/.cache/today-v2/hlc.parquet")
hi = hlc.pivot(index="day", columns="instrument_id", values="high").reindex(index=DAYS, columns=cols)
lo = hlc.pivot(index="day", columns="instrument_id", values="low").reindex(index=DAYS, columns=cols)
raw = hlc.pivot(index="day", columns="instrument_id", values="close").reindex(index=DAYS, columns=cols)
fac = (CLOSE / raw).values
H = hi.values * fac
L = lo.values * fac
pc = np.vstack([np.full(N, np.nan), C[:-1]])
tr = np.fmax(H - L, np.fmax(np.abs(H - pc), np.abs(L - pc)))
tr = np.where(np.isfinite(tr), tr, np.nan)
atr = np.full((T, N), np.nan)
for j in range(N):
    a = np.nan
    seen = []
    for i in range(T):
        x = tr[i, j]
        if not np.isfinite(x):
            atr[i, j] = a
            continue
        if not np.isfinite(a):
            seen.append(x)
            if len(seen) == 14:
                a = float(np.mean(seen))
        else:
            a = (a * 13 + x) / 14
        atr[i, j] = a

# market
ix = pd.read_parquet("/home/kushagra/.cache/today-v2/index.parquet")
n500 = ix[ix.index_code == "NIFTY 500"].set_index("day").close.reindex(DAYS).ffill()
vix = ix[ix.index_code == "INDIA VIX"].set_index("day").close.reindex(DAYS).ffill()
x = n500.dropna()
e = x.iloc[199:].copy()
e.iloc[0] = x.iloc[:200].mean()
n500e200 = e.ewm(span=200, adjust=False).mean().reindex(DAYS).ffill()


def z(a):
    sd = a.std(ddof=1)
    return (a - a.mean()) / sd if sd > 0 else a * 0


def ranks(score_kind):
    R = np.full((T, N), 10**6, dtype=np.int32)
    for i in range(T):
        ids = np.flatnonzero(elig[i])
        if len(ids) < 10:
            continue
        top = min(200, int(len(ids) * 0.6))
        ids = ids[np.argsort(-trv[i, ids], kind="stable")][:top]
        s = sigma[i, ids]
        if score_kind == "t2":
            sc = 0.5 * z(r12[i, ids] / s) + 0.5 * z(r6[i, ids] / s)
        elif score_kind == "t3":
            sc = (z(r12[i, ids] / s) + z(r6[i, ids] / s) + z(r3[i, ids] / s)) / 3
        elif score_kind == "raw":
            sc = 0.5 * z(r12[i, ids]) + 0.5 * z(r6[i, ids])
        order = ids[np.argsort(-sc, kind="stable")]
        R[i, order] = np.arange(1, len(order) + 1)
    return R


R2 = ranks("t2")
R3 = ranks("t3")
RR = ranks("raw")
pool = R2 < 10**6
above50 = (C > ema50) & pool
breadth = above50.sum(1) / np.maximum(pool.sum(1), 1)
sector = np.array([str(F.SECTOR.get(k)) if F.SECTOR.get(k) is not None else "" for k in cols])
np.savez_compressed(
    "/home/kushagra/.cache/today-v2/prep.npz",
    days=DAYS.values.astype("datetime64[D]"), px=pxv, close=C, low=L, ema50=ema50, ema200=ema200, w40=w40f,
    atr=atr, elig=elig, R2=R2, R3=R3, RR=RR, breadth=breadth, n500=n500.values, n500e200=n500e200.values,
    vix=vix.values, sector=sector, cols=np.array(cols),
)
print("ok", T, N, np.isfinite(atr).mean(), breadth[-5:], n500.values[-1], n500e200.values[-1])
