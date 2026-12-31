# Today v2

Today v2 is the rule behind Today's daily calls from 25 Dec 2026. This guide gives the rule, what changed from the rule of 23 Dec 2026 and why, and every backtest behind it. Kushagra asked for the most money after tax and costs, with a high appetite for risk, so the rule was picked on post-tax CAGR first and checked on split periods, not tuned to a lower drawdown.

The code is `backend/src/alphapulse/daily/rule.py`. The backtest scripts and their raw output are in `spikes/today-v2-backtest/`.

## The rule

Each morning the `daily_calls` job reads every stock he holds and every stock that could be bought at the last session's close.

- **Momentum** is the stock's rank on today's Trend 20 board: its 12- and 6-month returns, each for its risk, among the 200 most traded eligible stocks of today's Nifty 500. It is the same rank the Trend 20 page shows.
- **Trend** is up when the close and the 50-day average are both over the 200-day average, down when both are under it, and mixed otherwise.
- **Buy** a stock at rank 1 to 15 (`BUY_RANK`) in an uptrend.
- **Sell** a held stock once its rank falls past 60 (`HOLD_RANK`), it leaves the pool, or its trend turns down. Every share his lots let go is sold in one market order. The gap between 15 and 60 lets a winner run.
- **No trims.** A winner is never cut back while it still ranks 60 or better and is not in a downtrend.
- **12 slots** (`SLOTS`). A slot is his stocks, plus the money earlier sales freed, over 12. A new stock takes a free slot. When the 12 slots are full, the next buy waits ("the book is full"). A top-up of a holding under half a slot takes no new slot.
- **Sector cap 3** (`SECTOR_CAP`): at most three stocks of one sector.
- **Market gate.** No new stock is bought, and no holding is topped up, while the Nifty 500 closes under its 200-day average. Sales and holds go on. When the Nifty 500's close of the session is not stored, no buy is made.
- **Young winners wait.** A share under a year old and above its buy price waits until it turns long-term, as before. A loss or a long-term share is sold now.
- **No money limit.** A buy no longer waits for money freed by sales. Each buy aims at one slot, less what he holds of it. On Today he can type the cash he will put in, and the page splits it over the buys in rank order.
- **The limit** is 1% over the close, down to NSE's tick for the band of the stock's last close of the month before, as before.

The **market regime** is shown above the calls:

| Regime | When | What it does |
|---|---|---|
| Green | The Nifty 500 is over its 200-day average, and at least 50% of the pool is over its 50-day average | Buys go on |
| Amber | The Nifty 500 is over its 200-day average, but under 50% of the pool is over its 50-day average | Buys go on; the market is narrow |
| Red | The Nifty 500 is under its 200-day average | No new buys |

India VIX is shown beside it with its date, as context. No backtest tested it.

Each Buy and Hold row shows its **exit line**, which the page calls the stop loss: the 200-day average, in rupees and as a percent under the close (and under the limit for a buy). Once the close is under it and the 50-day average is under it too, the trend is down and the stock is sold. It is the rule's own exit, not a separate stop: every trailing stop tried cost money (see below). Each row also shows the 14-day average true range as context.

Each Sell row shows its tax from his lots, oldest first, and for any short-term shares sold, the day they would have turned long-term. Each Hold row says when its short-term shares turn long-term.

### What changed from the rule of 23 Dec 2026

| | 23 Dec 2026 (v1) | 25 Dec 2026 (v2) |
|---|---|---|
| Buys | Rank 20 or better in an uptrend | Rank 15 or better in an uptrend |
| Sells | A score of momentum bands and trend points at -0.5 or under | Rank past 60, outside the pool, or a downtrend |
| Slots | 20 | 12 |
| Money for buys | Only the money sales freed, so every buy of a new stock waited at ₹0 | A slot whatever the money; he types the cash he puts in |
| Trims | A holding over 2.5 slots that scores under 1.2 was trimmed to 2 | None |
| Pacing | At most 3 sales and 2 buys a day, a sale order at most 2 slots | None |
| Market | Not read | No new buys under the Nifty 500's 200-day average |
| Exit level shown | None | The 200-day average, in ₹ and % |

A day built before v2 keeps its calls. Its trims, paced sales and buys that waited for money still read and show.

## The backtest

### Method

- **Data.** Trend 20's cleaned, demerger-adjusted closes of today's Nifty 500 members, 2000 to 23 Nov 2026, and the stored Upstox daily high, low and close, and the stored NIFTY 500 and INDIA VIX closes. All of it is data the app already stores. Nothing was fetched.
- **Window.** 1 Jun 2006 to 23 Nov 2026, 20.5 years, from ₹6,00,000 in cash.
- **Trading.** A signal at a session's close trades at the next session. A sale is at that close less 0.2% slippage. A buy has a limit 1% over the signal close on NSE's tick, fills only if the next session's low reaches it, at the lower of the limit and that close, plus 0.2% (optimistic: see iteration 6). Groww's delivery charges are paid on every order, in whole shares.
- **Tax.** Today's law over the whole history: STCG 20%, LTCG 12.5% over ₹1.25 lakh a year, 4% cess, set-off of losses and an 8-year carry-forward. It is paid from cash after each day's sales. Every run ends by selling everything and paying what is due, so **CAGR after tax** is what he would have in hand.
- **Measures.** Book CAGR is the account's value with tax paid along the way, before the last sale. Max drawdown is on the daily account value. Calmar is CAGR after tax over the max drawdown. Sharpe is on daily returns, with no risk-free rate. LTCG share is the share of realised gains that were long-term.
- **Baseline.** The v1 rule, run as built, except that the backtest pays buys from all the cash the account holds. Live, v1 paid buys only from freed money, which started at ₹0, so the live rule did worse than this baseline.

### Headline

| | CAGR after tax | Max drawdown | Calmar | Sharpe | Trades a year | LTCG share | ₹6 lakh became |
|---|---|---|---|---|---|---|---|
| v1, the rule of 23 Dec 2026 | 21.9% | -65% | 0.34 | 1.03 | 36 | 87% | ₹3.5 crore |
| **v2** | **27.9%** | **-50%** | **0.56** | **1.19** | **30** | **82%** | **₹9.3 crore** |
| Nifty 500, price only | 11.5% | -64% | | | | | |

v2 beat v1 in every one of these checks:

- **Each half:** 26.1% against 19.3% from Jun 2006 to May 2016, and 30.5% against 27.2% from Jun 2016 to Nov 2026.
- **Each third:** 25.0% against 15.1% (2006–12), 24.0% against 20.8% (2013–19), and 32.7% against 27.6% (2020–26).
- **Each of the 11 ten-year windows** starting each June from 2006 to 2016, by 1.8 to 9.2 points a year.
- **Higher slippage:** at 0.5% a side, v2 made 25.3% and v1 22.3%.

### Iteration 1: the brief's four steps on v1

The first brief asked to add a market regime gate, inverse-ATR weights with no trims, and a trailing stop to v1, in turn.

| Variant | CAGR after tax | Max drawdown | Calmar | Sharpe | Trades/yr | LTCG share |
|---|---|---|---|---|---|---|
| v1 | 21.9% | -65% | 0.34 | 1.03 | 36 | 87% |
| + full gate (Amber half size, Red no buys) | 18.6% | -59% | 0.32 | 1.01 | 54 | 85% |
| + bear-only gate (no buys under the 200-day) | 20.7% | -58% | 0.36 | 1.04 | 33 | 88% |
| no trims | 22.2% | -65% | 0.34 | 1.04 | 35 | 90% |
| no trims + inverse-ATR weights | 22.3% | -64% | 0.35 | 1.06 | 37 | 89% |
| no trims + inverse-ATR + full gate | 17.9% | -59% | 0.31 | 0.99 | 53 | 90% |
| no trims + inverse-ATR + 2.5× ATR chandelier stop | 19.0% | -56% | 0.34 | 1.04 | 266 | 0% |
| no trims + inverse-ATR + 3× ATR stop | 18.1% | -59% | 0.31 | 0.97 | 208 | 2% |
| no trims + inverse-ATR + 4× ATR stop | 21.3% | -58% | 0.36 | 1.11 | 134 | 11% |
| no trims + inverse-ATR + weekly close under 40-week EMA | 20.5% | -58% | 0.36 | 1.07 | 78 | 72% |
| the same with the full gate, 2.5× ATR | 15.4% | -42% | 0.37 | 1.05 | 273 | 0% |
| the same with the full gate, 40-week EMA | 18.9% | -50% | 0.38 | 1.13 | 83 | 77% |

Dropping trims helped a little. Tight ATR stops shook the book out of normal midcap swings: hundreds of trades a year, almost every gain short-term, and 1 to 4 points a year less. The full gate sat in cash through recoveries.

### Iteration 2: concentration and hysteresis

A buy rank and a hold rank replace v1's score: buy at the buy rank or better in an uptrend, sell past the hold rank or in a downtrend. No trims, no pacing, equal weight. 54 runs: two scores (`t2`, the Trend 20 board's 12- and 6-month return for risk; `t3`, the same with a 3-month return added), 10, 12, 15 and 20 slots, buy ranks 10 to 20, hold ranks 40, 60 and 100.

| Mean over the runs | | | | |
|---|---|---|---|---|
| Slots | 10: 26.1% | 12: 25.6% | 15: 25.1% | 20: 24.2% |
| Hold rank | 40: 25.8% | 60: 25.9% | 100: 24.8% | |
| Score | t2: 24.7% | t3: 26.3% | | |

Every one of the 54 runs beat v1's 21.9%; the worst made 22.7% (20 slots, buy 20, hold 100). Fewer slots made more. A hold rank of 40 to 60 beat 100. Max drawdowns stayed at -56% to -64% without a gate. The best runs were `t3` with 10 slots, at 29.8% to 29.9%.

### Iteration 3: what to add to the rank rule

Each change on five centres of iteration 2, all on `t2`. CAGR after tax:

| Change | s10 b10 h40 | s12 b12 h60 | s12 b20 h60 | s15 b15 h60 | s20 b20 h60 |
|---|---|---|---|---|---|
| none | 26.1 | 26.4 | 27.2 | 25.3 | 24.8 |
| bear-only gate | 26.4 | **27.9** | 26.4 | 25.7 | 24.1 |
| full gate | 24.5 | 25.0 | 24.7 | 21.9 | 21.1 |
| inverse-ATR weights | 24.3 | 25.6 | 25.2 | 23.5 | 23.2 |
| momentum weights | 26.3 | 27.9 | 26.8 | 26.4 | 26.3 |
| 4× ATR stop, young winners wait | 23.4 | 25.1 | 24.1 | 22.9 | 22.5 |
| 5× ATR stop, young winners wait | 26.4 | 24.2 | 24.6 | 25.4 | 21.8 |
| weekly close under 40-week EMA | 24.2 | 24.5 | 25.2 | 24.0 | 19.9 |
| sell on a close under the 200-day | 22.2 | 23.3 | 23.8 | 23.1 | 21.0 |
| sell on rank only, no trend exit | 26.2 | 27.1 | 26.2 | 24.0 | 24.6 |
| young winners do not wait | 26.0 | 24.7 | 24.2 | 24.6 | 23.2 |
| raw returns, not for risk | 25.6 | 26.6 | 23.5 | 24.4 | 22.8 |
| v1's pacing, 3 sales and 2 buys a day | 25.6 | 26.4 | 27.1 | 24.3 | 25.7 |

Max drawdown:

| Change | s10 b10 h40 | s12 b12 h60 | s12 b20 h60 | s15 b15 h60 | s20 b20 h60 |
|---|---|---|---|---|---|
| none | -62% | -62% | -63% | -60% | -61% |
| bear-only gate | -49% | -50% | -50% | -52% | -50% |
| sell on rank only | -67% | -70% | -70% | -70% | -68% |

The bear-only gate cut the worst fall by 8 to 13 points at about the same CAGR, so it stays. The trend exit is what holds the drawdown: without it the worst fall reached -70%. Inverse-ATR weights cost 1 to 2 points a year, and the trailing stops cost up to 5; only one stop run, out of 15, came out ahead, by 0.3. Momentum weights were mixed and so were left out. Letting young winners wait for long-term status added up to 3 points after tax (3.3 on v2 itself, below).

### Iteration 4: split halves, with the bear-only gate

The same grid with the gate, on the whole window and on each half from a fresh start.

| Variant | Whole | Max DD | 2006–16 | Max DD | 2016–26 | Max DD |
|---|---|---|---|---|---|---|
| t3 s10 b10 h40 | 29.9% | -56% | 28.6% | -56% | 26.3% | -34% |
| t3 s10 b15 h40 | 29.2% | -56% | 27.3% | -56% | 26.3% | -36% |
| t3 s12 b15 h40 | 28.4% | -55% | 26.8% | -55% | 25.9% | -37% |
| **t2 s12 b15 h60** (v2) | **27.9%** | **-50%** | **26.1%** | **-50%** | **30.5%** | **-37%** |
| t2 s10 b10 h60 | 27.4% | -53% | 24.3% | -53% | 31.5% | -36% |
| t2 s10 b10 h40 | 26.4% | -49% | 25.0% | -49% | 28.1% | -40% |
| t2 s15 b15 h60 | 25.7% | -52% | 24.7% | -52% | 27.6% | -33% |
| t2 s12 b15 h40 | 24.4% | -52% | 24.6% | -52% | 24.5% | -36% |
| v1 | 21.9% | -65% | 19.3% | -65% | 27.2% | -36% |
| v1 + bear-only gate | 20.7% | -58% | 17.7% | -58% | 24.6% | -32% |

The full 32-row table is in `spikes/today-v2-backtest/results/g4.jsonl`.

**Why not the top `t3` row.** `t3` with 10 slots made the most over the whole window, but all of its edge came from 2006–16. From 2016 every `t3` run made 24.5% to 26.9%, under v1's 27.2%. `t2` with 12 slots, buying the top 15 and holding to 60, beat v1 in both halves. It also needs no new score: its rank is the Trend 20 board's. That is the less curve-fitted pick.

### Iteration 5: robustness of v2

| Change to v2 | CAGR after tax | Max drawdown |
|---|---|---|
| none | 27.9% | -50% |
| 10 slots | 26.7% | -53% |
| 15 slots | 25.7% | -52% |
| buy rank 10 | 28.2% | -51% |
| buy rank 20 | 26.4% | -50% |
| hold rank 40 | 24.4% | -52% |
| hold rank 80 | 26.4% | -53% |
| hold rank 100 | 23.7% | -54% |
| no gate | 24.9% | -62% |
| t3 score | 25.1% | -52% |
| young winners do not wait | 24.7% | -55% |
| inverse-ATR weights | 24.5% | -48% |
| 4× ATR stop | 24.4% | -50% |
| v1's pacing | 26.9% | -53% |
| 0.5% slippage a side | 25.3% | -50% |

Every neighbour stayed between 23.7% and 28.2%, all above v1. Buy rank 10 made a little more than 15. 15 was kept because it is the middle of the flat region, and it gives the sector cap more names to pick from.

Year by year, before the final sale:

| Year | v1 | v2 | Nifty 500 |
|---|---|---|---|
| 2007 | 77.7% | 130.7% | 62.5% |
| 2008 | -61.9% | -48.0% | -57.1% |
| 2009 | 97.1% | 99.3% | 88.6% |
| 2010 | 22.9% | 25.3% | 14.1% |
| 2011 | -17.2% | -17.9% | -27.2% |
| 2012 | 39.5% | 40.7% | 31.8% |
| 2013 | 20.2% | 13.8% | 3.6% |
| 2014 | 73.5% | 93.9% | 37.8% |
| 2015 | 21.8% | 8.9% | -0.7% |
| 2016 | -12.6% | 0.3% | 3.8% |
| 2017 | 64.9% | 86.5% | 35.9% |
| 2018 | -4.3% | -5.4% | -3.4% |
| 2019 | 16.9% | 13.0% | 7.7% |
| 2020 | 56.9% | 67.8% | 16.7% |
| 2021 | 44.9% | 63.3% | 30.2% |
| 2022 | 3.1% | 19.9% | 3.0% |
| 2023 | 53.1% | 49.0% | 25.8% |
| 2024 | 29.1% | 38.9% | 15.2% |
| 2025 | -5.5% | -12.7% | 6.7% |
| 2026 (to 23 Nov) | 29.8% | 26.7% | -0.5% |

v2 lost to v1 in 8 of 20 years, and lost money in 4.

### Iteration 6: the 52-week high, the limit and choosing during the day

Run on 31 Dec 2026, when Kushagra asked whether a stock at its 52-week high is a good buy, at what price to buy, and whether the list should be chosen again while the market is open. Each row changes one thing on v2. The high is the highest high of the last 252 sessions.

The council found that the walk above passes the slot of a buy that did not fill to the next stock on the same day, which nobody can know in advance. The "slot kept" columns keep the slot and the sector place all day, and never fill over the limit.

| Change to v2 | CAGR after tax | Slot kept | 2006–16, slot kept | 2016–26, slot kept |
|---|---|---|---|---|
| none: limit 1% over the close | 27.9% | 28.0% | 24.8% | 31.0% |
| skip a new stock within 1% of its high | 27.8% | 26.7% | 23.7% | 30.9% |
| skip a new stock within 3% of its high | 27.1% | 25.5% | 22.5% | 29.4% |
| buy a new stock only within 3% of its high | 24.4% | 24.3% | 23.4% | 22.1% |
| no banks | 28.0% | | | |
| limit 3% under the close | 26.6% | 27.3% | 25.2% | 34.7% |
| limit 2% under | 24.3% | 27.8% | 26.9% | 31.4% |
| limit 1% under | 26.1% | 29.8% | 28.2% | 27.0% |
| limit at the close | 28.0% | 27.1% | 26.1% | 31.3% |
| limit 0.5% over | 25.7% | 27.8% | 25.7% | 26.2% |
| limit 2% over | 26.7% | 26.7% | 26.1% | 28.8% |
| limit 3% over | 26.9% | 27.1% | 24.8% | 27.3% |
| limit 5% over | 26.5% | 26.1% | 24.8% | 29.7% |
| no limit, at the next close | 25.7% | | | |
| choose and buy at the same close | 25.9% | | | |

The council also found that every table above lets a filled buy pay the lower of its limit and that day's close. A limit order left in the market all day would often pay more. Two stricter fills, with the slot kept:

| What a filled buy pays | v2 | v1 | v2, 2006–16 | v1, 2006–16 | v2, 2016–26 | v1, 2016–26 |
|---|---|---|---|---|---|---|
| always its limit, the worst case | 23.3% | 19.9% | 23.5% | 16.8% | 25.8% | 25.7% |
| the close, and only when that is within the limit | 25.8% | 21.0% | 23.3% | 18.2% | 29.6% | 24.1% |

The same two fills for v2 when it skips a new stock within 1% of its high:

| What a filled buy pays | Skips them | v2 | Skips them, 2006–16 | v2, 2006–16 | Skips them, 2016–26 | v2, 2016–26 |
|---|---|---|---|---|---|---|
| always its limit, the worst case | 24.8% | 23.3% | 23.0% | 23.5% | 28.8% | 25.8% |
| the close, and only when that is within the limit | 23.7% | 25.8% | 23.0% | 23.3% | 28.3% | 29.6% |

- **27.9% is optimistic.** With stricter fills v2 made 23.3% to 25.8% a year, with worst falls of 51% to 53%. It still beat v1, though from 2016 only by a hair in the worst case.
- **The 52-week high is no reason to skip a stock, and no reason to want one.** Skipping stocks within 1% of it did not reliably improve returns: it made less with the slot kept and when a buy pays the close, and 1.5 points a year more when a buy always pays its limit. Buying only within 3% of it made less; that was not run with the stricter fills, and only within 1% was not tested. In the event study (`results/events.txt`), stocks v2 would buy within 1% of their high beat the pool by 4.6 points over the next 126 sessions, against 6.7 for those 1% to 5% under it. Those figures are before slots, fills, tax and costs.
- **Banks cannot be judged alone.** v2 would have bought a bank 136 times, 41 of them within 1% of the high. They beat the pool by 1 to 2 points over 126 sessions, which is within noise. Leaving banks out changed nothing.
- **The limit is not finely tuned.** Limits from 3% under to 5% over all made 24% to 30%, in no order. 1% over stays.
- **Choosing again during the day has no support.** The nearest test, choosing at a close and buying at that same close, made 25.9%. It pays the close with no limit, so its fair match is the 25.7% of no limit at the next close: a tie. It also flatters itself by knowing the close. A choice at 11:00 cannot be tested: no price inside the day is stored for these stocks. So the list and its limits hold all day, and only the prices beside them move.

`high.py` works out the distance from the high, `events.py` is the event study, `grid6.py` runs the first column and `grid7.py` the slot-kept columns and the stricter fills.

## Caveats

- **Survivors only.** Only today's Nifty 500 members have prices, so every stock that fell out of the index or was delisted is missing. A copy of NSE's Nifty200 Momentum 30 on the same data made about 25% a year from Aug 2020, where the real index made about 15%. Expect real returns well under these figures. A concentrated book picks from the top of a survivor list, so it may be flattered more than a 20-stock book.
- **No dividends.** Both the rule and the Nifty 500 figure are price only.
- **One path.** About 180 runs were made on one history. The split periods, the rolling windows and the flat region around v2 make a fit to noise less likely, but do not rule it out. 2007 and 2008 alone account for much of the 2006–16 edge.
- **Today's tax law** is applied to all 20 years, and the ₹1.25 lakh exemption is per account, at ₹6 lakh of starting money.
- **A -50% fall is still possible.** v2 fell 48% in 2008 and 13% in 2025. Twelve stocks swing more than twenty.
- **Fills.** The backtest assumes a buy fills when the next session's low reaches the limit, and models no market impact beyond 0.2% a side. Midcaps at a larger size would cost more.
- **Fund ownership** has nine months of history and was not tested. Today shows it as context and it changes no call.
- **India VIX** was not tested. It is shown, not used.
