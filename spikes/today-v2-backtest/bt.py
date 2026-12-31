"""Today v2 backtest: one daily walk, signals at a session's close, orders at the next session.

Whole shares, Groww delivery charges (final3.charges) plus 0.2% slippage a side, buy limits
1% over the signal close filled only when the next session's low reaches them, India's capital
gains tax lot by lot under today's law (STCG 20%, LTCG 12.5% over Rs 1.25 lakh, 4% cess, set-off
and 8-year carry-forward), settled from cash after each day's sales. Research code: floats.
"""
import os
import sys
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

sys.path.insert(0, "/home/kushagra/.cache/council-strat")
import final3 as F  # noqa: E402

D = np.load("/home/kushagra/.cache/today-v2/prep.npz", allow_pickle=False)
DAYS = pd.DatetimeIndex(D["days"])
PX, CL, LOW = D["px"], D["close"], D["low"]
E50, E200, W40, ATR = D["ema50"], D["ema200"], D["w40"], D["atr"]
ELIG = D["elig"]
RANKS = {"t2": D["R2"], "t3": D["R3"], "raw": D["RR"]}
BREADTH, N500, N500E = D["breadth"], D["n500"], D["n500e200"]
SECTOR = D["sector"]
T, N = PX.shape
OUT = 10**6
SLIP = 0.002
charges = F.charges
# the first session on which a lot bought at b is long-term
_yr = DAYS + pd.DateOffset(years=1)
LT_AT = np.searchsorted(DAYS.values, _yr.values, side="right")
FYS = np.array([d.year if d.month >= 4 else d.year - 1 for d in DAYS])

TICKS = ((250, 0.01), (1000, 0.05), (5000, 0.10), (10000, 0.50), (20000, 1.00), (None, 5.00))


def tick(p):
    return next(s for u, s in TICKS if u is None or p < u)


# The close against the highest high of the last 252 sessions, the close's own included, percent:
# what Today shows as the distance from the 52-week high. Written by high.py.
_FH = "/home/kushagra/.cache/today-v2/from_high.npy"
FROM_HIGH = np.load(_FH) if os.path.exists(_FH) else np.full((T, N), np.nan)


def limit_of(c, pct=1.0):
    raised = c * (1 + pct / 100)
    s = tick(raised)
    return np.floor(raised / s) * s


@dataclass(frozen=True)
class Cfg:
    name: str
    mode: str = "daily"  # daily: the live score bands; rank: buy rank / hold rank hysteresis
    score: str = "t2"
    slots: int = 20
    buy_rank: int = 20
    hold_rank: int = 100
    trend_exit: str = "down"  # rank mode: down (close and EMA50 under EMA200), e200, none
    sizing: str = "equal"  # equal, invatr, mom
    trims: bool = False
    regime: str = "none"  # none, bear, full
    stop: tuple = ()  # (), ("atr", k), ("w40",)
    young_wait: bool = True
    stop_waits: bool = False  # does a stop exit also wait for a young winner to turn long-term
    most_sales: int | None = 3
    most_buys: int | None = 2
    order_slots: float | None = 2.0
    topup: bool = True
    cooldown: int = 0
    sector_cap: int | None = None  # None: max(2, round(slots / 4))
    # Iteration 6: a new stock is bought only with its close this far from the 52-week high, percent.
    high_from: float | None = None  # skip a stock nearer the high than this, e.g. -1
    high_to: float | None = None  # skip a stock further under the high than this, e.g. -10
    no_banks: bool = False
    limit_pct: float | None = 1.0  # None: no limit, buy at the trade session's close
    # The live order book: a placed buy keeps its slot and its sector all day, filled or not, and
    # its fill with slippage never passes its limit.
    reserve: bool = False
    # What a filled buy pays. low: the lower of its limit and that close, as iterations 1 to 5
    # had it. limit: always its limit, the worst a resting order can do. close: that close, and
    # only when it is at or under the limit, an order placed in the last minutes.
    fill: str = "low"
    same_day: bool = False  # trade at the signal's own close: a check just before the close


def _mom(r):
    return 2 if r <= 20 else 1 if r <= 50 else 0 if r <= 100 else -1


def _trend(c, a, b):
    if not (np.isfinite(a) and np.isfinite(b)):
        return None
    if c > b and a > b:
        return 1
    if c < b and a < b:
        return -1
    return 0


def run(cfg: Cfg, start="2006-06-01", end=None, cash0=600000.0):
    R = RANKS[cfg.score]
    s0 = int(DAYS.searchsorted(pd.Timestamp(start)))
    e0 = T - 1 if end is None else int(DAYS.searchsorted(pd.Timestamp(end), side="right") - 1)
    cap = cfg.sector_cap or max(2, round(cfg.slots / 4))
    cash = cash0
    lots: dict[int, list[list[float]]] = {}
    peak: dict[int, float] = {}
    last_px: dict[int, float] = {}
    cool: dict[int, int] = {}
    tax = F.Tax(FYS[s0], True)
    st = dict(orders=0, buys=0, sells=0, ch=0.0, gst=0.0, glt=0.0, pst=0.0, plt=0.0, stops=0, held=0.0, cashw=0.0, n=0)
    val = np.full(e0 - s0 + 1, np.nan)

    def price(j, i):
        p = PX[i, j]
        if np.isfinite(p):
            last_px[j] = p
            return p
        return last_px.get(j, 0.0)

    def qty(j):
        return sum(x[0] for x in lots[j])

    def value(i):
        return cash + sum(qty(j) * price(j, i) for j in lots)

    def sell(j, q, t):
        nonlocal cash
        p = price(j, t) * (1 - SLIP)
        left = q
        while left > 0 and j in lots:
            lot = lots[j][0]
            take = min(left, lot[0])
            g = take * (p - lot[1])
            if t >= LT_AT[int(lot[2])]:
                tax.lt += g
                st["glt"] += g
                st["plt"] += max(g, 0)
            else:
                tax.st += g
                st["gst"] += g
                st["pst"] += max(g, 0)
            lot[0] -= take
            left -= take
            if lot[0] <= 0:
                lots[j].pop(0)
            if not lots[j]:
                del lots[j]
        amt = q * p
        c = charges("sell", amt)
        cash += amt - c
        st["ch"] += c
        st["orders"] += 1
        st["sells"] += 1
        if j not in lots:
            peak.pop(j, None)

    def sellable(j, t, c):
        """FIFO shares that can go now: those before the first young winner lot."""
        n = 0.0
        for q, cost, b in lots[j]:
            if t < LT_AT[int(b)] and c > cost:
                break
            n += q
        return n

    for i in range(s0, e0):
        t = i if cfg.same_day else i + 1
        if FYS[t] != tax.year:
            cash -= tax.settle()
            tax.roll(FYS[t])
        V = value(i)
        slot = V / cfg.slots
        st["held"] += len(lots)
        st["cashw"] += cash / V if V > 0 else 0
        st["n"] += 1
        # regime at the signal close
        up = N500[i] > N500E[i]
        wide = BREADTH[i] >= 0.5
        mult = 1.0
        allow = True
        if cfg.regime == "bear":
            allow = up
        elif cfg.regime == "full":
            if not up and not wide:
                allow = False
            elif not (up and wide):
                mult = 0.5

        # ------------------------------------------------ exits
        wanted = []  # (key, j, shares, is_stop)
        facts = {}
        for j in list(lots):
            c = CL[i, j] if np.isfinite(CL[i, j]) else price(j, i)
            if not np.isfinite(PX[i, j]):
                continue
            peak[j] = max(peak.get(j, c), c)
            tr = _trend(c, E50[i, j], E200[i, j])
            r = R[i, j]
            e = ELIG[i, j] and tr is not None
            q = qty(j)
            stop_hit = False
            if cfg.stop:
                if cfg.stop[0] == "atr" and np.isfinite(ATR[i, j]):
                    stop_hit = c < peak[j] - cfg.stop[1] * ATR[i, j]
                elif cfg.stop[0] == "w40" and np.isfinite(W40[i, j]):
                    stop_hit = c < W40[i, j]
            score = None
            exit_ = False
            if e:
                if cfg.mode == "daily":
                    score = 0.5 * _mom(r) + 0.5 * tr
                    exit_ = score <= -0.5
                else:
                    score = -r
                    exit_ = r > cfg.hold_rank
                    if cfg.trend_exit == "down":
                        exit_ |= tr == -1
                    elif cfg.trend_exit == "e200":
                        exit_ |= c < E200[i, j]
            facts[j] = score
            if exit_ or stop_hit:
                wanted.append(((score if score is not None else -9), -q * c, j, q, stop_hit and not exit_, c))
            elif cfg.trims and e and score is not None and score < 1.2 and q * c > 2.5 * slot:
                keep = max(1, int(2 * slot // c))
                if q > keep:
                    wanted.append((score, -q * c, j, q - keep, False, c))
        wanted.sort()
        placed = 0
        for _, _, j, q, is_stop, c in wanted:
            if cfg.young_wait and (not is_stop or cfg.stop_waits):
                q = min(q, sellable(j, t, c))
            if cfg.order_slots is not None:
                q = min(q, max(1, int(cfg.order_slots * slot // c)))
            if q <= 0:
                continue
            if cfg.most_sales is not None and placed >= cfg.most_sales:
                break
            full = q >= qty(j)
            sell(j, q, t)
            placed += 1
            if is_stop:
                st["stops"] += 1
            if full and cfg.cooldown:
                cool[j] = t + cfg.cooldown
        if placed:
            cash -= tax.settle()

        # ------------------------------------------------ entries
        if not allow:
            val[t - s0] = value(t)
            continue
        held_secs = {}
        for j in lots:
            held_secs[SECTOR[j]] = held_secs.get(SECTOR[j], 0) + 1
        cands = []
        if cfg.mode == "daily":
            ids = np.flatnonzero(R[i] <= 20)
        else:
            ids = np.flatnonzero(R[i] <= cfg.buy_rank)
        for j in ids:
            if not ELIG[i, j] or cool.get(j, -1) > t:
                continue
            c = CL[i, j]
            tr = _trend(c, E50[i, j], E200[i, j])
            if tr != 1 or not np.isfinite(PX[t, j]):
                continue
            if j in lots:
                if not cfg.topup or qty(j) * c >= slot / 2:
                    continue
            if j not in lots:
                fh = FROM_HIGH[i, j]
                if cfg.high_from is not None and not fh < cfg.high_from:
                    continue
                if cfg.high_to is not None and not fh >= cfg.high_to:
                    continue
                if cfg.no_banks and SECTOR[j] == "banks":
                    continue
            cands.append((R[i, j], j, c))
        cands.sort()
        if cfg.sizing == "invatr":
            ref = float(np.median(np.where(R[i] < OUT, ATR[i] / CL[i], np.nan)[np.isfinite(ATR[i] / CL[i]) & (R[i] < OUT)]))
        placed = 0
        unfilled = 0
        for r, j, c in cands:
            new = j not in lots
            sec = SECTOR[j]
            if new and len(lots) + unfilled >= cfg.slots:
                break
            if new and sec and held_secs.get(sec, 0) >= cap:
                continue
            w = 1.0
            if cfg.sizing == "invatr" and np.isfinite(ATR[i, j]) and ATR[i, j] > 0:
                w = float(np.clip(ref / (ATR[i, j] / c), 0.5, 1.5))
            elif cfg.sizing == "mom":
                top = 20 if cfg.mode == "daily" else cfg.buy_rank
                w = 1.5 - (min(r, top) - 1) / max(top - 1, 1)
            target = slot * w * mult - (qty(j) * c if not new else 0)
            L = limit_of(c, cfg.limit_pct or 0.0)
            want = int(target // (L * 1.002))
            if want < 1 or (new and want * L < slot * mult * 0.5):
                continue
            if cfg.most_buys is not None and placed >= cfg.most_buys:
                break
            fit = want
            while fit > 0 and fit * L * (1 + SLIP) + charges("buy", fit * L) > cash:
                fit -= 1
            if fit < 1 or (new and fit * L < slot * mult * 0.5):
                break  # out of money: every later buy waits, as the live rule
            # fill at the next session if its low reaches the limit
            lo = LOW[t, j]
            p_next = PX[t, j]
            if cfg.limit_pct is None or cfg.same_day:
                fill = p_next
            elif np.isfinite(lo):
                if lo > L or (cfg.fill == "close" and p_next > L):
                    if cfg.reserve and new:
                        unfilled += 1
                        if sec:
                            held_secs[sec] = held_secs.get(sec, 0) + 1
                    continue
                fill = L if cfg.fill == "limit" else min(L, p_next)
            else:
                if p_next > L:
                    continue
                fill = p_next
            fill *= 1 + SLIP
            if cfg.reserve and cfg.limit_pct is not None and not cfg.same_day:
                fill = min(fill, L)
            amt = fit * fill
            ch = charges("buy", amt)
            if amt + ch > cash:
                continue
            cash -= amt + ch
            st["ch"] += ch
            st["orders"] += 1
            st["buys"] += 1
            lots.setdefault(j, []).append([fit, fill, t])
            peak[j] = max(peak.get(j, 0), CL[t, j] if np.isfinite(CL[t, j]) else fill)
            placed += 1
            if new and sec:
                held_secs[sec] = held_secs.get(sec, 0) + 1
        val[t - s0] = value(t)
    val[0] = cash0
    v = pd.Series(val, index=DAYS[s0 : e0 + 1]).ffill()
    # liquidate at the end
    if FYS[e0] != tax.year:
        cash -= tax.settle()
        tax.roll(FYS[e0])
    paid = tax.total
    for j in list(lots):
        sell(j, qty(j), e0)
    cash -= tax.settle()
    yrs = (DAYS[e0] - DAYS[s0]).days / 365.25
    ret = v.pct_change().dropna()
    cagr_liq = ((cash / cash0) ** (1 / yrs) - 1) * 100
    mdd = float((v / v.cummax() - 1).min() * 100)
    gross = st["pst"] + st["plt"]
    return dict(
        name=cfg.name, start=str(DAYS[s0].date()), end=str(DAYS[e0].date()), years=round(yrs, 2),
        cagr=round(cagr_liq, 2), book_cagr=round(((v.iloc[-1] / cash0) ** (1 / yrs) - 1) * 100, 2),
        mdd=round(mdd, 1), calmar=round(cagr_liq / abs(mdd), 2),
        sharpe=round(float(ret.mean() / ret.std() * np.sqrt(252)), 2),
        trades_yr=round(st["orders"] / yrs, 1), lt_share=round(st["plt"] / gross * 100, 1) if gross else 0.0,
        tax_paid=round(tax.total), charges=round(st["ch"]), final=round(cash), multiple=round(cash / cash0, 1),
        stops=st["stops"], avg_held=round(st["held"] / max(st["n"], 1), 1), avg_cash=round(st["cashw"] / max(st["n"], 1) * 100, 1),
        tax_before_end=round(paid),
    ), v


BASE = Cfg("A0 baseline: live daily rule", trims=True)
