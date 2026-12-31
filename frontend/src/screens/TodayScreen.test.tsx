import { act, screen, within } from '@testing-library/react'
import Big from 'big.js'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AuthState } from '../api/auth'
import { restartLive, type LiveQuote } from '../api/live'
import { TODAY, type Today, type TodayBuy } from '../api/today'
import { formatAboutInr, formatRupees } from '../lib/format'
import { FakeEventSource, feed } from '../test/eventSource'
import { renderApp } from '../test/renderApp'
import { buy, day, hold, market, noCall, sell, today, trim } from '../test/today'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stub(answer: Today | Response) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname
      if (path === '/api/today') return answer instanceof Response ? answer : json(answer)
      if (path === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null })
      return json({})
    }),
  )
}

/** The day is on screen, past the portfolio gate, which heads its card Today too. The host these tests run on is shared, so the wait is generous. */
async function shown() {
  return screen.findByText(/^From Groww at /, {}, { timeout: 10_000 })
}

function region(name: string | RegExp) {
  return within(screen.getByRole('region', { name }))
}

/** The row button that selects a stock's call. */
function row(symbol: string) {
  return screen.getByRole('button', { name: new RegExp(`\\b${symbol}\\b`) })
}

/** Selects a stock's row and returns its detail. */
async function open(symbol: string) {
  await userEvent.click(row(symbol))
  return region(`${symbol}, in detail`)
}

function buyNames() {
  return within(screen.getByRole('region', { name: 'What to buy' }))
    .getAllByRole('button', { pressed: false })
    .map((b) => b.textContent)
}

// The test day is Wed 23 Dec 2026, at 10:30 IST, on a 1024px screen unless a test says otherwise.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-23T05:00:00Z'))
})

afterEach(() => {
  vi.useRealTimers()
})

describe('Today with calls', () => {
  it('heads the page with the day, where the data is from and when the session closes', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.getByText('Wed 23 Dec 2026')).toBeInTheDocument()
    expect(screen.getByText('From Groww at 08:50:00 IST and the close of Tue 22 Dec 2026.')).toBeInTheDocument()
    expect(screen.getByText('Closes at 15:30 IST')).toBeInTheDocument()
  })

  it('sums the day up: the orders, the money per new stock, the slots taken and the stock value', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    const term = (label: string) => screen.getByText(label, { selector: 'dt' }).nextElementSibling
    expect(term('Today’s orders')).toHaveTextContent('2 sells · 2 buys')
    expect(term('Money per new stock')).toHaveTextContent('≈ ₹51,100')
    expect(term('Slots taken')).toHaveTextContent('9 of 12')
    expect(term('Slots taken')?.nextElementSibling).toHaveTextContent('Freed by sales ₹0, an estimate')
    expect(term('Stock value')).toHaveTextContent('₹6,13,749')
  })

  it('shows the market regime with the Nifty 500, the breadth and India VIX', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    const strip = region('Market')
    expect(strip.getByText('Green')).toBeInTheDocument()
    expect(strip.getByText('Buys go on.')).toBeInTheDocument()
    expect(strip.getByText('Nifty 500 23,411, 4.2% over its 200-day average of 22,470')).toBeInTheDocument()
    expect(strip.getByText('62.5% of the pool over its 50-day average')).toBeInTheDocument()
    expect(strip.getByText('India VIX 13.4 on 20 Nov 2026, context only')).toBeInTheDocument()
  })

  it('says a narrow market is amber and buys go on', async () => {
    stub(today({ day: day({ market: market({ regime: 'amber', breadth: '41.0' }) }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(region('Market').getByText('Buys go on, but the market is narrow: under 50% of the pool is over its 50-day average.')).toBeInTheDocument()
  })

  it('withholds every new buy while the Nifty 500 is under its 200-day average', async () => {
    const down = (symbol: string) => buy({ stock: { isin: symbol, symbol, name: symbol, sector: null }, order: null, later: 'market_down' })
    const red = market({ regime: 'red', nifty500: '21000.00', nifty500_vs_ema_pct: '-6.54' })
    stub(today({ day: day({ market: red, calls: [down('ETERNAL'), down('DIVISLAB'), hold()] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const strip = region('Market')
    expect(strip.getByText('Red')).toBeInTheDocument()
    expect(strip.getByText('No new buys while the Nifty 500 is under its 200-day average. Sales and holds go on.')).toBeInTheDocument()
    expect(strip.getByText('Nifty 500 21,000, 6.5% under its 200-day average of 22,470')).toBeInTheDocument()
    expect(region('What to buy').getByText('Market down: no new buys')).toBeInTheDocument()
    expect(within(row('ETERNAL')).getByText('waits: the Nifty 500 is under its 200-day average')).toBeInTheDocument()
    expect(screen.queryByLabelText('Cash to deploy today (₹)')).not.toBeInTheDocument()
  })

  it('shows no regime and the money freed on a day built before Today v2', async () => {
    stub(today({ day: day({ rule_version: 1, market: null, kept: null }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.queryByRole('region', { name: 'Market' })).not.toBeInTheDocument()
    expect(screen.getByText('Freed by sales', { selector: 'dt' }).nextElementSibling).toHaveTextContent('₹0')
    expect(screen.getByText('These calls were made under the rule of that day, which paced its sales a few a day.')).toBeInTheDocument()
  })

  it('lists only the sales to place today, each with its size, rupees and what Groww shows', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    const sales = region('Sell today')
    expect(sales.getAllByRole('button').map((b) => b.textContent)).toEqual(['RELIANCE 49 of 130 all long-term ≈ ₹60,500 at the last close Open ₹1,235.00 Close of 22 Dec 2026', 'TMPV all 104 ≈ ₹1,28,000 at the last close Open ₹1,235.00 Close of 22 Dec 2026'])
    expect(sales.getByText('Market orders')).toBeInTheDocument()
    expect(sales.getByText('A stock is sold once its rank falls past 60, it leaves the 200 most traded, or its trend turns down. Each sale sells every share your lots let go today.')).toBeInTheDocument()
  })

  it('opens a sale’s detail on a click, with its reasons and tax through Change, and switches on the next', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.queryByRole('region', { name: /in detail$/ })).not.toBeInTheDocument()
    const detail = await open('RELIANCE')
    expect(row('RELIANCE')).toHaveAttribute('aria-pressed', 'true')
    expect(detail.getByText('market order · ≈ ₹60,500 at the last close')).toBeInTheDocument()
    expect(detail.getByText(/Sold because its rank fell past 60 and its trend turned down\./)).toBeInTheDocument()
    expect(detail.getByText(/Momentum: rank 150 of the 200 most traded stocks/)).toBeInTheDocument()
    expect(detail.getByText('Trend: ₹1,235 is under its 50-day average of ₹1,300 and under its 200-day average of ₹1,350; the 50-day is under the 200-day.')).toBeInTheDocument()
    expect(detail.getByRole('heading', { name: 'Tax on 49 shares' })).toBeInTheDocument()
    expect(detail.getByText('Oldest shares first, on these 49:', { exact: false })).toBeInTheDocument()
    expect(detail.getByText('−₹600', { exact: false })).toBeInTheDocument()

    const next = await open('TMPV')
    expect(screen.queryByRole('region', { name: 'RELIANCE, in detail' })).not.toBeInTheDocument()
    expect(row('RELIANCE')).toHaveAttribute('aria-pressed', 'false')
    expect(next.getByText('No tax figure: your imported trades do not account for the shares Groww shows.')).toBeInTheDocument()
  })

  it('closes the detail on Escape and puts focus back on its row', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    await open('RELIANCE')
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('region', { name: 'RELIANCE, in detail' })).not.toBeInTheDocument()
    expect(row('RELIANCE')).toHaveFocus()
    await open('RELIANCE')
    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('region', { name: 'RELIANCE, in detail' })).not.toBeInTheDocument()
  })

  it('marks a buy of a stock he does not hold as New, with its limit, size, exit line and long-term date', async () => {
    stub(today({ day: day({ calls: [buy(), hold()] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const buyRow = within(row('ETERNAL'))
    expect(buyRow.getByText('New')).toBeInTheDocument()
    expect(buyRow.getByText('Rank 4 · Stop loss ₹280 (−16.8%)')).toBeInTheDocument()
    expect(buyRow.getByText('₹336.35')).toBeInTheDocument()
    expect(buyRow.getByText('up to ₹50,789 before charges')).toBeInTheDocument()
    expect(buyRow.getByText('151 shares')).toBeInTheDocument()
    expect(region('What to buy').getByText('New is a stock you do not hold yet. Top up adds to one you hold.')).toBeInTheDocument()
    const detail = await open('ETERNAL')
    expect(detail.getByText('limit ₹336.35, today only · up to ₹50,789 before charges')).toBeInTheDocument()
    const level = (label: string) => detail.getByText(label, { selector: 'dt' }).nextElementSibling
    expect(level('Buy at')).toHaveTextContent('₹336.35, today only: 1% over the close, down to NSE’s tick.')
    expect(level('Amount')).toHaveTextContent('One slot: ₹51,146, 151 shares at the limit with charges.')
    expect(level('Buy when')).toHaveTextContent('Today until 15:30 IST. Place the limit order any time the market is open: it buys at the limit or less, or not at all. If it does not fill, drop it: the next trading morning’s calls decide again.')
    expect(level('Stop loss')).toHaveTextContent('₹280, 16.8% under the limit. About ₹8,509 less on 151 shares if sold there, before charges.The 200-day average. Once a day’s close and the 50-day average (₹310 now) are both under it, sell the next trading day.')
    expect(level('Sell when')).toHaveTextContent('No fixed date and no profit target. Sell on the day Today lists it under Sell: once its rank falls past 60, it leaves the 200 most traded, or its stop loss is met. Shares under a year old and at a gain wait until they turn long-term.')
    expect(level('Daily range')).toHaveTextContent('Moves ₹10 a day on average over 14 days (3.0% of the close), context only.')
    expect(level('Long-term')).toHaveTextContent('Shares bought today turn long-term on 24 Dec 2027.')
    expect(detail.queryByRole('heading', { name: /^Tax/ })).not.toBeInTheDocument()
  })

  it('says when and at what price to sell, over the list and in a sale’s detail', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    const when = 'Today until 15:30 IST. The last half hour is closest to the backtest, which used the closing price.'
    expect(region('Sell today').getByText(when)).toBeInTheDocument()
    expect(region('What to buy').getByText('Today until 15:30 IST. Place the limit order any time the market is open: it buys at the limit or less, or not at all.')).toBeInTheDocument()
    const detail = await open('RELIANCE')
    const level = (label: string) => detail.getByText(label, { selector: 'dt' }).nextElementSibling
    expect(level('Sell when')).toHaveTextContent(when)
    expect(level('Sell price')).toHaveTextContent('Market order, no limit: about ₹1,235.00 a share (Close of 22 Dec 2026). You get the price at the moment you sell.')
  })

  it('gives no time to place an order that waits or an earlier day’s, and says when a hold is already under its stop loss', async () => {
    const waiting = buy({ order: null, later: 'book_full' })
    const under = hold({ facts: { ...hold().facts, close: '1400.00', trend: 0 } })
    stub(today({ day: day({ calls: [waiting, under] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.queryByText(/The last half hour|Place the limit order/)).not.toBeInTheDocument()
    const buying = await open('ETERNAL')
    expect(buying.queryByText('Buy when')).not.toBeInTheDocument()
    expect(buying.queryByText(/if sold there/)).not.toBeInTheDocument()
    expect((await open('INFY')).getByText(/The close is already under it, so the 50-day decides\./)).toBeInTheDocument()
  })

  it('puts What to buy above Sell today', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    const buys = screen.getByRole('region', { name: 'What to buy' })
    const sales = screen.getByRole('region', { name: 'Sell today' })
    expect(buys.compareDocumentPosition(sales) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('ranks every buy and says why each without an order waits', async () => {
    const waiting = (symbol: string, later: 'book_full' | 'sector_cap') => buy({ stock: { isin: symbol, symbol, name: symbol, sector: null }, order: null, later })
    stub(today({ day: day({ kept: 12, calls: [waiting('ETERNAL', 'book_full'), waiting('DIVISLAB', 'sector_cap')] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(buyNames()).toEqual(['1. ETERNAL New Rank 4 · Stop loss ₹280 (−16.8%) waits: all 12 slots are taken ₹333.00 Close of 22 Dec 2026', '2. DIVISLAB New Rank 4 · Stop loss ₹280 (−16.8%) waits: its sector already has 3 stocks ₹333.00 Close of 22 Dec 2026'])
    expect(region('What to buy').getByText('Book full: 12 of 12')).toBeInTheDocument()
  })

  it('counts only new stocks, not top-ups, toward the slots today’s buys fill', async () => {
    const placed = (symbol: string, held: string) => buy({ held, stock: { isin: symbol, symbol, name: symbol, sector: null } })
    const waits = buy({ stock: { isin: 'W', symbol: 'WAITS', name: 'Waits', sector: null }, order: null, later: 'book_full' })
    stub(today({ day: day({ kept: 10, calls: [placed('A', '0'), placed('B', '10'), placed('C', '0'), waits] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(region('What to buy').getByText('Slots full after 2 new stocks')).toBeInTheDocument()
  })

  it('splits the cash he types over the buys in rank order, without changing a call', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    const cash = screen.getByLabelText('Cash to deploy today (₹)')
    expect(screen.getByText('Optional. Splits your cash over today’s buys in rank order; it changes no call.')).toBeInTheDocument()
    await userEvent.type(cash, '60,000')
    expect(screen.getByText('About ₹56,900 goes to the buys in rank order, ₹3,100 left; a buy further down gets fewer shares or none.')).toBeInTheDocument()
    expect(within(row('ETERNAL')).getByText('₹50,849 with charges')).toBeInTheDocument()
    expect(within(row('ETERNAL')).getByText('151 shares')).toBeInTheDocument()
    expect(within(row('DIVISLAB')).getByText('1 of 8 shares')).toBeInTheDocument()
    expect((await open('DIVISLAB')).getByText('Cash to deploy today (₹)', { selector: 'dt' }).nextElementSibling).toHaveTextContent('1 of 8 shares, ₹6,050 with charges')
    await userEvent.clear(cash)
    await userEvent.type(cash, '200000')
    expect(screen.getByText('Enough for every buy, about ₹1,00,747 left.')).toBeInTheDocument()
    expect(within(row('DIVISLAB')).getByText('8 shares')).toBeInTheDocument()
    await userEvent.clear(cash)
    await userEvent.type(cash, 'abc')
    expect(screen.getByText('Optional. Splits your cash over today’s buys in rank order; it changes no call.')).toBeInTheDocument()
    expect(within(row('DIVISLAB')).getByText('up to ₹48,320 before charges')).toBeInTheDocument()
  })

  it('shows the first 8 buys, then the rest on Show N more', async () => {
    const many = Array.from({ length: 10 }, (_, i) => buy({ stock: { isin: `B${i}`, symbol: `BUY${i}`, name: `Buy ${i}`, sector: null }, order: null, later: 'book_full' }))
    stub(today({ day: day({ calls: many }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(buyNames()).toHaveLength(8)
    const more = screen.getByRole('button', { name: 'Show 2 more' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(more)
    expect(buyNames()).toHaveLength(10)
    expect(screen.getByRole('button', { name: 'Show fewer' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('says fund ownership is context only', async () => {
    stub(today({ day: day({ calls: [buy({ facts: { ...buy().facts, conviction_rank: 11 } })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const detail = await open('ETERNAL')
    expect(detail.getByText('Fund managers rank it 3 by how much they hold, and 11 by how much they kept buying. This is context and does not change the call.', { exact: false })).toBeInTheDocument()
  })

  it('marks the rank against the buy and hold ranks, and the trend', async () => {
    stub(today({ day: day({ calls: [buy(), hold({ facts: { ...hold().facts, rank: 40, trend: 0 } })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const momentum = (await open('ETERNAL')).getByText(/^Momentum: rank 4 of the 200 most traded stocks/).closest('li')!
    expect(momentum).toHaveTextContent('In its favour:')
    expect(momentum).toHaveTextContent('Bought at rank 15 or better, sold past 60.')
    const held = await open('INFY')
    expect(held.getByText(/^Momentum: rank 40/).closest('li')).toHaveTextContent('Context:')
    expect(held.getByText(/^Trend:/).closest('li')).toHaveTextContent('Context:')
  })

  it('says the stock total leaves out a holding with no usable price', async () => {
    stub(today({ day: day({ calls: [...day().calls, noCall({ value: null, why: 'no_close' })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.getByText('Without JPL, which has no usable price.')).toBeInTheDocument()
  })

  it('names the shares bought after a waiting gain as waiting behind it', async () => {
    const waiting = sell({ stock: { isin: 'INE021A01026', symbol: 'ASIANPAINT', name: 'Asian Paints', sector: 'Materials' }, held: '40', order: null, later: 'long_term', tax: { short_gain: '0.00', long_gain: '0.00', waits: [{ quantity: '10', long_term_from: '2027-08-02' }], behind: '30', short: [] } })
    stub(today({ day: day({ calls: [waiting] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const sales = region('Sales waiting')
    expect(sales.getByText('1 waits for young gains to turn long-term')).toBeInTheDocument()
    expect(sales.getByText('ASIANPAINT: waits until young gains turn long-term: 10 shares at a gain from 2 Aug 2027; 30 other shares wait too, since a demat sells the oldest shares first.')).toBeInTheDocument()
    const detail = await open('ASIANPAINT')
    expect(detail.getByText('30 shares bought after them wait too, since a demat sells the oldest shares first.')).toBeInTheDocument()
  })

  it('tops up a small holding to a slot, and counts what he holds', async () => {
    stub(today({ day: day({ calls: [buy({ held: '10', order: { shares: 26, limit: '336.35', amount: '8745.10' } })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(within(row('ETERNAL')).getByText('Top up · 10 held')).toBeInTheDocument()
    expect(within(row('ETERNAL')).getByText('26 more to your 10')).toBeInTheDocument()
    const detail = await open('ETERNAL')
    expect(detail.getByText(/You hold ₹3,330 of it, under half a slot; this buys up to one slot\.$/)).toBeInTheDocument()
    expect(detail.queryByText(/filled only in part/)).not.toBeInTheDocument()
  })

  it('says a buy that filled in part the day before buys the rest', async () => {
    const since = { previous: '2026-12-22', done: [], partly: ['ETERNAL'], new: [] }
    stub(today({ day: day({ since, calls: [buy({ held: '10', order: { shares: 26, limit: '336.35', amount: '8745.10' } })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const detail = await open('ETERNAL')
    expect(detail.getByText(/An earlier buy filled only in part; this buys the rest of the slot\.$/)).toBeInTheDocument()
  })

  it('says why a stock the board cannot rank has no call', async () => {
    stub(today({ day: day({ calls: [hold(), { verb: 'no_call', stock: { isin: 'INE0J1Y01017', symbol: 'JPL', name: 'Jaiprakash Power', sector: null }, held: '100', value: '1800.00', why: 'unranked' }] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(region(/^Hold\b/).getByText('JPL: too little clean history to rank')).toBeInTheDocument()
    expect(region('Sell today').getByText('Nothing to sell today.')).toBeInTheDocument()
    expect(region('What to buy').getByText('Nothing to buy.')).toBeInTheDocument()
  })

  it('words a trim from a day built before Today v2 by what it keeps', async () => {
    stub(today({ day: day({ calls: [trim()], rule_version: 1, market: null, kept: null }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(within(row('HDFCBANK')).getByText('TRIM')).toBeInTheDocument()
    expect(within(row('HDFCBANK')).getByText('25 of 60')).toBeInTheDocument()
    expect(screen.getByText('Today’s orders', { selector: 'dt' }).nextElementSibling).toHaveTextContent('0 sells · 1 trim · 0 buys')
    const detail = await open('HDFCBANK')
    expect(detail.getByText('Trimmed to 35 shares under the rule of that day, which cut a holding that grew too large.')).toBeInTheDocument()
    expect(detail.getAllByText('Context:').length).toBeGreaterThan(0)
  })

  it('says young gains are why a sale leaves shares', async () => {
    const waiting = sell({ held: '130', order: { shares: 118, amount: '145730.00' }, tax: { short_gain: '0.00', long_gain: '-3000.00', waits: [{ quantity: '10', long_term_from: '2027-09-02' }], behind: '2', short: [] } })
    stub(today({ day: day({ calls: [waiting] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const detail = await open('RELIANCE')
    expect(detail.getByText(/The other 12 shares wait until young gains turn long-term, the first on 2 Sep 2027\./)).toBeInTheDocument()
    expect(detail.queryByText(/on later days/)).not.toBeInTheDocument()
  })

  it('names both the shares that go on later days and those that wait for long-term', async () => {
    const both = sell({ held: '130', order: { shares: 49, amount: '60515.00' }, tax: { short_gain: '0.00', long_gain: '-3000.00', waits: [{ quantity: '10', long_term_from: '2027-09-02' }], behind: '2', short: [] } })
    stub(today({ day: day({ calls: [both] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const detail = await open('RELIANCE')
    expect(detail.getByText(/ 69 shares go on later days\. After them, 12 shares wait until young gains turn long-term, the first on 2 Sep 2027\./)).toBeInTheDocument()
  })

  it('says which shares a sale sells short-term and how many days each was from long-term', async () => {
    const young = sell({ tax: { short_gain: '1200.00', long_gain: '0.00', waits: [], behind: '0', short: [{ quantity: '30', long_term_from: '2027-06-02' }] } })
    stub(today({ day: day({ calls: [young] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(within(row('RELIANCE')).getByText('30 short-term')).toBeInTheDocument()
    expect((await open('RELIANCE')).getByText(/Sold short-term, at 20% on a gain: 30 shares long-term from 2 Jun 2027, in 161 days\./)).toBeInTheDocument()
  })

  it('states the trend’s real comparisons and a high it is at', async () => {
    const at = buy({ facts: { ...buy().facts, close: '95.00', ema50: '90.00', ema200: '100.00', trend: 0, from_high: '-0.4' } })
    stub(today({ day: day({ calls: [at] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const detail = await open('ETERNAL')
    expect(detail.getByText('Trend: ₹95 is above its 50-day average of ₹90 and under its 200-day average of ₹100; the 50-day is under the 200-day.')).toBeInTheDocument()
    expect(detail.getByText('Its last close was 0.4% under its 52-week high. That is no reason to skip it: in the backtest, skipping stocks within 1% of their high did not reliably improve returns, and buying only stocks within 3% of it made less.')).toBeInTheDocument()
  })

  it('says a bank near its high had too few cases, and nothing of a stock further from its high', async () => {
    const bank = buy({ stock: { isin: 'B', symbol: 'ABANK', name: 'A Bank', sector: 'banks' }, facts: { ...buy().facts, from_high: '0' } })
    stub(today({ day: day({ calls: [bank, buy()] }) }))
    renderApp('/')
    await shown()
    expect((await open('ABANK')).getByText(/^It last closed at its 52-week high\. .* There were too few banks near their high to judge them on their own\.$/)).toBeInTheDocument()
    expect((await open('ETERNAL')).getByText('Its last close was 2.1% under its 52-week high.')).toBeInTheDocument()
  })

  it('says, folded at the foot, how the calls are made and what the backtest found', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    const how = screen.getByText('How this works').closest('details')!
    expect(how).not.toHaveAttribute('open')
    const text = within(how).getByText(/^How the calls are made/)
    expect(text).toHaveTextContent('Buy at rank 1 to 15 in an uptrend, one stock a slot, 12 slots, at most 3 of a sector; hold until its rank falls past 60')
    expect(text).toHaveTextContent('The backtest of this rule, from June 2006 to November 2026, made 27.9% a year after costs and tax, with a worst fall of 50% and 30 trades a year; the rule it replaced made 21.9% with a worst fall of 65%.')
    expect(text).toHaveTextContent('Only today’s Nifty 500 members have prices, so real returns would be well under these.')
  })

  it('says what Groww shows done or partly done', async () => {
    stub(today({ day: day({ calls: [sell({ progress: { state: 'done', filled: 49, left: 0 } }), sell({ stock: { isin: 'X', symbol: 'TMPV', name: 'Tata Motors PV', sector: null }, progress: { state: 'partly', filled: 19, left: 30 } })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(within(row('RELIANCE')).getByText('Done')).toBeInTheDocument()
    expect(within(row('TMPV')).getByText('Part done')).toBeInTheDocument()
    expect((await open('RELIANCE')).getByText('Groww shows it done')).toBeInTheDocument()
    expect((await open('TMPV')).getByText('Groww shows part of it done')).toBeInTheDocument()
  })

  it('shows what is left of a part-filled order as the action, with its rupees', async () => {
    const part = buy({ order: { shares: 100, limit: '336.35', amount: '33635.00' }, progress: { state: 'partly', filled: 60, left: 40 } })
    const sale = sell({ progress: { state: 'partly', filled: 19, left: 30 } })
    stub(today({ day: day({ calls: [sale, part] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const bought = within(row('ETERNAL'))
    expect(bought.getByText('40 more of 100')).toBeInTheDocument()
    expect(bought.getByText('up to ₹13,454 before charges')).toBeInTheDocument()
    const sold = within(row('RELIANCE'))
    expect(sold.getByText('30 more of 49')).toBeInTheDocument()
    expect(sold.getByText(`≈ ${formatAboutInr('37050')}`)).toBeInTheDocument()
    expect((await open('ETERNAL')).getByText('Groww shows part of it done')).toBeInTheDocument()
  })

  it('lists the sales that wait, with why each waits', async () => {
    const paced = sell({ stock: { isin: 'INE018A01030', symbol: 'LT', name: 'Larsen & Toubro', sector: 'Industrials' }, held: '8', order: null, later: 'paced', tax: null })
    stub(today({ day: day({ rule_version: 1, calls: [...day().calls, paced] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const sales = region('Sales waiting')
    expect(sales.getByText('1 more sale over the next sessions, in this order')).toBeInTheDocument()
    expect(sales.getByRole('button', { name: 'LT' })).toBeInTheDocument()
    expect(sales.getByText('ASIANPAINT: waits until young gains turn long-term: 12 shares at a gain from 8 Oct 2027.')).toBeInTheDocument()
    expect((await open('LT')).getByText('waits its turn', { exact: false })).toBeInTheDocument()
  })

  it('says why a buy a slot cannot size waits', async () => {
    const lone = (symbol: string, close: string, share_cost: string) => buy({ stock: { isin: symbol, symbol, name: symbol, sector: null }, facts: { ...buy().facts, close }, share_cost, order: null, later: 'above_slot' })
    // The slot is ₹30,687.45. PAGEIND closes under it, but one share at its limit with charges is over it.
    stub(today({ day: day({ slot: '30687.45', calls: [lone('BOSCHLTD', '35000.00', '35388.42'), lone('PAGEIND', '30500.00', '30838.61'), lone('MARUTI', '15300.00', '15469.38'), hold()] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(within(row('BOSCHLTD')).getByText('one share costs more than a slot')).toBeInTheDocument()
    expect(within(row('PAGEIND')).getByText('one share costs more than a slot')).toBeInTheDocument()
    expect(within(row('MARUTI')).getByText('the whole shares a slot buys come to under half a slot')).toBeInTheDocument()
  })

  it('counts sales that wait their turn as more only when a sale goes today', async () => {
    const paced = (symbol: string) => sell({ stock: { isin: symbol, symbol, name: symbol, sector: null }, order: null, later: 'paced', tax: null })
    stub(today({ day: day({ calls: [paced('LT'), paced('TCS'), buy()] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(region('Sales waiting').getByText('2 sales over the next sessions, in this order')).toBeInTheDocument()
  })

  it('lists the holds with their exit lines and long-term dates, the holdings that have no call and the hedge', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    const holds = region(/^Hold\b/)
    expect(holds.getByRole('button', { name: 'INFY ₹32,000 Stop loss ₹1,450 −9.4% Long-term in 68 days' })).toBeInTheDocument()
    expect(holds.getAllByText('₹32,000')).toHaveLength(2)
    expect(holds.getByText('JPL: under 200 days of prices')).toBeInTheDocument()
    expect(holds.getByText('GOLDBEES and SILVERBEES: your hedge, no call')).toBeInTheDocument()
    expect(holds.getByText('₹85,418')).toBeInTheDocument()
    const detail = await open('INFY')
    expect(detail.getByText('Hold 20 shares, worth ₹32,000 at the last close.')).toBeInTheDocument()
    const level = (label: string) => detail.getByText(label, { selector: 'dt' }).nextElementSibling
    expect(level('Stop loss')).toHaveTextContent(/^₹1,450, 9\.4% under the close/)
    expect(level('Long-term')).toHaveTextContent('Short-term now: 5 shares long-term from 1 Mar 2027, in 68 days.')
  })

  it('shows a value it cannot know as a dash, never ₹0', async () => {
    const split = { verb: 'no_call', stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null }, held: '100', value: null, why: 'corporate_action' } as const
    const hedge = [{ isin: 'INF204KB17I5', symbol: 'GOLDBEES', name: 'Nippon India ETF Gold BeES', quantity: '440', close: null, value: null }]
    stub(today({ day: day({ calls: [hold(), split], hedge }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const holds = region(/^Hold\b/)
    for (const label of ['No call', 'Gold and silver']) {
      const line = holds.getByText(label).closest('li')!
      expect(within(line).getByText('–')).toBeInTheDocument()
      expect(within(line).queryByText('₹0')).not.toBeInTheDocument()
    }
  })

  it('says what changed since the day before', async () => {
    stub(today({ day: day({ since: { previous: '2026-12-22', done: ['TATASTEEL'], partly: [], new: [{ verb: 'sell', symbol: 'RELIANCE' }] } }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(region('Since the day before').getByText('Since Tue 22 Dec 2026: Groww shows TATASTEEL done. RELIANCE joined the sells.')).toBeInTheDocument()
  })
})

describe('Today with live prices', () => {
  const AT = '2026-12-23T10:29:50+05:30'
  const UNLOCKED: AuthState = { password_set: true, authenticated: true, portfolio_lock_set: true, portfolio_unlocked: true, unlocked_until: '2026-12-23T21:30:00+05:30' }
  const RELIANCE = 'isin:INE002A01018'
  const quote = (price: string, overrides: Partial<LiveQuote> = {}): LiveQuote => ({ price, previous_close: '333.00', traded_at: AT, quantity: 5, circuit: null, ...overrides })
  const reliance = (price: string, overrides: Partial<LiveQuote> = {}) => quote(price, { previous_close: '1235.00', ...overrides })
  const named = (symbol: string, overrides: Partial<TodayBuy> = {}) => buy({ stock: { isin: symbol, symbol, name: symbol, sector: null }, ...overrides })

  /** The stream's snapshot, with the feed live on the test day and NSE open unless told otherwise. */
  function stream(quotes: Record<string, LiveQuote>, nse: 'NORMAL_OPEN' | 'PRE_OPEN_END' | 'NORMAL_CLOSE' = 'NORMAL_OPEN', health: 'live' | 'backoff' = 'live') {
    const state = feed(health, AT)
    act(() => FakeEventSource.latest().send({ type: 'snapshot', book_visible: true, quotes, feed: { ...state, status: { ...state.status!, nse, written_at: AT } } }))
  }

  async function show(answer: Today) {
    stub(answer)
    const app = renderApp('/')
    await shown()
    return app
  }

  const verdict = () => screen.queryByText(/(Within|Above) limit now/)

  it('says of each placed buy whether it is within its limit now, and sums them up', async () => {
    await show(today({ day: day({ calls: [named('AAA'), named('BBB'), named('CCC', { order: null, later: 'book_full' })] }) }))
    expect(verdict()).not.toBeInTheDocument()
    stream({ 'isin:AAA': quote('336.35'), 'isin:BBB': quote('336.40'), 'isin:CCC': quote('330.00') })
    expect(region('What to buy').getByText('Within limit now: AAA. Above limit now: BBB.')).toBeInTheDocument()
    expect(row('AAA')).toHaveTextContent(/₹336\.35 now Up ▲\+₹3\.35 \(Up ▲\+1\.0%\) since the close of ₹333\.00 Within limit now Live · 10:29:50 IST/)
    expect(row('BBB')).toHaveTextContent('Above limit now')
    expect(row('CCC')).toHaveTextContent('waits: all 12 slots are taken ₹330.00 now')
    expect(row('CCC')).not.toHaveTextContent(/limit now/)
    const now = (await open('AAA')).getByText('Price now', { selector: 'dt' }).nextElementSibling
    expect(now).toHaveTextContent('₹336.35 (Live · 10:29:50 IST). Within limit now. The price can move before your order reaches NSE, so an order at ₹336.35 may still not fill.')
    expect(now).toHaveTextContent('A fall means you pay less.')
  })

  it('keeps a sale’s estimate at the last close, and shows the price now and the change once', async () => {
    await show(today())
    const before = row('RELIANCE').textContent
    expect(before).toContain('≈ ₹60,500 at the last close')
    stream({ [RELIANCE]: reliance('1300.50') })
    expect(row('RELIANCE')).toHaveTextContent('≈ ₹60,500 at the last close')
    expect(row('RELIANCE')).toHaveTextContent('₹1,300.50 now Up ▲+₹65.50 (Up ▲+5.3%) since the close of ₹1,235.00 Live · 10:29:50 IST')
    expect(screen.getAllByText(/since the close of ₹1,235\.00/)).toHaveLength(1)
    const price = (await open('RELIANCE')).getByText('Sell price', { selector: 'dt' }).nextElementSibling
    expect(price).toHaveTextContent('about ₹1,300.50 a share (Live · 10:29:50 IST)')
    expect(price).toHaveTextContent('A rise means you get more.')
  })

  it('changes no order, rank, limit, quantity, slot or long-term date of any call, whatever the live prices say', async () => {
    const answer = today()
    const calls = answer.day!.calls.filter((c) => c.verb !== 'no_call')
    const app = await show(answer)

    /** What a row says without its live price: a buy's and a sale's `now` line, or a hold's worth. */
    const rowText = (symbol: string) => {
      const copy = row(symbol).cloneNode(true) as HTMLElement
      copy.querySelectorAll('[class^="_now_"]').forEach((e) => e.remove())
      const text = copy.textContent!.replace(/\s+/g, ' ').trim()
      return text.replace(/^INFY .* (?=Stop loss)/, 'INFY ')
    }
    /** All a call's detail says but its price now. */
    const detail = async (symbol: string) => {
      await userEvent.click(row(symbol))
      const copy = screen.getByRole('region', { name: `${symbol}, in detail` }).cloneNode(true) as HTMLElement
      for (const dt of copy.querySelectorAll('dt')) if (['Price now', 'Sell price'].includes(dt.textContent!)) dt.parentElement!.remove()
      return copy.textContent!
    }
    const page = async () => {
      const found: Record<string, { row: string; detail: string }> = {}
      for (const { stock } of calls) found[stock.symbol] = { row: rowText(stock.symbol), detail: await detail(stock.symbol) }
      return { order: screen.getAllByRole('button', { pressed: false }).map((b) => b.dataset.isin), summary: screen.getByText('Money per new stock').closest('dl')!.textContent, found }
    }

    const before = await page()
    expect(before.summary).toContain('9 of 12')
    const { ETERNAL, DIVISLAB, ACUTAAS, RELIANCE: sale, ASIANPAINT, INFY } = before.found
    expect(ETERNAL.row).toMatch(/151 shares/)
    for (const [text, says] of [
      [ETERNAL.detail, [/₹336\.35/, /151 shares/, /rank 4 of the 200/, /24 Dec 2027/, /₹280/]],
      [DIVISLAB.detail, [/₹6,040\.00/, /8 shares/, /24 Dec 2027/]],
      [ACUTAAS.detail, [/₹336\.35/, /24 Dec 2027/]],
      [sale.detail, [/49/, /long-term/i]],
      [ASIANPAINT.detail, [/8 Oct 2027/]],
      [INFY.detail, [/rank 30 of the 200/, /₹1,450/, /1 Mar 2027/]],
    ] as const) for (const said of says) expect(text).toMatch(said)
    expect(ACUTAAS.row).toContain('waits: all 12 slots are taken')
    expect(sale.row).toContain('49 of 130')
    expect(INFY.row).toBe('INFY Stop loss ₹1,450 −9.4% Long-term in 68 days')

    const quotes = Object.fromEntries(calls.map((c, i) => [`isin:${c.stock.isin}`, quote(i % 2 ? '1.00' : '99999.00', { previous_close: c.facts.close, circuit: i % 2 ? 'lower' : 'upper' })]))
    stream(quotes)
    expect(within(screen.getByRole('region', { name: 'Big moves now' })).getAllByRole('listitem')).toHaveLength(calls.length)
    // A sale that waits shows no price.
    for (const { stock } of calls) if (stock.symbol !== 'ASIANPAINT') expect(row(stock.symbol)).toHaveTextContent(/ now/)
    expect(await page()).toEqual(before)
    expect(app.queryClient.getQueryData(TODAY)).toEqual(today())
  })

  it.each([
    ['before NSE opens', () => stream({ 'isin:AAA': quote('330.00') }, 'PRE_OPEN_END')],
    ['while the feed is down', () => stream({ 'isin:AAA': quote('330.00') }, 'NORMAL_OPEN', 'backoff')],
    ['on a trade of the day the calls were priced at', () => stream({ 'isin:AAA': quote('330.00', { traded_at: '2026-12-22T15:29:00+05:30' }) })],
  ])('gives no verdict %s', async (_, send) => {
    await show(today({ day: day({ calls: [named('AAA')] }) }))
    send()
    expect(row('AAA')).toHaveTextContent(/₹33[03]\.0/)
    expect(verdict()).not.toBeInTheDocument()
  })

  it.each([
    ['before the open', '2026-12-23T09:10:00+05:30', {}],
    ['from the instant of the close', '2026-12-23T15:30:00+05:30', { closed: true }],
    ['on a weekend or a holiday of the stored calendar', '2026-12-23T11:00:00+05:30', { opens_at: null, closes_at: null }],
    ['outside a special session’s own hours', '2026-12-23T11:00:00+05:30', { opens_at: '2026-12-23T18:00:00+05:30', closes_at: '2026-12-23T19:00:00+05:30' }],
  ] as const)('says the market is closed %s, with the last price and its time', async (_, at, hours) => {
    vi.setSystemTime(new Date(at))
    await show(today({ ...hours, day: day({ calls: [named('AAA'), named('BBB')] }) }))
    stream({ 'isin:AAA': quote('300.00', { traded_at: at, circuit: 'lower' }) })
    expect(row('AAA')).toHaveTextContent(`₹300.00`)
    expect(row('AAA')).toHaveTextContent(`Market closed · last trade 23 Dec 2026, ${at.slice(11, 16)} IST`)
    expect(row('AAA')).not.toHaveTextContent('now')
    expect(row('BBB')).toHaveTextContent('Market closed · close of 22 Dec 2026')
    expect(verdict()).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Big moves now' })).not.toBeInTheDocument()
  })

  it('asks him to check a stock with no trade in 2 minutes, and not to use a limit from before a split', async () => {
    await show(today({ day: day({ calls: [named('AAA'), named('BBB')] }) }))
    stream({ 'isin:AAA': quote('330.00', { traded_at: '2026-12-23T10:27:00+05:30' }), 'isin:BBB': quote('167.00', { previous_close: '166.50' }) })
    expect(row('AAA')).toHaveTextContent('No trade in the last 2 minutes: check the price in Groww')
    expect(row('BBB')).toHaveTextContent('Its previous close changed, as after a split or bonus: do not use this limit today')
    expect(row('BBB')).not.toHaveTextContent('since the close')
    expect(verdict()).not.toBeInTheDocument()
  })

  it.each([
    ['above the limit after a 1:2 split', '505.00', null],
    ['within the limit after a 1:2 split', '500.00', null],
    ['with a zero for the close', '500.00', '0'],
  ])('gives no "Within" or "Above" when NSE’s previous close is missing: %s', async (_, price, previous_close) => {
    // Called at a ₹1,000 close with a ₹1,010 limit. After a split, ₹500 is the same price, not half of it.
    const split = named('AAA', { facts: { ...buy().facts, close: '1000.00' }, limit: '1010.00', order: { shares: 50, limit: '1010.00', amount: '50500.00' } })
    await show(today({ day: day({ calls: [split] }) }))
    stream({ 'isin:AAA': quote(price, { previous_close }) })
    expect(row('AAA')).toHaveTextContent(`₹${price} now NSE’s previous close is missing, so this limit may be from before a split or bonus: check it in Groww first`)
    expect(row('AAA')).not.toHaveTextContent('since the close')
    expect(verdict()).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Big moves now' })).not.toBeInTheDocument()
    expect((await open('AAA')).getByText('Price now', { selector: 'dt' }).nextElementSibling).not.toHaveTextContent('A fall means you pay less.')
  })

  it.each([
    ['this instant', '2026-12-23T10:30:00.000+05:30', /Within limit now/],
    ['1 ms under 2 minutes ago', '2026-12-23T10:28:00.001+05:30', /Within limit now/],
    ['2 minutes ago', '2026-12-23T10:28:00.000+05:30', /No trade in the last 2 minutes/],
    ['1 ms ahead of the device’s clock', '2026-12-23T10:30:00.001+05:30', /Its trade time is ahead of this device’s clock: check the price in Groww/],
  ])('judges a trade of %s by its age', async (_, traded_at, says) => {
    await show(today({ day: day({ calls: [named('AAA')] }) }))
    stream({ 'isin:AAA': quote('330.00', { traded_at }) })
    expect(row('AAA')).toHaveTextContent(says)
  })

  it.each(['PRE_OPEN_END', 'NORMAL_CLOSE'] as const)('tells no big move while NSE says %s, though the calendar has the market open', async (nse) => {
    await show(today({ day: day({ calls: [named('AAA')] }) }))
    stream({ 'isin:AAA': quote('300.00', { circuit: 'lower' }) }, nse)
    expect(row('AAA')).toHaveTextContent('₹300.00 now')
    expect(screen.queryByRole('region', { name: 'Big moves now' })).not.toBeInTheDocument()
  })

  it('gives no verdict on a buy Groww shows done', async () => {
    await show(today({ day: day({ calls: [named('AAA', { progress: { state: 'done', filled: 151, left: 0 } })] }) }))
    stream({ 'isin:AAA': quote('330.00') })
    expect(row('AAA')).toHaveTextContent('₹330.00 now')
    expect(verdict()).not.toBeInTheDocument()
  })

  it('values a hold at the price now', async () => {
    const held = hold()
    await show(today({ day: day({ calls: [held] }) }))
    const price = new Big(held.facts.close).times('1.1').toString()
    stream({ [`isin:${held.stock.isin}`]: quote(price, { previous_close: held.facts.close }) })
    expect(row(held.stock.symbol)).toHaveTextContent(`${formatRupees(new Big(held.held).times(price).toString())} now`)
    stream({ [`isin:${held.stock.isin}`]: quote(price, { previous_close: held.facts.close }) }, 'NORMAL_OPEN', 'backoff')
    expect(row(held.stock.symbol)).toHaveTextContent('at the last trade')
    stream({ [`isin:${held.stock.isin}`]: quote(price, { previous_close: null }) })
    expect(row(held.stock.symbol)).toHaveTextContent(formatRupees(held.value))
    expect(row(held.stock.symbol)).not.toHaveTextContent(' now')
  })

  it('tells a fall of 8% and a circuit limit on calls and ETFs, but no fall after a split', async () => {
    const split = noCall({ why: 'corporate_action', value: null })
    await show(today({ day: day({ calls: [named('AAA'), named('BBB'), named('CCC'), split] }) }))
    stream({
      'isin:AAA': quote('306.36'),
      'isin:BBB': quote('306.40'),
      // Locked, so it has not traded for an hour.
      'isin:CCC': quote('366.30', { circuit: 'upper', traded_at: '2026-12-23T09:20:00+05:30' }),
      [`isin:${split.stock.isin}`]: quote('100.00'),
      'isin:INF204KB17I5': quote('96.00', { previous_close: '120.00', circuit: 'lower' }),
    })
    const items = region('Big moves now').getAllByRole('listitem').map((li) => li.textContent)
    expect(items).toEqual([
      'AAA Down ▼−8.0% since the previous close at ₹306.36 (10:29:50 IST)',
      'CCC at its upper circuit limit: few or no sellers, so a buy may not fill at ₹366.30 (09:20:00 IST)',
      'GOLDBEES Down ▼−20.0% since the previous close, at its lower circuit limit: few or no buyers, so a sale may not fill at ₹96.00 (10:29:50 IST)',
    ])
    expect(region('Big moves now').getByText(/^For information only\./)).toBeInTheDocument()
  })

  it('drops the live prices and opens a new stream on a restart, as a lock or an unlock asks for', async () => {
    await show(today())
    stream({ [RELIANCE]: reliance('1300.50') })
    const before = FakeEventSource.latest()
    act(() => restartLive())
    expect(before.closed).toBe(true)
    expect(FakeEventSource.latest()).not.toBe(before)
    expect(row('RELIANCE')).toHaveTextContent('Close of 22 Dec 2026')
  })

  it.each([
    ['the api then says so too', () => json({ ...UNLOCKED, portfolio_unlocked: false, unlocked_until: null })],
    ['the login state cannot be read', () => json({ detail: 'Down.' }, 500)],
  ])('takes his calls off the page and out of the cache when the stream says the portfolio is hidden, and %s', async (_, stateAfter) => {
    let locked = false
    vi.stubGlobal('fetch', async (request: Request) => {
      const path = new URL(request.url).pathname
      if (path === '/api/auth/state') return locked ? stateAfter() : json(UNLOCKED)
      if (path === '/api/today') return locked ? json({ detail: 'Unlock the portfolio to see this.' }, 423) : json(today())
      return json({})
    })
    const app = renderApp('/')
    await shown()
    stream({ [RELIANCE]: reliance('1300.50') })
    expect(row('RELIANCE')).toHaveTextContent('₹1,300.50 now')

    // Another tab locks. No request of this page's is needed to hide it.
    locked = true
    act(() => FakeEventSource.latest().send({ type: 'snapshot', book_visible: false, quotes: {}, feed: feed('live', AT) }))

    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    await act(async () => {})
    expect(document.body).not.toHaveTextContent(/RELIANCE|1,300\.50|1,235|49 of 130|6,13,749/)
    expect(screen.getByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(app.queryClient.getQueryData(TODAY)).toBeUndefined()
  })

  it('hides his calls when the final snapshot was lost and a new stream opens locked', async () => {
    let locked = false
    vi.stubGlobal('fetch', async (request: Request) => {
      const path = new URL(request.url).pathname
      if (path === '/api/auth/state') return json(locked ? { ...UNLOCKED, portfolio_unlocked: false, unlocked_until: null } : UNLOCKED)
      return path === '/api/today' ? json(today()) : json({})
    })
    renderApp('/')
    await shown()
    stream({ [RELIANCE]: reliance('1300.50') })
    const before = FakeEventSource.latest()
    locked = true
    act(() => before.fail())
    await vi.waitFor(() => expect(FakeEventSource.latest()).not.toBe(before), { timeout: 5_000 })
    act(() => FakeEventSource.latest().send({ type: 'snapshot', book_visible: false, quotes: {}, feed: feed('live', AT) }))
    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(screen.queryByText(/RELIANCE/)).not.toBeInTheDocument()
  })

  describe('once access ends and the login state can no longer be read', () => {
    const NOW = Date.parse('2026-12-23T10:30:00+05:30')
    let down: boolean
    let todayStatus: number
    let authReads: number

    async function showUnlocked(until: string) {
      down = false
      todayStatus = 200
      authReads = 0
      vi.stubGlobal('fetch', async (request: Request) => {
        const path = new URL(request.url).pathname
        if (path === '/api/auth/state') {
          authReads += 1
          return down ? json({ detail: 'Down.' }, 500) : json({ ...UNLOCKED, unlocked_until: until })
        }
        if (path === '/api/today') return todayStatus === 200 ? json(today()) : json({ detail: 'Unlock the portfolio to see this.' }, todayStatus)
        return json({})
      })
      const app = renderApp('/')
      await shown()
      return app
    }

    async function expectHidden({ queryClient }: ReturnType<typeof renderApp>) {
      expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
      await vi.waitFor(() => expect(queryClient.getQueryData(TODAY)).toBeUndefined())
      expect(document.body).not.toHaveTextContent(/RELIANCE|1,235|49 of 130|6,13,749/)
    }

    beforeEach(() => {
      vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'], shouldAdvanceTime: true })
      vi.setSystemTime(NOW)
    })

    const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

    it('hides his calls when the unlock’s own end passes, and keeps them hidden', async () => {
      const app = await showUnlocked('2026-12-23T10:32:00+05:30')
      down = true
      await pass(Date.parse('2026-12-23T10:31:55+05:30') - Date.now())
      expect(row('RELIANCE')).toBeInTheDocument()
      await pass(7_000)
      await expectHidden(app)
      await pass(125_000)
      await expectHidden(app)
    })

    it.each([
      ['the page becomes visible', () => document.dispatchEvent(new Event('visibilitychange'))],
      ['the window gets the focus', () => window.dispatchEvent(new Event('focus'))],
    ])('hides them at once when %s after the end, as when the device slept through it', async (_, wake) => {
      const app = await showUnlocked('2026-12-23T10:32:00+05:30')
      down = true
      // The clock moves on and no timer has run.
      vi.setSystemTime(Date.parse('2026-12-23T10:40:00+05:30'))
      await act(async () => {
        wake()
        await vi.advanceTimersByTimeAsync(10)
      })
      expect(screen.getByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
      await expectHidden(app)
    })

    it('hides them on a 423 before that end', async () => {
      const app = await showUnlocked('2026-12-23T21:30:00+05:30')
      down = true
      todayStatus = 423
      await act(() => app.queryClient.refetchQueries({ queryKey: TODAY }))
      await expectHidden(app)
      await pass(125_000)
      await expectHidden(app)
    })

    it('stays locked, without asking again and again, when the api’s clock is behind and still says unlocked', async () => {
      const app = await showUnlocked('2026-12-23T10:32:00+05:30')
      await pass(Date.parse('2026-12-23T10:32:02+05:30') - Date.now())
      await expectHidden(app)
      const reads = authReads
      await pass(30_000)
      await expectHidden(app)
      expect(authReads - reads).toBeLessThanOrEqual(1)
    })
  })

  it('reads the login state again when the window gets the focus, and hides his calls if another tab locked', async () => {
    let state = UNLOCKED
    vi.stubGlobal('fetch', async (request: Request) => {
      const path = new URL(request.url).pathname
      if (path === '/api/auth/state') return json(state)
      return path === '/api/today' ? json(today()) : json({})
    })
    renderApp('/')
    await shown()
    state = { ...UNLOCKED, portfolio_unlocked: false, unlocked_until: null }
    act(() => void window.dispatchEvent(new Event('focus')))
    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(screen.queryByText(/RELIANCE/)).not.toBeInTheDocument()
  })

  describe('as time passes', () => {
    beforeEach(() => {
      vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'], shouldAdvanceTime: true })
      vi.setSystemTime(new Date('2026-12-23T10:29:55+05:30'))
    })

    const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

    it('takes new prices every 2.5 seconds, not on each event', async () => {
      await show(today({ day: day({ calls: [named('AAA')] }) }))
      stream({ 'isin:AAA': quote('330.00') })
      await pass(2_500)
      for (const price of ['331.00', '332.00']) act(() => FakeEventSource.latest().send({ type: 'quotes', quotes: { 'isin:AAA': quote(price) } }))
      expect(row('AAA')).toHaveTextContent('₹330.00 now')
      await pass(2_500)
      expect(row('AAA')).toHaveTextContent('₹332.00 now')
    })

    it('takes back "Within limit now" once the trade is 2 minutes old, though other names still tick', async () => {
      await show(today({ day: day({ calls: [named('AAA')] }) }))
      stream({ 'isin:AAA': quote('330.00') })
      expect(row('AAA')).toHaveTextContent('Within limit now')
      for (let i = 0; i < 6; i++) {
        await pass(20_000)
        act(() => FakeEventSource.latest().send({ type: 'quotes', quotes: { 'index:NIFTY 50': quote('26000.00') } }))
      }
      expect(row('AAA')).toHaveTextContent('No trade in the last 2 minutes')
      expect(verdict()).not.toBeInTheDocument()
    })

    it('says the feed is not live once the connection hangs, and opens a new one at most once a minute', async () => {
      await show(today({ day: day({ calls: [named('AAA')] }) }))
      stream({ 'isin:AAA': quote('330.00') })
      const opened = FakeEventSource.opened.length
      await pass(35_000)
      expect(verdict()).not.toBeInTheDocument()
      expect(row('AAA')).toHaveTextContent('₹330.00')
      expect(row('AAA')).toHaveTextContent('Last trade 10:29:50 IST')
      await pass(150_000)
      expect(FakeEventSource.opened.length - opened).toBeGreaterThanOrEqual(1)
      expect(FakeEventSource.opened.length - opened).toBeLessThanOrEqual(3)
      expect(FakeEventSource.open()).toHaveLength(1)
    })

    it('says the market is closed at the closing time on a page left open', async () => {
      vi.setSystemTime(new Date('2026-12-23T15:29:50+05:30'))
      await show(today({ day: day({ calls: [named('AAA')] }) }))
      stream({ 'isin:AAA': quote('330.00', { traded_at: '2026-12-23T15:29:45+05:30' }) })
      expect(row('AAA')).toHaveTextContent('Within limit now')
      await pass(13_000)
      expect(verdict()).not.toBeInTheDocument()
      expect(row('AAA')).toHaveTextContent('Market closed · last trade 23 Dec 2026, 15:29 IST')
    })
  })
})

describe('Today on a wide screen', () => {
  beforeEach(() => {
    vi.stubGlobal('innerWidth', 1600)
  })

  it('shows the first buy to place in a panel of its own, though the rule lists sales first', async () => {
    stub(today({ day: day({ calls: [sell(), buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null }, order: null, later: 'sector_cap' }), buy()] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(within(screen.getByRole('complementary', { name: 'Details' })).getByRole('region', { name: 'ETERNAL, in detail' })).toBeInTheDocument()
  })

  it('shows the first sale when every buy waits, and the call of each row clicked', async () => {
    stub(today({ day: day({ calls: [...day().calls.filter((c) => c.verb !== 'buy'), buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null }, order: null, later: 'book_full' })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    const panel = () => within(screen.getByRole('complementary', { name: 'Details' }))
    expect(panel().getByRole('region', { name: 'RELIANCE, in detail' })).toBeInTheDocument()
    expect(row('RELIANCE')).toHaveAttribute('aria-pressed', 'true')
    expect(panel().queryByRole('button', { name: 'Close' })).not.toBeInTheDocument()
    await userEvent.click(row('BEL'))
    expect(panel().getByRole('region', { name: 'BEL, in detail' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(panel().getByRole('region', { name: 'BEL, in detail' })).toBeInTheDocument()
  })

  it('shows the first buy when no sale goes today', async () => {
    stub(today({ day: day({ calls: [hold(), buy()] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(within(screen.getByRole('complementary', { name: 'Details' })).getByRole('region', { name: 'ETERNAL, in detail' })).toBeInTheDocument()
  })
})

describe('Today on a phone', () => {
  beforeEach(() => {
    vi.stubGlobal('innerWidth', 390)
  })

  it('shows the first 2 buys, and folds the sales that wait, the holds and how it works', async () => {
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    expect(buyNames()).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Show 1 more' })).toBeInTheDocument()
    for (const title of ['Sales waiting', 'Hold', 'How this works']) {
      expect(screen.getByText(title, { selector: 'summary, summary *' }).closest('details')).not.toHaveAttribute('open')
    }
  })
})

describe('Today with nothing to place', () => {
  it('says so on a quiet day and still lists the holdings', async () => {
    stub(today({ day: day({ calls: [hold()] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(region('Sell today').getByText('Nothing to sell today.')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: /^Hold\b/ })).toBeInTheDocument()
  })

  it('shows the last day under a banner, as that day’s orders and not today’s', async () => {
    stub(today({ waiting: 'not_trading_day', day: day({ calls: [...day().calls, buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null } })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.getByText('The market is closed today. These are the calls of Wed 23 Dec 2026.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sell today' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Sales of Wed 23 Dec 2026' })).toBeInTheDocument()
    expect(screen.getByText('Orders of Wed 23 Dec 2026', { selector: 'dt' })).toBeInTheDocument()
    expect(screen.queryByText(/^Closes at/)).not.toBeInTheDocument()
    expect((await open('BEL')).getByText(/^limit ₹336\.35, that day only/)).toBeInTheDocument()
    expect(screen.queryByText(/today only/)).not.toBeInTheDocument()
  })

  it('after the session closes, heads the orders by their day and says they are worked out again', async () => {
    vi.setSystemTime(new Date('2026-12-23T10:05:00Z'))
    stub(today({ closed: true, day: day({ calls: [...day().calls, buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null } })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.getByText('The session of Wed 23 Dec 2026 has closed. What is not done is worked out again the next trading morning.')).toBeInTheDocument()
    expect(screen.getByText('Closed at 15:30 IST')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sell today' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Sales of Wed 23 Dec 2026' })).toBeInTheDocument()
    await open('BEL')
    expect(screen.queryByText(/today only/)).not.toBeInTheDocument()
  })

  it('words nothing as today’s once its session closes, on a page left open, with no new read', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
    vi.setSystemTime(new Date('2026-12-23T09:59:00Z'))
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.getByRole('region', { name: 'Sell today' })).toBeInTheDocument()
    await act(() => vi.advanceTimersByTimeAsync(60_000))
    expect(await screen.findByRole('region', { name: 'Sales of Wed 23 Dec 2026' })).toBeInTheDocument()
    expect(screen.getByText('The session of Wed 23 Dec 2026 has closed. What is not done is worked out again the next trading morning.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sell today' })).not.toBeInTheDocument()
    expect(vi.mocked(fetch).mock.calls.filter(([request]) => new URL((request as Request).url).pathname === '/api/today')).toHaveLength(1)
  })

  it('closes on time even when the wall clock is set back under its timer', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
    vi.setSystemTime(new Date('2026-12-23T09:59:00Z'))
    stub(today())
    renderApp('/', { readAuth: true })
    await shown()
    await act(() => vi.advanceTimersByTimeAsync(30_000))
    vi.setSystemTime(new Date(Date.now() - 50))
    await act(() => vi.advanceTimersByTimeAsync(30_100))
    expect(await screen.findByRole('region', { name: 'Sales of Wed 23 Dec 2026' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sell today' })).not.toBeInTheDocument()
  })

  it('words nothing as today’s when the day read is not today’s date', async () => {
    vi.setSystemTime(new Date('2026-12-24T05:00:00Z'))
    stub(today({ day: day({ calls: [...day().calls, buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null } })] }) }))
    renderApp('/', { readAuth: true })
    await shown()
    expect(screen.getByText('Today’s calls could not be read yet. These are the calls of Wed 23 Dec 2026.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sell today' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Sales of Wed 23 Dec 2026' })).toBeInTheDocument()
    await open('BEL')
    expect(screen.queryByText(/today only/)).not.toBeInTheDocument()
  })

  it('words nothing as today’s once a refresh fails', async () => {
    let reads = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname
        if (path === '/api/today') return reads++ === 0 ? json(today()) : json({ detail: 'boom' }, 500)
        if (path === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null })
        return json({})
      }),
    )
    const { queryClient } = renderApp('/', { readAuth: true })
    await shown()
    expect(screen.getByRole('region', { name: 'Sell today' })).toBeInTheDocument()
    await act(() => queryClient.refetchQueries({ queryKey: TODAY }))
    expect(await screen.findByText('Today’s calls could not be loaded (HTTP 500).', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(await screen.findByRole('region', { name: 'Sales of Wed 23 Dec 2026' })).toBeInTheDocument()
    expect(screen.getByText('Today’s calls could not be read yet. These are the calls of Wed 23 Dec 2026.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sell today' })).not.toBeInTheDocument()
  })

  it('says Groww’s sync time only before it', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    try {
      vi.setSystemTime(new Date('2026-12-23T02:00:00Z'))
      stub(today({ waiting: 'groww_not_today', groww_synced_at: null, day: null }))
      const early = renderApp('/', { readAuth: true })
      expect(await screen.findByText('Groww has not synced your holdings today yet. It syncs at 08:50.', {}, { timeout: 10_000 })).toBeInTheDocument()
      early.unmount()
      vi.setSystemTime(new Date('2026-12-23T05:00:00Z'))
      renderApp('/', { readAuth: true })
      expect(await screen.findByText('Groww has not synced your holdings today yet.', {}, { timeout: 10_000 })).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('says a day not built before the session closed is missed', async () => {
    stub(today({ waiting: 'missed', day: null }))
    renderApp('/', { readAuth: true })
    expect(await screen.findByText('Today’s session closed before its calls were built, so there are none today.', {}, { timeout: 10_000 })).toBeInTheDocument()
  })

  it('keeps the page when the read fails and reads again on request', async () => {
    stub(json({ detail: 'boom' }, 500))
    renderApp('/', { readAuth: true })
    expect(await screen.findByText('Today’s calls could not be loaded (HTTP 500).', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})
