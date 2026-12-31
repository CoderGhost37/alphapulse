# Today v2 backtest

The research behind Today v2 (25 Dec 2026). The results and the rule are in `docs/TODAY-V2.md`.
This is research code: floats, absolute paths on the VPS, and nothing the app imports.

## Inputs

All of them are data the app already stores. Nothing is fetched from outside.

- Trend 20's cleaned and demerger-adjusted closes, volumes and sectors, from the council export of 26 Nov 2026 (`~/.cache/council-1126/`, read through `~/.cache/council-strat/final3.py`): today's Nifty 500 members, 2000 to 23 Nov 2026.
- `export.py` reads the stored Upstox daily high, low and close (`price_bar`) and the stored NIFTY 500 and INDIA VIX closes (`index_bar`) read-only from the deployed database into `hlc.parquet` and `index.parquet`.

## Steps

1. `export.py` exports the bars.
2. `prep.py` builds every per-session array once into `prep.npz`: eligibility as the Trend 20 board judges it, the board's rank (12- and 6-month return for risk, `R2`), a 12/6/3-month rank (`R3`) and a raw-return rank (`RR`), EMA 50 and 200, a 40-week EMA, Wilder's ATR(14) on the high and low scaled to the cleaned close, the Nifty 500's 200-day EMA and the pool's breadth over its 50-day EMA.
3. `bt.py` is the walk. `Cfg` names every choice: the live rule's bands (`mode="daily"`) or a buy-rank and hold-rank pair (`mode="rank"`), slots, sizing, trims, the market gate, the stop, the long-term wait, pacing and the order cap.
4. `grid1.py` to `grid5.py` are the first five iterations. `high.py`, then `events.py`, `grid6.py` and `grid7.py` are the sixth, on the 52-week high, the limit and the fills. Their output is in `results/`, one JSON line per run. `show.py` and `show4.py` print them as tables.

Run each with the council venv: `~/.cache/council-strat/.venv/bin/python grid1.py results/g1.jsonl`.

## The walk

Signals are taken at a session's close and traded at the next session. A sale is at that session's close less 0.2% slippage. A buy has a limit 1% over the signal close, on NSE's tick, and fills only when the next session's low reaches it, at the lower of the limit and that close, plus 0.2%. Groww's delivery charges are on every order, in whole shares. Capital gains tax follows today's law over the whole history: 20% short-term, 12.5% long-term over ₹1.25 lakh a year, 4% cess, set-off and an 8-year carry-forward, settled from cash after each day's sales. Each run starts with ₹6,00,000 in cash and ends by selling everything and paying the tax due.
