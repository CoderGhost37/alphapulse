# AlphaPulse Design System

**Palette:** Ion Signal (recommended)  
**Product:** Personal Indian stocks + mutual funds investment dashboard (web)  
**For:** Kushagra Mathur  
**Compiled:** 16 November 2026, Asia/Calcutta (IST)

This is a design system for a research and risk cockpit: end-of-day research, tax lots, rule-based alerts, optional live watchlist (Groww Trade API for stocks, AMFI NAV for funds). The UI shows **configurable signals, not stock tips**. Nothing here is investment advice, a buy/sell call, or a final logo.

Dark theme is primary. Light theme is a first-class companion, not an afterthought.

---

## 1. Critique of the current logo palette

The attached concept keeps a strong lockup — an **AP** monogram, an upward arrow, small candlesticks under the A, the **AlphaPulse** wordmark, and the tagline *FIND THE SIGNAL. TIME THE MARKET.* on a near-black field. The idea of the mark is worth keeping. The colour is not.

I sampled the file (1672×941). The field is near-black with a cold blue undertone, **`#00040C`** (about 94% of pixels). “Alpha” is near-white **`#F9F9F9`**. “Pulse” and most of the monogram sit in a neon mint, **`#00E3B6` / `#00E8B8`** (hue **168°**, saturation **1.00**). The A’s left stroke also runs a cyan gradient through **`#00A2EC`** (hue 199°). The candlesticks under the A are the same mint, drawn as up-candles. Contrast of mint on the black field is excellent (12.38:1). That is not the problem.

The problem is semantics. A typical Indian P&L green (for example `#2FBF7A`, hue **151°**) is only about **17°** away from that mint. The contrast ratio between mint and that gain green is **1.43:1** — they will not hold up as two separate channels on a holdings row, a KPI, or a chart. White text on a mint button also fails (1.66:1), so the brand colour cannot be used as a filled control. Fully saturated mint on near-black is the default crypto-terminal look; it reads as low-trust next to tax lots, AMFI NAVs, and SEBI-safe signal copy. The mark itself compounds this: mint up-candles in the logo visually say “the market goes up.” And the tagline’s “TIME THE MARKET” is the wrong claim for a dashboard that must show editable heuristics, not timing advice.

---

## 2. Alternative palettes

Brand accent must stay clearly distinct from **gain green** and **loss red**. India convention stays: **green = up, red = down**. Colour is never the only cue — always pair it with a `+`/`−` sign and an ▲/▼ (or equivalent) icon. Warning stays amber, so the brand colour must not be amber either.

### A. Ion Signal — recommended

- Dark canvas `#0B0C10`, surface `#14151C`, brand fill `#6B5CE7`, brand text/link `#A8A0FF`.
- Gain `#2FBF7A`, loss `#F07167`, warning `#E0A83A`, info `#4C9AE8`.
- **Why:** Violet (hue 246°) sits far from gain (151°) and loss (4°). Amber stays free for warnings, blue for info. White on the brand fill is **4.87:1 AA**, so primary buttons work without a second fill. It reads as a research desk, not a neon blotter.

### B. Copper Ledger

- Warm ink `#100E0C`, copper `#C4843A` (6.04:1 as text on that ink).
- **Why:** Warm, ledger-like, clearly not green. **Caveat:** white on copper fails AA (about 3.1:1), so buttons must use a darker copper fill or an outline. Copper and loss red are both warm — colour-blind users will need the sign/icon rule even more strictly.

### C. Harbour Navy

- Navy field `#0A121A`, button `#2E6B9E` (white-on-brand 5.66:1 AA), sky text `#5BA3F5`.
- **Why:** The conservative brokerage default; high trust, low drama. **Caveat:** brand and info both live in blue, so links, chart series, and “info” chips need a disciplined split (navy for chrome, sky for text, a separate chart blue).

**Recommendation: Ion Signal.** It is the only option of the three where brand, gain, loss, warning, and info are five cleanly separated hues *and* a filled primary button already passes AA.

---

## 3. Colour tokens (Ion Signal)

Contrasts use WCAG 2.1 contrast ratio, computed from relative luminance on the sRGB hex values (coefficients 0.2126 / 0.7152 / 0.0722). AA for normal text is 4.5:1; AA-large (18px bold / 24px regular) and UI components is 3:1; AAA is 7:1.

Hairline borders are decorative (about 1.3:1) and are not required to meet 3:1. Focus rings and icon-only controls must.

### Dark (primary)

| Token | Hex | Role | Contrast (computed) |
| --- | --- | --- | --- |
| `bg` | `#0B0C10` | App canvas | — |
| `surface` | `#14151C` | Cards, table, sidebar | — |
| `elevated` | `#1C1E28` | Popovers, tooltips, sheets | — |
| `border` | `#2A2D3A` | Hairline | Decorative |
| `text` | `#F4F4F7` | Primary text | 17.81:1 AAA on `bg`; 16.58:1 AAA on `surface`; 15.11:1 AAA on `elevated` |
| `text-secondary` | `#B4B6C1` | Labels, axis ticks | 9.68:1 AAA on `bg`; 9.02:1 AAA on `surface`; 8.22:1 AAA on `elevated` |
| `text-muted` | `#8A8D9A` | Meta, timestamps | 5.92:1 AA on `bg`; 5.51:1 AA on `surface`; 5.02:1 AA on `elevated` |
| `brand` | `#6B5CE7` | Filled controls, focus ring | White on brand **4.87:1 AA**. Brand as small text on `bg` is **4.01:1 AA-large only** — do not use for body/links. |
| `brand-hover` | `#7D70F0` | Hover fill | — |
| `brand-pressed` | `#5B4CD6` | Pressed fill | — |
| `brand-text` | `#A8A0FF` | Links, wordmark “Pulse”, icons on dark | 8.51:1 AAA on `bg`; 7.92:1 AAA on `surface`; 7.22:1 AAA on `elevated` |
| `brand-on` | `#FFFFFF` | Text on brand fill | 4.87:1 AA |
| `gain` | `#2FBF7A` | Up / profit text | 8.24:1 AAA on `bg`; 7.67:1 AAA on `surface`; 7.00:1 AA on `elevated` |
| `loss` | `#F07167` | Down / loss text | 6.76:1 AA on `bg`; 6.29:1 AA on `surface`; 5.74:1 AA on `elevated` |
| `warning` | `#E0A83A` | Risk, stale data, near-LTCG | 9.15:1 AAA on `bg`; 8.52:1 AAA on `surface` |
| `info` | `#4C9AE8` | Neutral notices, EOD stamp | 6.60:1 AA on `bg`; 6.15:1 AA on `surface` |

Subtle chip fills (dark): `brand-subtle` `#242241`, `gain-subtle` `#18302B`, `loss-subtle` `#40272B`, `warning-subtle` `#352D21`. Loss text on `loss-subtle` is **4.71:1 AA**.

### Light

| Token | Hex | Role | Contrast (computed) |
| --- | --- | --- | --- |
| `bg` | `#F6F5FA` | Canvas | — |
| `surface` / `elevated` | `#FFFFFF` | Cards, popovers | Use shadow + border for elevation |
| `border` | `#E2E0EA` | Hairline | Decorative |
| `text` | `#16161D` | Primary text | 18.00:1 AAA on white; 16.59:1 AAA on `bg` |
| `text-secondary` | `#5C5E6B` | Labels | 6.43:1 AA on white; 5.92:1 AA on `bg` |
| `text-muted` | `#6A6C7A` | Meta | 5.20:1 AA on white; 4.79:1 AA on `bg` |
| `brand` / `brand-text` | `#5B4CD6` | Fill, links | 6.09:1 AA on white; 5.61:1 AA on `bg`; white-on-brand **6.09:1 AA** |
| `brand-hover` | `#4C3EC4` | Hover fill | — |
| `gain` | `#0C7A49` | Up / profit text | 5.39:1 AA on white; 4.97:1 AA on `bg` |
| `loss` | `#B4342E` | Down / loss text | 6.05:1 AA on white; 5.58:1 AA on `bg` |
| `warning` | `#8A5A00` | Warnings | 5.93:1 AA on white; 5.46:1 AA on `bg` |
| `info` | `#1D6FBE` | Neutral notices | 5.16:1 AA on white; 4.76:1 AA on `bg` |

Subtle chip fills (light): `brand-subtle` `#EBEAFA`, `gain-subtle` `#E2EFE9`, `loss-subtle` `#F6E7E6`, `warning-subtle` `#F1EBE0`. Gain text on `gain-subtle` is **4.56:1 AA**; loss on `loss-subtle` is **5.04:1 AA**.

### Chart series (8)

These are *not* P&L colours. Never assign series green or red unless the series itself is a gain/loss series (e.g. a filled P&L area).

| # | Dark | Light | Contrast on canvas |
| --- | --- | --- | --- |
| 1 (brand family) | `#8B82F0` | `#5B4CD6` | 6.10:1 AA dark; 6.09:1 AA light |
| 2 | `#4C9AE8` | `#1D6FBE` | 6.60:1 AA; 5.16:1 AA |
| 3 | `#E0A83A` | `#8A5A00` | 9.15:1 AAA; 5.93:1 AA |
| 4 | `#2A9A8C` | `#0E7A6B` | 5.68:1 AA; 5.23:1 AA |
| 5 | `#D46EB7` | `#B44A8A` | 6.25:1 AA; 4.90:1 AA |
| 6 | `#8B90A0` | `#5C5E6B` | 6.14:1 AA; 6.43:1 AA |
| 7 | `#C47A3A` | `#A05E20` | 5.76:1 AA; 5.10:1 AA |
| 8 | `#7B8CDE` | `#3E4FA0` | 6.19:1 AA; 7.42:1 AAA |

Candles and day-change use `gain` / `loss` only, never the brand mint of the old logo and never chart-4 teal as a substitute for gain.

---

## 4. Typography

Free fonts, both SIL Open Font License:

- **UI:** [Inter](https://fonts.google.com/specimen/Inter) — variable, excellent at 12–14px in dense tables.
- **Numbers, tickers, NAV, prices, code:** [IBM Plex Mono](https://fonts.google.com/specimen/IBM+Plex+Mono) — tabular figures by default. Also set `font-variant-numeric: tabular-nums` on Inter when a cell stays in the sans face.

Do not use the system SF Pro as a required face (this is a web app; Inter is the consistent default). Fallback: `ui-sans-serif, system-ui` and `ui-monospace, "SF Mono", Menlo`.

### Type scale

| Token | Size / line | Weight | Use |
| --- | --- | --- | --- |
| `display` | 32 / 40 | 600 | Marketing, empty-state title |
| `title` | 24 / 32 | 600 | Screen titles |
| `heading` | 20 / 28 | 600 | Section headings, KPI values can also use this in mono |
| `subhead` | 16 / 24 | 600 | Card titles |
| `body` | 14 / 20 | 400 | Default UI copy |
| `caption` | 12 / 16 | 400 | Labels, table headers, helper text |
| `micro` | 11 / 14 | 500 | Badges, timestamps, legal one-liners |

KPI values: IBM Plex Mono, 24–32px, weight 500. Table numeric cells: 13px / 20px mono, tabular.

---

## 5. Spacing, radius, elevation, motion

**Spacing** is a 4px grid: 4, 8, 12, 16, 20, 24, 32, 40, 48, 64. Default card padding is 16; compact table row height is 44–48; KPI card padding is 16–20; section gap is 24–32.

**Radius:** `sm` 4 (chips, inputs), `md` 8 (buttons, rows), `lg` 12 (cards, sheets), `xl` 16 (modals), `full` 9999 (pills, avatars).

**Elevation:**

- Dark: no heavy drop shadows on cards. Separate layers with `surface` / `elevated` and a hairline border. Popovers may use `0 8px 24px rgba(0,0,0,0.45)`.
- Light: cards use hairline + `0 1px 2px rgba(22,22,29,0.06)`. Popovers add `0 8px 24px rgba(22,22,29,0.10)`.

**Motion:** 120ms micro (hover, colour), 180ms default (panels, tabs), 280ms slow (sheets). Easing `cubic-bezier(0.2, 0.8, 0.2, 1)`. Honour `prefers-reduced-motion: reduce` by setting durations to 0 (snap) and avoiding non-essential translation. No neon glows, no looping pulse on P&L.

---

## 6. Number formatting (India)

Use `en-IN` grouping (first group of three, then groups of two): `₹12,34,567.89` — never `₹1,234,567.89`.

```ts
const inr = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

function compactInr(value: number): string {
  const abs = Math.abs(value);
  const sign = value < 0 ? "−" : value > 0 && /* signed context */ false ? "+" : "";
  if (abs >= 1_00_00_000) return `${sign}₹${(abs / 1_00_00_000).toFixed(2)} Cr`;
  if (abs >= 1_00_000) return `${sign}₹${(abs / 1_00_000).toFixed(2)} L`;
  return inr.format(value);
}
```

Rules:

- Rupee sign is `₹` (U+20B9), prefix, no space: `₹12,340.50`.
- Signed changes always show a sign: `+₹1,240.50`, `−₹830.00`. Prefer Unicode minus U+2212 in the UI. Colour is not enough.
- Prefix an ▲ or ▼ (or a text equivalent like “Up” in the accessible name) next to the signed value.
- Flat / zero: `₹0.00` or `0.00%` in muted, no arrow.
- Day change and returns: two decimal places on `%` (`+1.24%`, `−0.80%`). Allocation weights: one decimal (`12.5%`).
- Equity LTP and P&L: two decimal places (paisa). Index points: two decimals. Mutual-fund NAV: two or four decimals, matching the AMFI file, and label the as-of date (EOD).
- Compact form (`₹1.25 Cr`, `₹45.20 L`) is for KPI totals and axis labels. Holdings tables use full `en-IN` amounts unless the column is explicitly compact.
- Tax lots and exit-load previews use full precision, never compact.

---

## 7. Data-viz rules

- India convention: **green up, red down** for candles, day change, and P&L. Do not invert this for a “global” palette.
- Never use colour alone. Every P&L and change has a sign and an icon. This is the colour-blind rule; deuteranopia in particular collapses green/red and would also have collapsed the old mint with gain green.
- Brand violet is for “this is the product / the selected series / the user’s book,” not for “this went up.”
- Chart series use the 8-colour table above. Teal (series 4) is not a stand-in for gain.
- Gridlines and axes use `text-muted` at low opacity or `border`. No glow.
- Tooltips sit on `elevated`, with mono numbers, the as-of time (IST), and EOD vs live clearly labelled. Live data is an add-on; default v1 is end-of-day.
- Empty, pre-open, and stale quotes are muted, with a source stamp, never a fake mid-price.
- A signal overlay is a rule annotation (“50×200 EMA cross, daily, after close”), never a BUY/SELL stamp on the chart.

---

## 8. Logo in the new palette (direction, not a final mark)

Keep the structure: **AP** monogram, a single upward arrow, small candlesticks, wordmark, tagline.

Recolour:

- Field: `#0B0C10` (or transparent on the app chrome). Background chart, if kept, in slate `#2A2D3A` / `#8B90A0` at low opacity — not mint.
- Monogram: the A’s left stroke in `#5B4CD6`–`#6B5CE7`, the P and the arrow in `#A8A0FF` / `#6B5CE7`. **Solid ion violet, not a mint–cyan gradient.**
- Candlesticks in the mark: slate bodies, with at most one wick in brand violet. **Do not use gain green or loss red in the logo.** The old mark’s mint up-candles implied a one-way market.
- Wordmark: “Alpha” in `#F4F4F7` (or `#16161D` on light), “Pulse” in `#A8A0FF` (dark) / `#5B4CD6` (light), solid, no green gradient.
- Tagline: `text-muted`, small caps, wide tracking. Replace the current line (see below).

The SVG in the accompanying Page is a colour treatment preview, not the final logo.

---

## 9. Tagline alternatives

Retire *FIND THE SIGNAL. TIME THE MARKET.* “Time the market” is a tip-like claim, and the product is deliberately not a timing oracle.

1. **Find the signal. Keep the context.**
2. **See the signal. You decide.**
3. **Your book, your rules, your call.**
4. **Research, lots, and alerts — not tips.**

Preferred default for the lockup: **See the signal. You decide.** It keeps “signal,” hands the decision back to Kushagra, and stays on the right side of SEBI-shaped copy if the tool is ever shared.

---

## 10. Component specs

Shared rules: 8px radius on buttons and rows, 12px on cards, 4px on chips; focus ring 2px `brand` with a 2px offset; disabled at 40% opacity, no pointer; all P&L via the number-format rules.

**KPI card.** Label in caption / muted. Value in mono 24–32px. Delta row: ▲/▼ + signed ₹ and % in gain/loss. Optional sparkline in brand (portfolio level) or gain/loss (that metric’s own series). Footer may show “EOD · 15 Nov 2026” or “Live” if the paid watchlist is on.

**Holdings table row.** Ticker (mono, 13px) + scheme/name. Qty, avg cost, LTP/NAV, market value, day P&L, total P&L, weight. Day and total P&L use signed colour + icon. A signal badge may trail the name. Row height 44–48px; hover uses `elevated` or a 4% wash. Separators are hairline.

**Alert chip.** Pill, 4–8px radius, subtle fill + tone text (info, warning, danger, or a neutral “rule met” in brand-text — not gain green, so an alert is not mistaken for a profit). Contents: time (IST), instrument, rule name. Example: `14:12 IST · RELIANCE · 50×200 EMA cross, daily close`. Never “BUY RELIANCE”.

**Signal badge.** Small pill, caption/micro. Allowed labels: `Watch`, `Rule met`, `Thesis check`, `Near LTCG`, `Stale`, `EOD`. Forbidden: `BUY`, `SELL`, `Strong buy`, `Entry`, `Exit now`.

**Chart tooltip.** Elevated surface, 8–12px radius, hairline, popover shadow. Date/time in IST. O/H/L/C or NAV in mono. Change as signed ₹ and %. Volume or AUM when relevant. Source line: “Groww last tick” vs “AMFI NAV, 15 Nov 2026”.

**Buttons.** Primary: `brand` fill, `brand-on` text, hover `brand-hover`. Secondary: transparent with `border-strong`, text primary. Ghost: no fill, text secondary, hover surface. Destructive: `loss` outline or subtle fill, `loss` text — used for revoke, disconnect, confirm sell preview, not for “the stock is down.” Height 32px compact / 36px default.

**Inputs.** Surface fill, hairline border, 4–8px radius, 36px height, 14px body. Placeholder muted. Focus: border brand + 2px ring. Error: loss border and caption. Prefix/suffix (₹, %) in mono muted.

Copy in every high-stakes surface (signal list, sell preview, alert): this is a user-editable rule or a calculation, not a recommendation.

---

## 11. Implementation notes

- Tokens live in `tokens.css`. Tailwind maps to those CSS variables in `tailwind.theme.js`. Prefer variables so dark/light is one `data-theme` toggle.
- Load Inter and IBM Plex Mono from Google Fonts or a self-hosted OFL build. Include the `tnum` capable cuts.
- Default theme is dark. Persist the user’s choice.
- IST for every timestamp shown in the UI. Convert Z/UTC source times before display.
- Do not scrape NSE, Screener, or Tickertape. Do not put secrets in the frontend.
- If this UI is later shared or used to issue personalised buy/sell calls, SEBI IA/RA questions appear. Keep the product in “signals and disclaimers” language.

Companion files:

- `tokens.css` — CSS variables for dark and light
- `tailwind.theme.js` — Tailwind `theme.extend` snippet
