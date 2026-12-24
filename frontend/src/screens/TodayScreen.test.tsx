import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TODAY, type Today } from '../api/today'
import { formatAboutInr } from '../lib/format'
import { renderApp } from '../test/renderApp'
import { buy, day, hold, noCall, sell, today, trim } from '../test/today'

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
    renderApp('/')
    await shown()
    expect(screen.getByText('Wed 23 Dec 2026')).toBeInTheDocument()
    expect(screen.getByText('From Groww at 08:50:00 IST and the close of Tue 22 Dec 2026.')).toBeInTheDocument()
    expect(screen.getByText('Closes at 15:30 IST')).toBeInTheDocument()
  })

  it('sums the day up: the orders, the money per new stock, the money freed and the stock value', async () => {
    stub(today())
    renderApp('/')
    await shown()
    const term = (label: string) => screen.getByText(label, { selector: 'dt' }).nextElementSibling
    expect(term('Today’s orders')).toHaveTextContent('2 sells · 0 buys')
    expect(term('Money per new stock')).toHaveTextContent('≈ ₹30,700')
    expect(term('Freed by sales')).toHaveTextContent('₹0')
    expect(term('Stock value')).toHaveTextContent('₹6,13,749')
  })

  it('lists only the sales to place today, each with its size, rupees and what Groww shows', async () => {
    stub(today())
    renderApp('/')
    await shown()
    const sales = region('Sell today')
    expect(sales.getAllByRole('button').map((b) => b.textContent)).toEqual(['RELIANCE 49 of 130 ≈ ₹60,500 Open', 'TMPV all 104 ≈ ₹41,600 Open'])
    expect(sales.getByText('Market orders')).toBeInTheDocument()
    expect(sales.getByText(/^At most 3 sales and 2 buys a day\./)).toBeInTheDocument()
  })

  it('opens a sale’s detail on a click, with its reasons and tax through Change, and switches on the next', async () => {
    stub(today())
    renderApp('/')
    await shown()
    expect(screen.queryByRole('region', { name: /in detail$/ })).not.toBeInTheDocument()
    const detail = await open('RELIANCE')
    expect(row('RELIANCE')).toHaveAttribute('aria-pressed', 'true')
    expect(detail.getByText('market order · ≈ ₹60,500')).toBeInTheDocument()
    expect(detail.getByText(/One order sells at most 2 slots/)).toBeInTheDocument()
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
    renderApp('/')
    await shown()
    await open('RELIANCE')
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('region', { name: 'RELIANCE, in detail' })).not.toBeInTheDocument()
    expect(row('RELIANCE')).toHaveFocus()
    await open('RELIANCE')
    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('region', { name: 'RELIANCE, in detail' })).not.toBeInTheDocument()
  })

  it('marks a buy of a stock he does not hold as New, with its limit, shares and cost', async () => {
    stub(today({ day: day({ calls: [buy(), hold()] }) }))
    renderApp('/')
    await shown()
    const buyRow = within(row('ETERNAL'))
    expect(buyRow.getByText('New')).toBeInTheDocument()
    expect(buyRow.getByText('Rank 4')).toBeInTheDocument()
    expect(buyRow.getByText('₹336.35')).toBeInTheDocument()
    expect(buyRow.getByText('up to ₹12,109 before charges')).toBeInTheDocument()
    expect(buyRow.getByText('36 shares')).toBeInTheDocument()
    expect(region('What to buy').getByText('New is a stock you do not hold yet. Top up adds to one you hold.')).toBeInTheDocument()
    const detail = await open('ETERNAL')
    expect(detail.getByText('limit ₹336.35, today only · up to ₹12,109 before charges')).toBeInTheDocument()
    expect(detail.queryByRole('heading', { name: /^Tax/ })).not.toBeInTheDocument()
  })

  it('ranks every buy and says why each without an order waits', async () => {
    stub(today())
    renderApp('/')
    await shown()
    expect(buyNames()).toEqual(['1. ETERNAL New Rank 4 waits for money from a sale', '2. DIVISLAB New Rank 4 waits for money from a sale', '3. ACUTAAS New Rank 4 waits: its sector already has 5 stocks'])
    expect(region('What to buy').getByText('2 wait for money from a sale')).toBeInTheDocument()
  })

  it('shows the first 8 buys, then the rest on Show N more', async () => {
    const many = Array.from({ length: 10 }, (_, i) => buy({ stock: { isin: `B${i}`, symbol: `BUY${i}`, name: `Buy ${i}`, sector: null }, order: null, later: 'no_cash' }))
    stub(today({ day: day({ calls: many }) }))
    renderApp('/')
    await shown()
    expect(buyNames()).toHaveLength(8)
    const more = screen.getByRole('button', { name: 'Show 2 more' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(more)
    expect(buyNames()).toHaveLength(10)
    expect(screen.getByRole('button', { name: 'Show fewer' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('says fund holdings break a tie between buys and fund buying is context only', async () => {
    stub(today({ day: day({ calls: [buy({ facts: { ...buy().facts, conviction_rank: 11 } })] }) }))
    renderApp('/')
    await shown()
    const detail = await open('ETERNAL')
    expect(detail.getByText(/How much they hold breaks a tie between buys; how much they kept buying is context only\.$/)).toBeInTheDocument()
  })

  it('names fund buying only when it shows a buying rank', async () => {
    stub(today({ day: day({ calls: [buy()] }) }))
    renderApp('/')
    await shown()
    const detail = await open('ETERNAL')
    expect(detail.getByText(/How much they hold breaks a tie between buys\.$/)).toBeInTheDocument()
  })

  it('shows the score’s parts with their points', async () => {
    stub(today({ day: day({ calls: [buy()] }) }))
    renderApp('/')
    await shown()
    const detail = await open('ETERNAL')
    expect(detail.getByText('Momentum').nextElementSibling).toHaveTextContent('+2')
    expect(detail.getByText('Trend').nextElementSibling).toHaveTextContent('+1')
  })

  it('says the stock total leaves out a holding with no usable price', async () => {
    stub(today({ day: day({ calls: [...day().calls, noCall({ value: null, why: 'no_close' })] }) }))
    renderApp('/')
    await shown()
    expect(screen.getByText('Without JPL, which has no usable price.')).toBeInTheDocument()
  })

  it('names the shares bought after a waiting gain as waiting behind it', async () => {
    const waiting = sell({ stock: { isin: 'INE021A01026', symbol: 'ASIANPAINT', name: 'Asian Paints', sector: 'Materials' }, held: '40', order: null, later: 'long_term', tax: { short_gain: '0.00', long_gain: '0.00', waits: [{ quantity: '10', long_term_from: '2027-08-02' }], behind: '30' } })
    stub(today({ day: day({ calls: [waiting] }) }))
    renderApp('/')
    await shown()
    const sales = region('Sales waiting')
    expect(sales.getByText('1 waits for young gains to turn long-term')).toBeInTheDocument()
    expect(sales.getByText('ASIANPAINT: waits until young gains turn long-term: 10 shares at a gain from 2 Aug 2027; 30 other shares wait too, since a demat sells the oldest shares first.')).toBeInTheDocument()
    const detail = await open('ASIANPAINT')
    expect(detail.getByText('30 shares bought after them wait too, since a demat sells the oldest shares first.')).toBeInTheDocument()
  })

  it('tops up a small holding to a slot, and counts what he holds', async () => {
    stub(today({ day: day({ calls: [buy({ held: '10', order: { shares: 26, limit: '336.35', amount: '8745.10' } })] }) }))
    renderApp('/')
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
    renderApp('/')
    await shown()
    const detail = await open('ETERNAL')
    expect(detail.getByText(/An earlier buy filled only in part; this buys the rest of the slot\.$/)).toBeInTheDocument()
  })

  it('says a top-up the money limits adds what the money buys, not the rest of the slot', async () => {
    const since = { previous: '2026-12-22', done: [], partly: ['ETERNAL'], new: [] }
    const short = buy({ held: '10', order: { shares: 5, limit: '336.35', amount: '1681.75' }, by_money: true })
    stub(today({ day: day({ calls: [short] }) }))
    const first = renderApp('/')
    await shown()
    expect((await open('ETERNAL')).getByText(/You hold ₹3,330 of it, under half a slot; this adds what the money freed by sales buys, up to one slot\.$/)).toBeInTheDocument()
    first.unmount()
    stub(today({ day: day({ since, calls: [short] }) }))
    renderApp('/')
    await shown()
    expect((await open('ETERNAL')).getByText(/An earlier buy filled only in part; this adds what the money freed by sales buys, up to one slot\.$/)).toBeInTheDocument()
    expect(screen.queryByText(/rest of the slot/)).not.toBeInTheDocument()
  })

  it('says why a stock the board cannot rank has no call', async () => {
    stub(today({ day: day({ calls: [hold(), { verb: 'no_call', stock: { isin: 'INE0J1Y01017', symbol: 'JPL', name: 'Jaiprakash Power', sector: null }, held: '100', value: '1800.00', why: 'unranked' }] }) }))
    renderApp('/')
    await shown()
    expect(region(/^Hold\b/).getByText('JPL: too little clean history to rank')).toBeInTheDocument()
    expect(region('Sell today').getByText('Nothing to sell today.')).toBeInTheDocument()
    expect(region('What to buy').getByText('Nothing to buy.')).toBeInTheDocument()
  })

  it('words a trim by what it keeps, with the rule’s numbers from the API', async () => {
    stub(today({ day: day({ calls: [trim()], trim_slots: '3', order_slots: 4 }) }))
    renderApp('/')
    await shown()
    expect(within(row('HDFCBANK')).getByText('TRIM')).toBeInTheDocument()
    expect(within(row('HDFCBANK')).getByText('25 of 60')).toBeInTheDocument()
    expect(screen.getByText('Today’s orders', { selector: 'dt' }).nextElementSibling).toHaveTextContent('0 sells · 1 trim · 0 buys')
    const detail = await open('HDFCBANK')
    expect(detail.getByText('Worth more than 3 slots of ₹30,700, so it is trimmed to 35 shares; it still scores too low to keep it larger.')).toBeInTheDocument()
    expect(detail.getAllByText('Context:').length).toBeGreaterThan(0)
  })

  it('says young gains, not the order cap, are why a sale leaves shares', async () => {
    const waiting = sell({ held: '130', order: { shares: 118, amount: '145730.00' }, tax: { short_gain: '0.00', long_gain: '-3000.00', waits: [{ quantity: '10', long_term_from: '2027-09-02' }], behind: '2' } })
    stub(today({ day: day({ calls: [waiting] }) }))
    renderApp('/')
    await shown()
    const detail = await open('RELIANCE')
    expect(detail.getByText(/The other 12 shares wait until young gains turn long-term, the first on 2 Sep 2027\./)).toBeInTheDocument()
    expect(detail.queryByText(/One order sells at most/)).not.toBeInTheDocument()
  })

  it('names both the shares that go on later days and those that wait for long-term', async () => {
    const both = sell({ held: '130', order: { shares: 49, amount: '60515.00' }, tax: { short_gain: '0.00', long_gain: '-3000.00', waits: [{ quantity: '10', long_term_from: '2027-09-02' }], behind: '2' } })
    stub(today({ day: day({ calls: [both] }) }))
    renderApp('/')
    await shown()
    const detail = await open('RELIANCE')
    expect(detail.getByText(/One order sells at most 2 slots, so 69 shares go on later days\. After them, 12 shares wait until young gains turn long-term, the first on 2 Sep 2027\./)).toBeInTheDocument()
  })

  it('states the trend’s real comparisons and a high it is at', async () => {
    const at = buy({ facts: { ...buy().facts, close: '95.00', ema50: '90.00', ema200: '100.00', trend: 0, from_high: '-0.4' } })
    stub(today({ day: day({ calls: [at] }) }))
    renderApp('/')
    await shown()
    const detail = await open('ETERNAL')
    expect(detail.getByText('Trend: ₹95 is above its 50-day average of ₹90 and under its 200-day average of ₹100; the 50-day is under the 200-day.')).toBeInTheDocument()
    expect(detail.getByText('It is at its 52-week high.')).toBeInTheDocument()
  })

  it('says, folded at the foot, that the backtest tested the signal, not the pacing or sizing', async () => {
    stub(today())
    renderApp('/')
    await shown()
    const how = screen.getByText('How this works').closest('details')!
    expect(how).not.toHaveAttribute('open')
    expect(within(how).getByText(/The backtest tested this signal, the momentum and trend bands: from June 2006 to November 2026 it made 21\.5% a year/)).toBeInTheDocument()
    expect(within(how).getByText(/The pacing of a few orders a day, the cap on one sale order and the sizing are choices it did not test\./)).toBeInTheDocument()
  })

  it('says what Groww shows done or partly done', async () => {
    stub(today({ day: day({ calls: [sell({ progress: { state: 'done', filled: 49, left: 0 } }), sell({ stock: { isin: 'X', symbol: 'TMPV', name: 'Tata Motors PV', sector: null }, progress: { state: 'partly', filled: 19, left: 30 } })] }) }))
    renderApp('/')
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
    renderApp('/')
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
    stub(today())
    renderApp('/')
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
    stub(today({ day: day({ calls: [lone('BOSCHLTD', '35000.00', '35388.42'), lone('PAGEIND', '30500.00', '30838.61'), lone('MARUTI', '15300.00', '15469.38'), hold()] }) }))
    renderApp('/')
    await shown()
    expect(within(row('BOSCHLTD')).getByText('one share costs more than a slot')).toBeInTheDocument()
    expect(within(row('PAGEIND')).getByText('one share costs more than a slot')).toBeInTheDocument()
    expect(within(row('MARUTI')).getByText('the whole shares a slot buys come to under half a slot')).toBeInTheDocument()
  })

  it('counts sales that wait their turn as more only when a sale goes today', async () => {
    const paced = (symbol: string) => sell({ stock: { isin: symbol, symbol, name: symbol, sector: null }, order: null, later: 'paced', tax: null })
    stub(today({ day: day({ calls: [paced('LT'), paced('TCS'), buy()] }) }))
    renderApp('/')
    await shown()
    expect(region('Sales waiting').getByText('2 sales over the next sessions, in this order')).toBeInTheDocument()
  })

  it('lays the holds out in one row, with the holdings that have no call and the hedge', async () => {
    stub(today())
    renderApp('/')
    await shown()
    const holds = region(/^Hold\b/)
    expect(holds.getByRole('button', { name: 'INFY' })).toBeInTheDocument()
    expect(holds.getByText('₹32,000')).toBeInTheDocument()
    expect(holds.getByText('JPL: under 200 days of prices')).toBeInTheDocument()
    expect(holds.getByText('GOLDBEES and SILVERBEES: your hedge, no call')).toBeInTheDocument()
    expect(holds.getByText('₹85,418')).toBeInTheDocument()
    expect((await open('INFY')).getByText('Hold 20 shares, worth ₹32,000.')).toBeInTheDocument()
  })

  it('shows a value it cannot know as a dash, never ₹0', async () => {
    const split = { verb: 'no_call', stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null }, held: '100', value: null, why: 'corporate_action' } as const
    const hedge = [{ symbol: 'GOLDBEES', name: 'Nippon India ETF Gold BeES', quantity: '440', value: null }]
    stub(today({ day: day({ calls: [hold(), split], hedge }) }))
    renderApp('/')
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
    renderApp('/')
    await shown()
    expect(region('Since the day before').getByText('Since Tue 22 Dec 2026: Groww shows TATASTEEL done. RELIANCE joined the sells.')).toBeInTheDocument()
  })
})

describe('Today on a wide screen', () => {
  beforeEach(() => {
    vi.stubGlobal('innerWidth', 1600)
  })

  it('shows the first sale in a panel of its own, and the call of each row clicked', async () => {
    stub(today({ day: day({ calls: [...day().calls.filter((c) => c.verb !== 'buy'), buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null } })] }) }))
    renderApp('/')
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
    renderApp('/')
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
    renderApp('/')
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
    renderApp('/')
    await shown()
    expect(region('Sell today').getByText('Nothing to sell today.')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: /^Hold\b/ })).toBeInTheDocument()
  })

  it('shows the last day under a banner, as that day’s orders and not today’s', async () => {
    stub(today({ waiting: 'not_trading_day', day: day({ calls: [...day().calls, buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null } })] }) }))
    renderApp('/')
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
    renderApp('/')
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
    renderApp('/')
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
    renderApp('/')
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
    renderApp('/')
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
    const { queryClient } = renderApp('/')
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
      const early = renderApp('/')
      expect(await screen.findByText('Groww has not synced your holdings today yet. It syncs at 08:50.', {}, { timeout: 10_000 })).toBeInTheDocument()
      early.unmount()
      vi.setSystemTime(new Date('2026-12-23T05:00:00Z'))
      renderApp('/')
      expect(await screen.findByText('Groww has not synced your holdings today yet.', {}, { timeout: 10_000 })).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('says a day not built before the session closed is missed', async () => {
    stub(today({ waiting: 'missed', day: null }))
    renderApp('/')
    expect(await screen.findByText('Today’s session closed before its calls were built, so there are none today.', {}, { timeout: 10_000 })).toBeInTheDocument()
  })

  it('keeps the page when the read fails and reads again on request', async () => {
    stub(json({ detail: 'boom' }, 500))
    renderApp('/')
    expect(await screen.findByText('Today’s calls could not be loaded (HTTP 500).', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})
