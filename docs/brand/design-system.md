# AlphaPulse Research Library

Approved on 23 November 2026. Today opens on portfolio value and the market close. The sidebar holds five entries, and the research screens sit under Settings, Advanced. The app starts in light mode and remembers a reader's theme choice.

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
| Detail and navigation | Use `Sheet` for drill-down and the phone menu. Keep keyboard focus in the sheet and return it to the opener on dismissal. |
| Empty states | Use `EmptyState` with a reason and the next available action. |

## Screen patterns

- **Today.** Lead with portfolio value, then Nifty 50 and its market context. Follow with attention items, open alerts, watchlist movers and headlines. Keep research runs and sector scores on their own screens.
- **Navigation.** The sidebar is one flat list of five entries: Today, Portfolio, Market, Alerts and Settings. Collapsing it leaves a labeled icon rail. On phones, open the same list from Menu. Preserve the current route indicator and the skip link.
- **Tabs.** Portfolio, Market and Settings show their screens as tabs. Each tab has its own address, and the parent's address shows the first tab. The tab bar is a `nav` of links above the screen, with the current tab marked. The sidebar marks the parent on every tab.
- **Advanced screens.** Dossier, Funds, Watchlist, Rules, Sectors, Screen, Candidates and Journal stay out of the sidebar. Settings, Advanced lists each one with a line on what it is for. Add a screen to `frontend/src/screens/registry.ts` as a sidebar screen, a tab or an advanced screen, never as a second list.
- **Holdings.** Start with all-account totals, then show individual accounts and reconciliation notes. Keep sources, date and calculation details adjacent to their figures.
- **Loading and errors.** Give asynchronous sections local loading and error states. Where a last good value exists, keep it visible with its source date and a stale label. Distinguish missing data from a zero value.
- **Accessibility.** Aim for 4.5:1 contrast for normal text and 3:1 for focus indicators. Use signs, labels and icons alongside semantic color. Keep primary touch actions at least 44px tall. Check keyboard navigation, focus restoration and 320px layout after changing a shared primitive.
