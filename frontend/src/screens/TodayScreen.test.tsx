import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Today } from '../api/today'
import { renderApp } from '../test/renderApp'
import { buy, day, hold, sell, today, trim } from '../test/today'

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

/** The page is on screen. The host these tests run on is shared, so the wait is generous. */
async function headline(name: string | RegExp) {
  return screen.findByRole('heading', { level: 1, name }, { timeout: 10_000 })
}

function order(name: string) {
  return within(screen.getByRole('article', { name }))
}

describe('Today with calls', () => {
  it('heads the page with the day, what to do and where the data is from', async () => {
    stub(today())
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 2 sells')
    expect(screen.getByText(/^From Groww at 08:50:00 IST and the close of Tue 22 Dec 2026\. Stocks ₹6,13,749, gold and silver ₹85,418\./)).toBeInTheDocument()
  })

  it('lists only the orders to place today, each with its size, rupees and order type', async () => {
    stub(today())
    renderApp('/')
    await headline(/2 sells/)
    const list = within(screen.getByRole('region', { name: 'Do today' }))
    expect(list.getAllByRole('article').map((a) => a.getAttribute('aria-label'))).toEqual(['SELL RELIANCE', 'SELL TMPV'])
    const first = order('SELL RELIANCE')
    expect(first.getByText('49 of 130')).toBeInTheDocument()
    expect(first.getByText('≈ ₹60,500')).toBeInTheDocument()
    expect(first.getByText('market order')).toBeInTheDocument()
    expect(first.getByText(/One order sells at most two slots/)).toBeInTheDocument()
    expect(order('SELL TMPV').getByText('all 104')).toBeInTheDocument()
    expect(screen.getByText(/^At most 3 sales and 2 buys a day\./)).toBeInTheDocument()
  })

  it('opens a sale’s reasons and tax, through Change', async () => {
    stub(today())
    renderApp('/')
    await headline(/2 sells/)
    const first = order('SELL RELIANCE')
    const summary = first.getByText('Why, and tax')
    const details = summary.closest('details')!
    expect(details).not.toHaveAttribute('open')
    await userEvent.click(summary)
    expect(details).toHaveAttribute('open')
    expect(first.getByText(/Momentum: rank 150 of the 200 most traded stocks/)).toBeInTheDocument()
    expect(first.getByText(/Trend: ₹1,235 is under its 200-day average/)).toBeInTheDocument()
    expect(first.getByText('Oldest shares first, on these 49:', { exact: false })).toBeInTheDocument()
    expect(first.getByText('−₹600', { exact: false })).toBeInTheDocument()
  })

  it('sizes a buy at its limit and says it is a limit for today only', async () => {
    stub(today({ day: day({ calls: [buy(), hold()] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    const row = order('BUY ETERNAL')
    expect(row.getByText('36 shares')).toBeInTheDocument()
    expect(row.getByText('up to ₹12,100')).toBeInTheDocument()
    expect(row.getByText('limit ₹336.35, today only')).toBeInTheDocument()
    expect(row.getByText('Why')).toBeInTheDocument()
  })

  it('buys only the rest of a buy that filled in part, and counts what he holds', async () => {
    stub(today({ day: day({ calls: [buy({ held: '10', order: { shares: 26, limit: '336.35', amount: '8745.10' } })] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    const row = order('BUY ETERNAL')
    expect(row.getByText('26 more to your 10')).toBeInTheDocument()
    expect(row.getByText(/this buys the rest of the slot/)).toBeInTheDocument()
    const holdings = within(screen.getByRole('region', { name: 'Your holdings' }))
    expect(holdings.getByText('1 stock: ETERNAL')).toBeInTheDocument()
    expect(holdings.getByText('₹3,330')).toBeInTheDocument()
  })

  it('says why a stock the board cannot rank has no call', async () => {
    stub(today({ day: day({ calls: [hold(), { verb: 'no_call', stock: { isin: 'INE0J1Y01017', symbol: 'JPL', name: 'Jaiprakash Power', sector: null }, held: '100', value: '1800.00', why: 'unranked' }] }) }))
    renderApp('/')
    await headline('Nothing to do today')
    expect(screen.getByText('JPL: too little clean history to rank')).toBeInTheDocument()
  })

  it('words a trim by what it keeps', async () => {
    stub(today({ day: day({ calls: [trim()] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 trim')
    expect(order('TRIM HDFCBANK').getByText('25 of 60')).toBeInTheDocument()
    expect(order('TRIM HDFCBANK').getByText(/so it is trimmed to 35 shares/)).toBeInTheDocument()
  })

  it('says what Groww shows done or partly done', async () => {
    stub(today({ day: day({ calls: [{ ...sell(), state: 'done' }, { ...sell({ stock: { isin: 'X', symbol: 'TMPV', name: 'Tata Motors PV', sector: null } }), state: 'partly' }] }) }))
    renderApp('/')
    await headline(/2 sells/)
    expect(order('SELL RELIANCE').getByText('Groww shows it done')).toBeInTheDocument()
    expect(order('SELL TMPV').getByText('Groww shows part of it done')).toBeInTheDocument()
  })

  it('folds what comes later into two lists, with why each waits', async () => {
    stub(today())
    renderApp('/')
    await headline(/2 sells/)
    const coming = within(screen.getByRole('region', { name: 'Coming up' }))
    await userEvent.click(coming.getByText('2 more sales over the next sessions: ASIANPAINT and LT'))
    expect(coming.getByText('ASIANPAINT: every share that could go is a young gain that waits to turn long-term.')).toBeInTheDocument()
    expect(coming.getByText('LT: waits its turn.')).toBeInTheDocument()
    await userEvent.click(coming.getByText('Buys, first in line: ETERNAL, DIVISLAB and ACUTAAS'))
    expect(coming.getByText('ETERNAL: waits for money from a sale.')).toBeInTheDocument()
    expect(coming.getByText('ACUTAAS: waits: its sector already has five stocks.')).toBeInTheDocument()
  })

  it('sums the holdings by what Today says of them', async () => {
    stub(today())
    renderApp('/')
    await headline(/2 sells/)
    const holdings = within(screen.getByRole('region', { name: 'Your holdings' }))
    expect(holdings.getByText('1 stock: INFY')).toBeInTheDocument()
    expect(holdings.getByText('4 stocks, 2 today')).toBeInTheDocument()
    expect(holdings.getByText('JPL: under 200 days of prices')).toBeInTheDocument()
    expect(holdings.getByText('GOLDBEES and SILVERBEES: your hedge, no call')).toBeInTheDocument()
    expect(holdings.getByText('₹85,418')).toBeInTheDocument()
  })

  it('says what changed since the day before', async () => {
    stub(today({ day: day({ since: { previous: '2026-12-22', done: ['TATASTEEL'], partly: [], new: [{ verb: 'sell', symbol: 'RELIANCE' }] } }) }))
    renderApp('/')
    await headline(/2 sells/)
    expect(screen.getByText('Since Tue 22 Dec 2026: Groww shows TATASTEEL done. RELIANCE joined the sells.')).toBeInTheDocument()
  })
})

describe('Today with nothing to place', () => {
  it('says so on a quiet day and still lists the holdings', async () => {
    stub(today({ day: day({ calls: [hold()] }) }))
    renderApp('/')
    await headline('Nothing to do today')
    expect(screen.queryByRole('region', { name: 'Do today' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Your holdings' })).toBeInTheDocument()
  })

  it('shows the last day under a banner while today’s calls wait', async () => {
    stub(today({ waiting: 'not_trading_day' }))
    renderApp('/')
    await headline('Wed 23 Dec 2026: 2 sells')
    expect(screen.getByText('The market is closed today. These are the calls of Wed 23 Dec 2026.')).toBeInTheDocument()
  })

  it('says why there are no calls yet', async () => {
    stub(today({ waiting: 'groww_not_today', groww_synced_at: null, day: null }))
    renderApp('/')
    expect(await screen.findByText('No calls yet', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.getByText('Groww has not synced your holdings today yet. It syncs at 08:50.')).toBeInTheDocument()
  })

  it('says a day not built by the last build is missed', async () => {
    stub(today({ waiting: 'missed', day: null }))
    renderApp('/')
    expect(await screen.findByText('Today’s calls were not built before the last build of the day at 15:30, so there are none today.', {}, { timeout: 10_000 })).toBeInTheDocument()
  })

  it('keeps the page when the read fails and reads again on request', async () => {
    stub(json({ detail: 'boom' }, 500))
    renderApp('/')
    expect(await screen.findByText('Today’s calls could not be loaded (HTTP 500).', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})
