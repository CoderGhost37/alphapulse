# About AlphaPulse

AlphaPulse is a private dashboard for one person, Kushagra. It covers Indian stocks, mutual funds, and gold and silver ETFs. It reads market data, his holdings and fund disclosures, works out what to do, and tells him. He places every order himself in his broker's app.

This guide explains what the app does and why. For where the code lives, read [the architecture guide](ARCHITECTURE.md).

## What the app does today

Since 24 Nov 2026 the app is a recommendation system that follows mutual fund managers. Kushagra's words were "instead of detailed research, why not track India's fund managers".

Once a month, each AMC publishes what every scheme holds. The app adds those holdings up and applies one rule:

- The fund picks are the 25 Indian stocks (`LIST_SIZE`) with the largest summed weight across India's diversified equity schemes. Sectoral and thematic schemes are left out.
- The target for each pick is its share of the total weight of the 25, capped at 10% (`MAX_WEIGHT_PCT`).
- The money the targets share is his priced stocks, less the ones he keeps, plus the money he says is waiting in Groww when he rebuilds the plan. The app cannot read Groww's cash, so a plan the job builds counts his stocks only.
- The app compares the targets with his latest Groww holdings. A pick he lacks is a Buy. A held pick that is 1 point or more off its target (`BAND_PCT`) is an Add or a Trim. A held pick inside that band is a Hold.
- A holding ranked 26 to 35 (`EXIT_RANK`) is a Keep. A holding below rank 35, or held by no fund, is a Sell.

The constants are in `backend/src/alphapulse/picks/method.py`. If a number here differs from the code, the code is right.

Every order is at the market, as soon as the month's list is out. The app has no target price and no fair value. The Fund picks screen stores nothing derived, so a change to a constant in the rule changes it at once. Three things keep what they said on the day they were built: the monthly digest, the monthly plan and Today's calls.

Change the rule only in `backend/src/alphapulse/picks/method.py`.

## Today: the daily calls

Since 23 Dec 2026 Today tells him each trading day what to buy and what to sell, when and why, from the market's own signals. There is no plan to set up and nothing to tick: Today reads his Groww holdings and refreshes by itself. His words were "one Today page that tells me every day what to buy, what to sell, when and why".

- **Score.** Each stock in his book or near the top of the Trend 20 board gets momentum points from its place on that day's board of the 200 most traded stocks (+2 in the top 20, +1 to 50, 0 to 100, -1 below that or outside the 200) and trend points from its 50- and 200-day averages (+1 when the close and the 50-day are both above the 200-day, -1 when both are below, else 0). The score is half of each.
- **Calls.** A stock he does not hold that scores 1.2 or more is a Buy. A holding that scores 1.2 or more and is worth under half a slot, as when a buy filled only in part, is a Buy of the rest, up to a slot. Its row says how much he holds; only when the day before's buy of it filled in part does it say an earlier buy filled only in part. A holding that scores -0.5 or less is a Sell. A holding worth more than two and a half slots that scores under 1.2 is a Trim, to two slots (at least one share). Any other holding is a Hold. A stock with under 200 days of prices, no close on the last session, a split, bonus or demerger pending or recent, or too little clean history for the board to rank (under a year of closes, a one-day move past the board's limits, or a corporate action in the last year) gets No call: such a stock is not counted as outside the 200. A holding outside the Nifty 500 is judged by the same history test. Only history makes a stock unranked: one priced under the board's ₹5 floor with a clean year is outside the 200.
- **Size and pace.** A slot is his stocks plus the money sales have freed, divided by 20; only holdings with a close of the last session count, so a holding with No call for a corporate action or for no close of that session is left out of it, and its value shows as unknown. A buy is the most whole shares whose cost at the limit, charges included, fits in a slot and in the money left. A buy no money could make waits as above the slot, before the money is counted, and leaves the money to the buys after it: one share with charges costs more than a slot, or for a new buy, the whole shares a slot buys come to under half a slot. The page tells the two apart by one share's cost at the limit with charges, which the route sends. A new buy the money cuts under half a slot waits for money, as does every buy after it; a top-up the money cuts buys what fits. A buy that waits takes no place in its sector. At most five stocks a sector, counting every holding except one sold in full that day. Buys are paid only from money sales have freed, as a limit order at the last close plus 1%, rounded down to NSE's tick for the price band its last close of the month before puts it in (NSE sets a stock's tick for the month from that close), for that day only. Sales are market orders of at most two slots each. At most 3 sales and 2 buys a day; the rest wait in Coming up with the reason.
- **Tax.** A sale takes only the shares his own lots say can go now: a young gain waits until it turns long-term, and Today says until when. The shares a sale or trim wants that cannot go now are counted a purchase day at a time, oldest first: that day's young gains wait until their date and its other shares wait behind them, so a trim names only the days it reaches. Each sale shows its short-term and long-term gain from his imported trades, or says why it cannot.
- **Once a day.** The `daily_calls` job builds the day once Groww has synced that morning in full and every close of the last session is stored, from 08:50 IST, and never rebuilds it. Whether an order is done comes from Groww's later syncs; a sync that left a holding unsaved, or one older than the day's, marks nothing done. On a holiday, or before the morning's build, Today shows the last day's calls under a banner that says why, headed "Orders of" that day, with nothing worded as today's; the Overview's Next steps then shows only why. Both pages word nothing as today's unless the read is fresh and its day is today's IST date: after a failed refresh, or on a page left open overnight, they say today's calls could not be read yet. Before 08:50 a day waiting for Groww says when Groww syncs; after it, only that Groww has not synced. Nothing builds once the session has closed, five minutes after the close so the 15:30 run still counts, neither the job nor `alphapulse today build`; with no day built by then, the reason is that today's calls were missed. Once the session has closed (at the calendar's close, as the route says), nothing is today's either: Today heads the day's orders "Orders of" that day and says that what is not done is worked out again the next trading morning, and the Overview's Next steps shows only that line.
- **Freed money** is an estimate, carried from the last stored day through each of Groww's daily syncs since, in order: what a count fell by at that session's close, less charges, minus what a count rose by and its charges, never below zero after a session. So a sale on one day and a buy-back on the next both count even when no day was built between them. A sale is credited only at a close of its own session. A buy with no close of its own session spent an unknown sum, so the estimate drops to zero there. A split, bonus or demerger frees no money, and neither do the shares of a company demerged into a new one, for 30 sessions from the ex-date. Each is left out only of the step between the two syncs its ex-date falls between, so a buy on Monday still spends when a split lands on Wednesday, and a buy on Tuesday still spends after a split on Monday. A split that gives the stock a new ISIN shows as one holding gone and one of its symbol new in the same step; when either has the action, neither frees or spends money, and Groww's count of the old ISIN marks no sale done.

The page's footnote says what the backtest tested, the momentum and trend bands, and that the pacing, the cap on one sale order and the sizing are untested choices. Coming up lists the sales that wait their turn ("more" only when a sale goes that day) apart from the sales whose shares all wait to turn long-term, which it lists with their dates, and a row whose sale leaves shares because young gains wait says so instead of the order cap. When some of the shares left go on later days for the order cap and the rest wait for young gains, the row names both parts with their shares.

Change the rule only in `backend/src/alphapulse/daily/rule.py`.

## The monthly plan

Until 23 Dec 2026 Today showed the month's Fund picks actions as a stored plan, so he could work through it over several days. The plan is still built and stored, and Trend 20 Today compares with it.

- The `picks_plan` job stores the plan once the month's list is usable, Groww has synced since the last session and saved every holding it listed, and every pick and every stock he holds has a price. It waits while a split or bonus may have reached the prices or Groww's count but not both: one ex after a stock's last close, or within two sessions of the sync, since Groww credits new shares a day or two late.
- The plan's share counts never change after it is built. A sale does not shrink the buys.
- Each step has a tick that he sets after he places it in Groww. The tick is a note for him. Today also says when Groww shows a step done, or shows a share count the plan did not expect. A done step leads with "Done" and what the plan said, and a step Groww shows part done leads with the shares left.
- A split or bonus after the close a step was priced on, or within two sessions of the plan's Groww sync, changes Groww's count with no trade, so Groww does not mark that step done, except a full sale Groww shows at none. Today leads that step with the warning and gives the plan's count as from before the change, and his tick still marks it done.
- A new month's list starts a new plan. When the same month's file is corrected, a plan he has not started is rebuilt. A plan he has started stays, and so does a plan he rebuilt with his cash, and Today says the list was corrected. The plan keeps each stock's standing from the list it was built from, so it still shows every step, tick and reason, even for a stock the corrected list dropped.
- Each sale shows its short-term and long-term gain, from his imported trades. The plan shows one tax estimate for all its sales together, worked out on the day it is built. A sale whose trades are not imported has no estimate. The figure then covers only the sales that could be estimated and says how many it leaves out, because a sale left out may be a loss that lowers the bill. With no sale estimated, there is no figure.
- The tax is shown apart from the cash in Groww. Groww pays him the whole sale money, and he pays the tax later.
- After a rebuild, the new plan's tax leaves out the sales he made under the earlier plan until he uploads their trades, and Today says so.
- The charges are estimates from the schedule in `backend/src/alphapulse/picks/charges.py`.
- Until a plan exists, Today shows the live actions as a preview and says why no plan was built.
- Today has a Rebuild this plan button, and a preview has a button to build the first plan. He copies Available to invest from Groww, and the app builds a new plan from today's holdings and that money, under the same conditions as the job. The old plan stays stored with its ticks, and the new one starts with none. A plan the job built says it counts his stocks only.
- A rebuild is refused in two cases besides the data waits. One is a step of any plan that he ticked after Groww's latest sync: Groww's shares are then older than his trade, so the cash he copies would count that money twice. The other is a plan on his screen that is no longer the current one.
- A split or bonus recorded only after a plan was built, with an ex-date on or before the day it was built, puts a warning on the whole plan with the rebuild button, because the plan was sized on prices and share counts from either side of it.
- `uv run alphapulse picks rebuild-plan --cash 54000` builds a new plan from the command line, whatever the state of the current one, and refuses as the screen does after a tick newer than Groww's sync. Without `--cash` it counts his stocks only.

The Bought more list is a second, separate rule in `backend/src/alphapulse/picks/conviction.py`. It lists the stocks that schemes already holding them raised, and it never changes a pick or an action.

## The Trend 20 rule

Since 28 Nov 2026 the app's long-term stock rule is Trend 20, on a page of its own. It replaced Trend and Calm, the rule of 26 Nov 2026, after a council of three models and a second round of about 60 backtests (`.data/council-2026-11-27/` in the main checkout). At the time Kushagra wanted the app to recommend stocks only; since 7 Dec 2026 his mutual funds are in scope again (see Mutual funds from a CAS). Trend 20 does not change Fund picks, Today, the monthly plan or the Telegram digest.

- Twice a year, after the last session of May and of November, the rule takes the stocks of today's Nifty 500 with a clean year of prices, and the 200 most traded of them by median daily value.
- It holds the 20 with the steadiest rise: half the 12-month and half the 6-month return, each divided by the year's volatility, as z-scores.
- A member over a year old stays while it ranks 50th or better. A member under a year old and above its entry price stays at any rank, so a gain is never sold short-term; one that has left the Nifty 500 has no stored price and leaves. A member under a year old and at or below its entry price stays only at 30th or better, so a loss is taken while it is still short-term. No more than 5 of one sector enter, and a stock that leaves at a review is not picked again at it.
- Each stock gets a twentieth of the money he gives the rule. Orders are sized only in the 30 days from a review's trade session. A stock that left is information, because the app does not know which of his shares he bought for this rule.
- For a stock that left and that he holds, the page reads his own lots when his imported trades account for exactly the shares Groww shows. A lot under a year old and above its buy price is kept until the day it turns long-term. A lot before the first such lot is sold now. Groww sells the oldest shares first, so a lot bought after one that is kept, or on the same day, waits behind it. The page falls back to "check the buy date in Groww" when Groww's sync is not his whole book today, the trades do not match, a split or bonus waits to be confirmed, a lot came from a split, bonus or demerger, a lot was bought after Groww's latest sync, or no current close says whether a young lot is in profit.
- Each signal sees its closes as they were cleaned on that day, and a stock with a jump the cleaning scaled away in the last year is not eligible.
- A review is worked out once, from the stored members of the one before, and never recomputed. It is published only once its signal session's closes are stored, and orders are sized only while Groww has synced his whole book since the previous session. The record is a fresh walk over all stored history, labelled as recomputed history, with whole shares, Groww's charges and today's tax law.
- The record flatters the rule, and the page says so first. Only today's Nifty 500 members have prices, and a copy of NSE's Nifty200 Momentum 30 index on the same 200 stocks made about 25% a year from August 2020 where the real index made about 15%.

Since 30 Nov 2026 a Trend 20 Today page, next to Today in the sidebar, shows the rule laid out as Today then laid out a plan, so he could set the two side by side. Since 23 Dec 2026 Today shows the daily calls instead, and on this page Today still means the monthly Fund picks plan, which the Telegram digest also follows. The page reads the same advice as the Trend 20 page, with the amount saved there in that browser, and Today's actions for the comparison. Beside each stock it says what Today says of it, and a card names the stocks the two part on: a member Trend 20 holds that Today sells, trims, tops up or names no action for, a stock that left or leaves at the coming review that Today keeps, tops up, only trims or names no action for, a stock that left whose own lots say to sell some shares now and keep the rest until long-term that Today sells or trims, the buys only Trend 20 makes (or, outside a review, its members not on Today's list), and the holdings Trend 20 says nothing of. What he holds is compared only while Groww's sync is his whole book. Today's stored plan keeps its actions for the month, so a step Groww shows done counts as Today holding the stock, or as no action once Groww shows none. A stock that left whose every share waits to turn long-term is tagged Wait and counted as kept, and the holdings are not compared while the advice needs reading again.

The constants are in `backend/src/alphapulse/trendcalm/rule.py`. Change the rule only there. The page states the record's caveats in plain words, and makes no forecast.

## Midcap Trend 20 and the oil note

Since 7 Dec 2026 the Trend 20 engine runs a second rule, Midcap Trend 20, on a page of its own right after Trend 20 in the sidebar. A council of three models tested about twenty ways to pick stocks (`.data/council-2026-12-07/` in the main checkout). One new rule passed, and one macro fact was worth a note. Nothing was removed: Fund picks, Trend 20, Today, Trend 20 Today, the Overview card and the Telegram digest are as they were.

- **The rule is Trend 20's, on other stocks.** It picks from the 101st to the 300th most traded of the eligible stocks of today's Nifty 500, fewer when fewer are eligible, where Trend 20 picks from the 200 most traded. The score, the May and November reviews, the 20 slots, the keep ranks, the sector cap, the record and the advice are shared. Its record starts at the review of May 2012, when its pool first held nearly 200 stocks.
- **It picks by liquidity, not by NSE's midcap list**, so it can hold a large company that trades little. A member that rises into the 100 most traded has left the pool, and the page says so.
- **Each rule stands alone.** Each has its own reviews, runs and record, and each counts his whole Groww book as its own. About 8 of the 20 are usually in Trend 20 too, and each page marks a stock the other rule's latest review holds. The mark changes no advice. Both pages use the one amount saved in the browser.
- **What the research found is on the page**, beside what it qualifies: the pool beside the exact rule, the overlap beside the members, the research replay's figures beside the record, and its falls beside the money. Today's survivors flatter this slice by about 5 to 6 points a year, and the record leaves out 2008.
- **The oil note is on the Trend 20 page only.** It says how a barrel of Brent in rupees, the latest month's average, stands against the same month a year earlier, from FRED's two monthly series, and what the research found about a cap at 1.20 or above. It is a fact beside the rule. No rule reads it, and it has no alarm and no button.

Each rule is one row of `RULES` in `backend/src/alphapulse/trendcalm/rule.py`, and what the research found is in `backend/src/alphapulse/trendcalm/research.py`.

## Comparing methods and sharing the evidence

Open **Backtesting** to compare Fund picks, Bought more, Trend 20 and the sector model. **Print / Save PDF** produces a stand-alone report for someone without a login. The page uses research data only, even when the portfolio is unlocked.

The fund table reconstructs each disclosure month from its latest stored edition. It compares the target-weight Fund picks basket and an equal-weight Bought more basket against the Nifty 50 price index over identical dates. Each test starts at the first session two months after the disclosure month and ends at the first session of the following month. The file import date is shown because a backfill can arrive later. Missing prices and known corporate actions can withhold a result. These one-month tests omit trading costs, taxes and the Fund picks rules for keeping or exiting existing holdings.

Trend 20 shows the stored portfolio replay, including annualised returns, benchmarks, worst falls, costs, taxes and sensitivity to the start or review date. The sector model shows historical ranking spreads and outcomes for research runs recorded before their measurement windows. Each section states its own dates, benchmark and data gaps.

## The Overview page

Since 26 Nov 2026 the app has an Overview page, the cockpit Kushagra chose from three mockups, with the words "dont overhaul the UI which is currently present". It changes no other screen. One route, `GET /api/overview` behind the portfolio lock, works out every card when the page reads it and stores nothing.

- **Next steps.** Today's orders that Groww does not show done yet, from the same read as Today, the first three in Today's order, and how many are left. On a day whose calls are not built yet it says why, as Today does.
- **Your money against an index fund.** Every rupee put into the holdings in the ledger, on the same days, in the Nifty 50 index without its dividends at that day's close, with a sale taking its rupees out the same way, and each flow in the month it happened. The index works a day at a time, a day's money in funding its money out first, and never sells more than it holds: past that it pays out all it has, and the card counts what each side paid out. A flow priced at a close more than 7 days old gives a reason instead of a figure. Portfolio's book and the Holdings XIRR's flows, less cash dividends; a mutual fund's NAV keeps its own. His own value is one point for today, because Upstox restates old prices after a split while past share counts are not. The comparison is withheld while Groww and the trades disagree on a holding or a split waits to be confirmed.
- **This year's tax-free allowance.** The allowance from the stored rule for today, what the realised report's long-term equity gains after set-off use of it, and equity lots at a gain that turn long-term in the next 60 days, leaving out a holding with a split waiting and a locked ELSS lot. It says when Groww shows a sale the imported trades lack, since the used figure then leaves it out.
- **Where your money is, by sector, and the largest holdings.** Portfolio's holdings and Groww's holdings with no lots, by kind against the two rules' lists, by the sector map, and the ten largest. A holding Groww and the ledger disagree on is valued at Groww's count with no gain, and each card says so. Since 23 Dec 2026 the card shows no cash: Today has no input for it.
- **The two rules and freshness.** Each rule's next action, how many of its stocks he holds and its record, from the Trend 20 rule's stored review and record; then the dates of Groww's sync, the prices, the fund list and the imported trades.

A card that cannot be worked out says why, and the others still show. When the holdings cannot be read, every card that needs them says so instead of counting nothing.

## The Mutual funds page

Funds came back in scope on 7 Dec 2026, after a council of three models (`.data/council-2026-12-07-funds/DECISIONS.md` in the main checkout). The Mutual funds page judges the funds he holds in a folio and lists the funds the rule would pick for each goal. He places every order himself. Every list and verdict is worked out when the page reads it, from the stored NAVs, AMFI's TERs, his folio lots and his goals, so a change to the rule changes the page at once.

- **Goals.** Money in funds serves one of four goals by when it is needed: emergency (any day), short (under 3 years), medium (3 to 7 years) and long (7 years or more, at most 60). He may set each goal's years and an amount; a goal he has not set shows the rule's default, marked as assumed. A horizon he sets counts down from the day he set it, so a medium goal set at 4 years has 2.4 years left eighteen months later (shown to one place, rounded down), and its equity then no longer fits; equity needs 3 full years, so 2.97 years is too few. The medium goal's equity share comes from its years left and is labelled judgment. Each held fund serves the goal its SEBI category suggests until he picks another.
- **Funds for each goal.** Each goal has roles, each a SEBI category or an index, and each role lists the first three direct growth plans that pass. A plan counts as growth only when its option, or its name when AMFI states no option, says so. Overnight, liquid, money market and arbitrage funds need 36 whole months of NAVs, no month that lost money and a TER at or below their category's median, and rank by the last 12 months' return. Index funds need a year of NAVs and rank by TER, among funds that track the Nifty 50, 100, 500 or Midcap 150 itself; an equal-weight, factor or other variant is no one's peer. The Nifty 50, 100 and 500 lists are alternatives for one core fund. Small cap and flexi cap need 60 whole months and a TER at or below their median, and rank by TER; their past returns are shown and labelled not predictive, and flexi cap offers alternatives for at most one optional fund. Each list says how many funds were left out and why, and which of those wait for data rather than failed a test, a fund missing its latest NAV among them.
- **Your funds.** Each held fund gets one verdict: keep, switch to direct, replace with a cheaper fund, exit (a sector, theme or credit risk fund, or equity in a goal with under 3 years left, an index fund the registry recognises included), stop new money (two schemes of one kind in one goal, the larger kept when a TER or, in persistent debt, a 12-month return is missing for any of them, and the reason says so, or that nothing compared tells them apart; two folios of one scheme are one fund), or withheld with its gaps. Unclaimed, segregated and flat-NAV funds, holdings whose lots do not add up, holdings whose units the latest CAS import did not confirm (it blocked the scheme in that folio, blocked a scheme there it could not name, does not list a holding it imported before or one entered by hand in a folio it covers, or confirmed units the ledger no longer holds), with the block's reasons and the statement's last day, credit-exposed debt (ultra short included), and a payout plan in a debt quartile are withheld. A switch to direct names a live direct plan of the same scheme from AMFI's TER list, the growth option for a growth plan, and says so when a payout plan's twin is the growth option; with none, it is withheld. No ELSS plan takes new money, since he is on the new tax regime, and each lot's unlock date is shown. A replacement names the top fund of the goal's list, or says the destination is pending. An active equity fund is never sold for lagging. Any switch, replacement or exit says to stop new money at once.
- **When to act.** The page chooses among a few candidate sales, each priced by the sell preview (tax and exit load), which shares the year's allowance with his shares: every unit free to sell today; the same units on each day their cost can change (when the last short-term lot at a gain turns long-term, when the exit load reaches nil, and the next 1 April); and for each of those days a split: the oldest units that add no tax or load today beyond selling them then (units at a loss, long-term units whose gain fits what is left of this year's allowance after loss set-off plus the losses this part realises or the year leaves unabsorbed, and units taxed the same today as on that day, such as slab-rate debt) go today and the rest on that day, priced on the lots the first part leaves, so one recent purchase does not hold back the rest. Each split is priced at every size those rules give, with and without the losses counted and with and without the units taxed the same, since which is cheapest turns on both years' other gains and losses. The cheapest wins, ties to the earliest day, then to the plan that sells sooner, then to the larger first part, so an exit is not held back for no saving. For a switch to direct or a dearer index fund, staying in the costlier plan until each sale's day counts too, on the units the sale sells, and the winning plan must cost less than staying for the goal's years left, even when its tax and load are nothing. The reason shown is what fell against selling today, the tax because units turned long-term, the exit load, or the tax because next year's allowance, after the sales already planned in it, took a gain this year's could not, never the date alone. Each sale shows its units, day, tax and load. The sales are listed first and planned in order, both parts of a split counted in their years before the next is priced, so no allowance is spent twice. Locked ELSS units keep their unlock dates, and with every unit locked the first unlock is the day given. A missing exit load leaves only the load unknown, and a fund whose tax class needs review withholds only the tax figure. When the latest CAS blocked a scheme and reaches into this financial year, the page says its sales this year may be missing from the tax figures.
- **The CAS statement.** Your funds shows the last day of the latest CAS, the one that runs to the latest day (of two to the same day, the one imported last), so an older statement imported again cannot clear a newer block. A fund the import reconciled says its units match that statement, as long as the ledger still holds those units on the statement's last day. A blocked import leaves the ledger as it was, so a fund it did not confirm gets no switch, sale or tax until a newer statement does; a block wins over a reconciliation of the same fund. A fund entered by hand in a folio the statement covers but does not list is withheld too, since the registrar shows no units of it there; a folio the statement lists only with an empty scheme still counts as covered, and a fund that held no units on the statement's last day, such as one bought after it, is not withheld. Every figure on Your funds comes from one read of the database, so an import that lands meanwhile cannot mix two statements. A fund entered by hand in a folio no statement covers is judged as before. An import recorded before the app kept what each statement confirmed asks for the statement again.

## What he sees

The sidebar has twelve entries.

| Entry | What it shows |
|---|---|
| Today | The day's calls: the orders to place today with the reason and tax for each, the sales and buys that wait and why, his holdings by call, and what changed since the day before. |
| Trend 20 Today | A preview, beside the monthly Fund picks plan, of what that plan would ask under the Trend 20 rule: the stocks that left to sell, the members to buy, what he already holds, and where the plan and Trend 20 part ways. On this page Today means that plan. It stores nothing and has no ticks. |
| Overview | The cockpit: today's open orders, the holdings against a Nifty 50 index fund, the year's tax-free allowance, where the money is, the sectors, the largest holdings, the two rules side by side and how fresh the data is. |
| Fund picks | The top 25 stocks, the month's movers, and the Bought more list of stocks that fund managers kept buying. |
| Trend 20 | The long-term stock rule: its 20 stocks, what to do with the money he gives it in the 30 days after a review, and its record against the Nifty 50 with every caveat. A note says how Brent in rupees stands against a year earlier. |
| Midcap Trend 20 | The same rule on the 101st to 300th most traded stocks, laid out as the Trend 20 page is, with what the research found about it. |
| Backtesting | A printable comparison of stock selections, the Trend 20 portfolio replay, and historical and forward sector rankings. |
| Mutual funds | A verdict on each fund he holds in a folio, with why and when, his four goals, and the funds the rule picks for each goal. |
| Portfolio | Holdings, with the Groww trade export and the mutual fund statement (CAS) uploads, and the Tax tab with tax lots, the sell preview and realised gains. |
| Market | The Nifty 50 strip, FII and DII flows, and the News tab. |
| Alerts | The inbox of suggestions and reminders. |
| Settings | Settings, the System tab with jobs and connections, and the Advanced tab. |

The Advanced tab lists the screens that stay outside the sidebar: Dossier, Funds, Watchlist, Rules, Sectors, Screen, Candidates and Journal.

The app also copies some suggestions to Telegram. Those are the monthly fund picks digest (which since 23 Dec 2026 points to Fund picks, not Today), rule events, an expiring Upstox token, the reminder for AMC files, and a failure of a job that the picks depend on.

## What the app never does

- It never places, changes or cancels an order. It has no code that could.
- It never scrapes a website. [The data sources guide](DATA-SOURCES.md) lists what it may read.
- It never sends a confidential document to an AI provider. Only documents that Kushagra marked as safe to send go to OpenAI, under a monthly cap that he sets, US$10 by default.
- It never holds money as a float. Every amount is an exact decimal from the database to the screen.

## Who can see what

The app has one login password. Nothing listens on a public interface. Kushagra reaches the app over his tailnet.

The portfolio lock is a second password. With it set, someone who has the login password sees the general screens and nothing of his book. Today, Trend 20 Today, Overview, Mutual funds, Portfolio, Alerts and Rules show an unlock card until that browser enters the portfolio password. The api enforces the lock, so the frontend cannot leak a locked route.

## What is built but paused

The app was first designed around a top-down research funnel. The funnel reads macro data, scores sectors with Z-scores, screens the Nifty 500, and compares companies inside a sector. That work is built and kept in the backend. Its Sectors, Screen, Candidates, Dossier and Journal screens are advanced screens. Its Sources, Themes and Review screens were removed from the frontend, and their routes and tables remain. Fund picks replaced the funnel as the way the app recommends, so no funnel item is next unless Kushagra asks.

The two plans are the design record. Both predate fund picks, and each opens with a note that says so:

- [The build plan](plan-fable.md) is the design of the dashboard, with the numbered build-order items that `PROGRESS.md` refers to.
- [The research funnel plan](plan-research-funnel.md) is the design of the funnel, with phases R0 to R8.

## Mutual funds from a CAS

Since 7 Dec 2026 his mutual funds are in scope again: he wants the app to judge them and say what to buy, switch or sell. Groww's API has no mutual fund endpoint, so his fund units come from a CAMS and KFintech Detailed CAS, a PDF he requests from CAMS with a password he chooses. He uploads it on Portfolio, Holdings, or runs `alphapulse cas import`. Check shows what an import would do and writes nothing; Import then stores exactly what was checked. Each folio becomes a folio account and each scheme's transactions become ledger rows with FIFO lots, but only when they account for the whole holding: the lots must end at exactly the units the statement closes with. A scheme the import cannot treat safely, such as one with a gift, a merger, a transmission or transfer, bonus units, a segregated portfolio, a statement that starts after the first purchase, a statement that corrects or reverses a row stored before, a scheme the statement lists twice in one folio with different rows or under a heading that fails its checks or prints no ISIN, or a closed or merged scheme no longer in AMFI's file, is left untouched and listed with the reason. Nothing repairs a blocked scheme yet, and a blocked scheme's realised gains are missing from the tax figures; the Mutual funds page withholds every unit-specific action on it. The PDF and the password stay in memory and are never kept. The verdicts on his funds are on [the Mutual funds page](#the-mutual-funds-page).

`PROGRESS.md` at the repo root says what is built, what was decided and when, and what is next.

## Words this repo uses

| Word | Meaning |
|---|---|
| The book | Kushagra's holdings, their quantities and values, his trades, gains and tax, and what to do about a holding. |
| Fund month | One month of AMC portfolio disclosures, stored whole from one file. |
| Pick | One of the 25 stocks on the fund picks list. |
| Call | What Today says of one stock on one day: Buy, Sell, Trim, Hold or No call. |
| Slot | On Today, a twentieth of his stocks plus the money sales have freed: the size of one buy. On the Trend 20 pages, a twentieth of the money he gives that rule. |
| Freed money | Today's estimate of the money his sales have left in Groww, from Groww's share counts, which pays for buys. |
| Review | One of a trend rule's twice-yearly changes of its 20 stocks, named by its trade session. |
| Trend | A stock's rank by steady rise among the stocks its rule picks from: the 200 most traded for Trend 20, the 101st to 300th for Midcap Trend 20. |
| Pool | The stocks a trend rule picks from at a review, by their place in traded value. |
| Suggestion | One item in the Alerts inbox. A rule event, a reminder, a job failure or the monthly digest becomes one. |
| Rule event | One time a rule fired on a session, stored with every input. |
| Raw artifact | A file a job downloaded or Kushagra uploaded, kept on disk by its content hash. |
| Ledger | His transactions as entered or imported. |
| CAS | A Consolidated Account Statement of mutual fund folios. The app reads the Detailed one from CAMS and KFintech, which lists every transaction. |
| Folio | His account with one AMC, which holds his units of its schemes. |
| Lot | One purchase, tracked until it is sold. The lots give the tax figures. |
| Session | A trading day on NSE, in IST. |
| Tier A metric | A company metric that is worked out from stored statements. Tier B metrics come only from uploaded documents. |
| Goal | What money in mutual funds is for, by when it is needed: emergency, short, medium or long. |
| Followed name | A stock, ETF or index that the feed subscribes to, because he holds it, watches it, or the market strip shows it. |
