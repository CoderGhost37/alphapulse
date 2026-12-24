# AlphaPulse Research Library

Approved on 23 November 2026, and Today and Fund picks on 24 November 2026. Today lists what to sell, trim, buy and add to follow the fund picks. The sidebar holds ten entries, and the research screens and the strategies' full pages sit under Settings, Advanced. The app starts in light mode and remembers a reader's theme choice.

## Tokens and brand

[tokens.css](tokens.css) defines both themes. Components use semantic variables. Keep palette values in the token file so surfaces, charts and interactive states change together.

| Role | Light | Dark |
| --- | --- | --- |
| Canvas | `#F8F4EB` | `#1C171C` |
| Surface | `#FFFCF7` | `#251E25` |
| Text | `#25202B` | `#F9F0E8` |
| Primary action | `#632F50` | `#DFAFD0` |
| Gain | `#176049` | `#91D6B2` |
| Loss | `#A13836` | `#FFAAA3` |
| Attention | `#815019` | `#F4CD93` |

Plum identifies actions, focus and selection. Green and red describe signed financial changes. Amber identifies stale data and issues needing review. For a neutral chart series, start with `--ap-chart-1` and distinguish series with labels and line styles. The wordmark uses the existing pulse icon and plum mark. The [logo concept](logo-concept-v0.png) is a reference for the mark.

- Georgia is the display face. Use it for page titles and lead research headings. Use Inter for navigation, form labels, body text and card headers.
- Use tabular figures for comparable amounts, dates, percentages and quotes. Use IBM Plex Mono in dense tables. Use the repository formatters for INR grouping, percentage signs and IST dates.
- Use the 4px spacing scale in the token file. Main content uses 32px on desktop and 16px on phones. Resting cards use a border and a 6px radius. Controls use a 4px radius. Draw elevation and a scrim around a modal sheet.
- Use stroke icons from Lucide. Pair status icons with text. Give icon-only actions an accessible name. Preserve the focus ring and respect reduced-motion preferences.

## Shared components

The shared React components use vendored [shadcn/ui](https://ui.shadcn.com/docs/components) primitives styled with AlphaPulse's CSS variables. Keep product-specific logic in the screen or shared wrapper. The primitive source and its license live in `frontend/src/components/ui/`.

| Need | Component and usage |
| --- | --- |
| Actions | Use `Button` for a clear next action. Use a secondary style for utility actions and a link for inline navigation. Use `asChild` when the primary action navigates. |
| Content | Use `Card` for a named section. Give the card a short title and put freshness and provenance next to the relevant value. |
| Form controls | Use `Input`, `NativeSelect` and `Textarea` with labels. Set `aria-invalid` and associate inline errors with the field. |
| Comparative data | Use `DataTable` for consistent numeric alignment, labeled scroll regions and accessible sorting. Stack rows whose detail must fit on phones. |
| Status | Use `StatusBadge` for short labels, `Change` for signed percentages or amounts, and `Alert` for an explanation and next step. |
| Detail and navigation | Use `Sheet` for drill-down and the phone menu. Use `Modal`, a centered dialog, for one item's details, as on Today. Keep keyboard focus in either and return it to the opener on dismissal. |
| Empty states | Use `EmptyState` with a reason and the next available action. |

## Screen patterns

- **Today.** Head the page with the fund month and its coverage. Leave out his stock value in Groww. Under it, one line counts what to sell, trim, buy and add. Then show one group per action in that order, each a list of row buttons with three columns: the company with its action as a neutral text tag, the shares and rough value, and the price sentence. Leave out an empty group and show five rows before "Show N more". A row opens its details in a `Modal` at every width: what to do, why, the sector, recent news and the prices behind it. Holdings that need no change sit in a collapsed list below, with quiet lines for unpriced holdings and the gold and silver ETFs left alone. On a phone each row stacks its three cells. Portfolio, Market and Alerts carry the book, the market and the open alerts.
- **Fund picks.** Head the page with the month and its coverage. Explain how the list is made from the API's own method sentences, then show the lists as in-page tabs: the top list, most bought, most sold, and new and dropped. Each tab is a link with the current one marked. Offer a month select only when more than one month is stored.
- **Overview.** A grid of cards, three across from 1100px, two on a tablet and one on a phone, in this order: next steps, the index fund, where the money is, the allowance, sectors, largest holdings, the two rules side by side, and freshness. Each card has a plain title, one sentence on what it is for, and a link to the page with the detail. Charts are inline SVG from the shared `LineChart`, `RingChart`, `BarList` and `Meter`, each with direct labels or a legend that names every value, so no reader needs the colours. A card that cannot be worked out shows its reason in a dashed box. Word the page only in `frontend/src/screens/overviewSentences.ts`, and a plan step only in `frontend/src/screens/pickSentences.ts`.
- **Trend 20.** Head the page with the rule in three sentences and the latest and next review dates, with one status line while a review is open. Then the money he gives the rule and what to do, both inside `PortfolioOnly`, with the unlock form in their place while the portfolio is locked: leavers, then buys, then what he already holds, each a row with the shares and rough rupees, and one plain reason. A stock that left and that he holds says, from his own buy dates when the app knows them, which shares to sell now and which to keep until they are long-term. Then the 20 with a bar of sectors, and the record: the worst fall beside every return, the rule against the equal weight of the stocks it picks from, period by period, the month-end chart against the Nifty 50, and every caveat in plain words, never behind a click. Each record table has a visible heading, and on a phone each stacked cell names its column. Word the page only in `frontend/src/screens/trendCalmSentences.ts`.
- **Mutual funds.** A locked screen. Head the page with one line on what it is for and the evidence line: the month end returns are measured to and the TER month. Then three parts. Your funds is a stacked table, one row per fund in a folio: the fund with its plan and folio, the value with its NAV date, a goal select that names the goal assumed from its category, the verdict as a neutral text tag with its reason and the month it was judged on, and when to act with the tax and exit load of selling now, of the part sold now in a split, and on the day named, each naming the units it sells and the locked units it leaves out, and each lock's date. Gaps show in an amber box beside the figure they hold back, never as a zero. Your goals is one small form per goal: years until needed and an amount. Funds for each goal shows the goals as in-page tabs; each role is a bordered section with its test in one sentence, a table of up to three funds (TER, 1, 3 and 5 year returns, the worst 12 months and the months of NAVs), the funds waiting for a tax class, and a line counting what was left out and why. Active equity roles say their past returns are not predictive. A dashed box at the foot names what the rule does not judge yet. Word the page only in `frontend/src/screens/mutualFundSentences.ts`.
- **Suggestion wording.** Write every sentence about a suggestion from the API's union of actions in `frontend/src/screens/pickSentences.ts`, one function per sentence, never as a condition in a component. Use plain words, whole rupees for prices and limits, and rough rupees for an order's size.
- **Navigation.** The sidebar is one flat list of ten entries: Today, Trend 20 Today, Overview, Strategies, Backtesting, Mutual funds, Portfolio, Market, Alerts and Settings. Collapsing it leaves a labeled icon rail. The collapse animates: the width transitions, every icon stays on the rail's middle line, and labels fade on one clipped line and stay in the layout. Log out and Lock portfolio sit at the foot, above the theme toggle, and Lock portfolio shows only while the portfolio is unlocked. On phones, open the same list from Menu. Preserve the current route indicator and the skip link.
- **Portfolio lock.** A screen marked `locked` in the registry shows the unlock card in its place while the portfolio is locked: the screen's heading, one sentence, the portfolio password and Unlock. The sidebar marks an entry that leads only to locked screens with a small lock. On an open screen, a part that reads the portfolio is left out with nothing in its place, except on Trend 20, where the money for the rule and what to do show the unlock form in their place.
- **Tabs.** Strategies, Portfolio, Market and Settings show their screens as tabs. Strategies lays every tab out the same way: what the strategy picks and how often, then its live signals beside its backtest results, with a link to its full page. Each tab has its own address, and the parent's address shows the first tab. The tab bar is a `nav` of links above the screen, with the current tab marked. The sidebar marks the parent on every tab.
- **Advanced screens.** Fund picks, Trend 20, Midcap Trend 20, Dossier, Funds, Watchlist, Rules, Sectors, Screen, Candidates and Journal stay out of the sidebar. Settings, Advanced lists each one with a line on what it is for. Add a screen to `frontend/src/screens/registry.ts` as a sidebar screen, a tab or an advanced screen, never as a second list.
- **Holdings.** Start with all-account totals, then show individual accounts and reconciliation notes. Keep sources, date and calculation details adjacent to their figures.
- **Loading and errors.** Give asynchronous sections local loading and error states. Where a last good value exists, keep it visible with its source date and a stale label. Distinguish missing data from a zero value.
- **Accessibility.** Aim for 4.5:1 contrast for normal text and 3:1 for focus indicators. Use signs, labels and icons alongside semantic color. Keep primary touch actions at least 44px tall. Check keyboard navigation, focus restoration and 320px layout after changing a shared primitive.
