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

/** The page is on screen. The host these tests run on is shared, so the wait is generous. */
async function headline(name: string | RegExp) {
  return screen.findByRole('heading', { level: 1, name }, { timeout: 10_000 })
}

function order(name: string) {
  return within(screen.getByRole('article', { name }))
}

// The test day is Wed 23 Dec 2026, at 10:30 IST.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-23T05:00:00Z'))
})

afterEach(() => {
  vi.useRealTimers()
})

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
    expect(first.getByText(/One order sells at most 2 slots/)).toBeInTheDocument()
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
    expect(first.getByText('Trend: ₹1,235 is under its 50-day average of ₹1,300 and under its 200-day average of ₹1,350; the 50-day is under the 200-day.')).toBeInTheDocument()
    expect(first.getByText('Oldest shares first, on these 49:', { exact: false })).toBeInTheDocument()
    expect(first.getByText('−₹600', { exact: false })).toBeInTheDocument()
  })

  it('sizes a buy at its limit to the rupee, before charges, and says it is a limit for today only', async () => {
    stub(today({ day: day({ calls: [buy(), hold()] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    const row = order('BUY ETERNAL')
    expect(row.getByText('36 shares')).toBeInTheDocument()
    expect(row.getByText('up to ₹12,109 before charges')).toBeInTheDocument()
    expect(row.getByText('limit ₹336.35, today only')).toBeInTheDocument()
    expect(row.getByText('Why')).toBeInTheDocument()
  })

  it('says fund holdings break a tie between buys and fund buying is context only', async () => {
    stub(today({ day: day({ calls: [buy({ facts: { ...buy().facts, conviction_rank: 11 } })] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    const row = order('BUY ETERNAL')
    await userEvent.click(row.getByText('Why'))
    expect(row.getByText(/How much they hold breaks a tie between buys; how much they kept buying is context only\.$/)).toBeInTheDocument()
  })

  it('names fund buying only when it shows a buying rank', async () => {
    stub(today({ day: day({ calls: [buy()] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    const row = order('BUY ETERNAL')
    await userEvent.click(row.getByText('Why'))
    expect(row.getByText(/How much they hold breaks a tie between buys\.$/)).toBeInTheDocument()
  })

  it('says the stock total leaves out a holding with no usable price', async () => {
    stub(today({ day: day({ calls: [...day().calls, noCall({ value: null, why: 'no_close' })] }) }))
    renderApp('/')
    await headline(/2 sells/)
    expect(screen.getByText(/Stocks ₹[\d,]+ without JPL, which has no usable price,/)).toBeInTheDocument()
  })

  it('names the shares bought after a waiting gain as waiting behind it', async () => {
    const waiting = sell({ stock: { isin: 'INE021A01026', symbol: 'ASIANPAINT', name: 'Asian Paints', sector: 'Materials' }, held: '40', order: null, later: 'long_term', tax: { short_gain: '0.00', long_gain: '0.00', waits: [{ quantity: '10', long_term_from: '2027-08-02' }], behind: '30' } })
    stub(today({ day: day({ calls: [waiting] }) }))
    renderApp('/')
    await headline(/Nothing to do today|Wed 23 Dec/)
    const coming = within(screen.getByRole('region', { name: 'Coming up' }))
    await userEvent.click(coming.getByText(/1 sale waits for young gains to turn long-term/))
    expect(coming.getByText('ASIANPAINT: waits until young gains turn long-term: 10 shares at a gain from 2 Aug 2027; 30 other shares wait too, since a demat sells the oldest shares first.')).toBeInTheDocument()
  })

  it('tops up a small holding to a slot, and counts what he holds', async () => {
    stub(today({ day: day({ calls: [buy({ held: '10', order: { shares: 26, limit: '336.35', amount: '8745.10' } })] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    const row = order('BUY ETERNAL')
    expect(row.getByText('26 more to your 10')).toBeInTheDocument()
    expect(row.getByText(/You hold ₹3,330 of it, under half a slot; this buys up to one slot\.$/)).toBeInTheDocument()
    expect(row.queryByText(/filled only in part/)).not.toBeInTheDocument()
    const holdings = within(screen.getByRole('region', { name: 'Your holdings' }))
    expect(holdings.getByText('1 stock: ETERNAL')).toBeInTheDocument()
    expect(holdings.getByText('₹3,330')).toBeInTheDocument()
  })

  it('says a buy that filled in part the day before buys the rest', async () => {
    const since = { previous: '2026-12-22', done: [], partly: ['ETERNAL'], new: [] }
    stub(today({ day: day({ since, calls: [buy({ held: '10', order: { shares: 26, limit: '336.35', amount: '8745.10' } })] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    expect(order('BUY ETERNAL').getByText(/An earlier buy filled only in part; this buys the rest of the slot\.$/)).toBeInTheDocument()
  })

  it('says a top-up the money limits adds what the money buys, not the rest of the slot', async () => {
    const since = { previous: '2026-12-22', done: [], partly: ['ETERNAL'], new: [] }
    const short = buy({ held: '10', order: { shares: 5, limit: '336.35', amount: '1681.75' }, by_money: true })
    stub(today({ day: day({ calls: [short] }) }))
    const first = renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    expect(order('BUY ETERNAL').getByText(/You hold ₹3,330 of it, under half a slot; this adds what the money freed by sales buys, up to one slot\.$/)).toBeInTheDocument()
    first.unmount()
    stub(today({ day: day({ since, calls: [short] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    expect(order('BUY ETERNAL').getByText(/An earlier buy filled only in part; this adds what the money freed by sales buys, up to one slot\.$/)).toBeInTheDocument()
    expect(screen.queryByText(/rest of the slot/)).not.toBeInTheDocument()
  })

  it('says why a stock the board cannot rank has no call', async () => {
    stub(today({ day: day({ calls: [hold(), { verb: 'no_call', stock: { isin: 'INE0J1Y01017', symbol: 'JPL', name: 'Jaiprakash Power', sector: null }, held: '100', value: '1800.00', why: 'unranked' }] }) }))
    renderApp('/')
    await headline('Nothing to do today')
    expect(screen.getByText('JPL: too little clean history to rank')).toBeInTheDocument()
  })

  it('words a trim by what it keeps, with the rule’s numbers from the API', async () => {
    stub(today({ day: day({ calls: [trim()], trim_slots: '3', order_slots: 4 }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 trim')
    const row = order('TRIM HDFCBANK')
    expect(row.getByText('25 of 60')).toBeInTheDocument()
    expect(row.getByText('Worth more than 3 slots of ₹30,700, so it is trimmed to 35 shares; it still scores too low to keep it larger.')).toBeInTheDocument()
    await userEvent.click(row.getByText('Why, and tax'))
    expect(row.getAllByText('In its favour:').length).toBeGreaterThan(0)
    expect(row.queryByText('For the call:')).not.toBeInTheDocument()
  })

  it('says young gains, not the order cap, are why a sale leaves shares', async () => {
    const waiting = sell({ held: '130', order: { shares: 118, amount: '145730.00' }, tax: { short_gain: '0.00', long_gain: '-3000.00', waits: [{ quantity: '10', long_term_from: '2027-09-02' }], behind: '2' } })
    stub(today({ day: day({ calls: [waiting] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 sell')
    const row = order('SELL RELIANCE')
    expect(row.getByText(/The other 12 shares wait until young gains turn long-term, the first on 2 Sep 2027\./)).toBeInTheDocument()
    expect(row.queryByText(/One order sells at most/)).not.toBeInTheDocument()
  })

  it('names both the shares that go on later days and those that wait for long-term', async () => {
    const both = sell({ held: '130', order: { shares: 49, amount: '60515.00' }, tax: { short_gain: '0.00', long_gain: '-3000.00', waits: [{ quantity: '10', long_term_from: '2027-09-02' }], behind: '2' } })
    stub(today({ day: day({ calls: [both] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 sell')
    const row = order('SELL RELIANCE')
    expect(row.getByText(/One order sells at most 2 slots, so 69 shares go on later days\. After them, 12 shares wait until young gains turn long-term, the first on 2 Sep 2027\./)).toBeInTheDocument()
  })

  it('states the trend’s real comparisons and a high it is at', async () => {
    const at = buy({ facts: { ...buy().facts, close: '95.00', ema50: '90.00', ema200: '100.00', trend: 0, from_high: '-0.4' } })
    stub(today({ day: day({ calls: [at] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    const row = order('BUY ETERNAL')
    await userEvent.click(row.getByText('Why'))
    expect(row.getByText('Trend: ₹95 is above its 50-day average of ₹90 and under its 200-day average of ₹100; the 50-day is under the 200-day.')).toBeInTheDocument()
    expect(row.getByText('It is at its 52-week high.')).toBeInTheDocument()
  })

  it('says the backtest tested the signal, not the pacing or sizing', async () => {
    stub(today())
    renderApp('/')
    await headline(/2 sells/)
    expect(screen.getByText(/The backtest tested this signal, the momentum and trend bands: from June 2006 to November 2026 it made 21\.5% a year/)).toBeInTheDocument()
    expect(screen.getByText(/The pacing of a few orders a day, the cap on one sale order and the sizing are choices it did not test\./)).toBeInTheDocument()
  })

  it('says what Groww shows done or partly done', async () => {
    stub(today({ day: day({ calls: [sell({ progress: { state: 'done', filled: 49, left: 0 } }), sell({ stock: { isin: 'X', symbol: 'TMPV', name: 'Tata Motors PV', sector: null }, progress: { state: 'partly', filled: 19, left: 30 } })] }) }))
    renderApp('/')
    await headline(/2 sells/)
    expect(order('SELL RELIANCE').getByText('Groww shows it done')).toBeInTheDocument()
    expect(order('SELL TMPV').getByText('Groww shows part of it done')).toBeInTheDocument()
  })

  it('shows what is left of a part-filled order as the action, with its rupees', async () => {
    const part = buy({ order: { shares: 100, limit: '336.35', amount: '33635.00' }, progress: { state: 'partly', filled: 60, left: 40 } })
    const sale = sell({ progress: { state: 'partly', filled: 19, left: 30 } })
    stub(today({ day: day({ calls: [sale, part] }) }))
    renderApp('/')
    await headline(/1 sell and 1 buy/)
    const bought = order('BUY ETERNAL')
    expect(bought.getByText('40 more of 100')).toBeInTheDocument()
    expect(bought.getByText('up to ₹13,454 before charges')).toBeInTheDocument()
    expect(bought.getByText('Groww shows part of it done')).toBeInTheDocument()
    const sold = order('SELL RELIANCE')
    expect(sold.getByText('30 more of 49')).toBeInTheDocument()
    expect(sold.getByText(`≈ ${formatAboutInr('37050')}`)).toBeInTheDocument()
  })

  it('folds what comes later into lists, with why each waits', async () => {
    stub(today())
    renderApp('/')
    await headline(/2 sells/)
    const coming = within(screen.getByRole('region', { name: 'Coming up' }))
    await userEvent.click(coming.getByText('1 more sale over the next sessions: LT'))
    expect(coming.getByText('LT: waits its turn.')).toBeInTheDocument()
    await userEvent.click(coming.getByText('1 sale waits for young gains to turn long-term: ASIANPAINT from 8 Oct 2027'))
    expect(coming.getByText('ASIANPAINT: waits until young gains turn long-term: 12 shares at a gain from 8 Oct 2027.')).toBeInTheDocument()
    await userEvent.click(coming.getByText('Buys, first in line: ETERNAL, DIVISLAB and ACUTAAS'))
    expect(coming.getByText('ETERNAL: waits for money from a sale.')).toBeInTheDocument()
    expect(coming.getByText('ACUTAAS: waits: its sector already has 5 stocks.')).toBeInTheDocument()
  })

  it('says why a buy a slot cannot size waits', async () => {
    const lone = (symbol: string, close: string, share_cost: string) => buy({ stock: { isin: symbol, symbol, name: symbol, sector: null }, facts: { ...buy().facts, close }, share_cost, order: null, later: 'above_slot' })
    // The slot is ₹30,687.45. PAGEIND closes under it, but one share at its limit with charges is over it.
    stub(today({ day: day({ calls: [lone('BOSCHLTD', '35000.00', '35388.42'), lone('PAGEIND', '30500.00', '30838.61'), lone('MARUTI', '15300.00', '15469.38'), hold()] }) }))
    renderApp('/')
    await headline('Nothing to do today')
    const coming = within(screen.getByRole('region', { name: 'Coming up' }))
    expect(coming.getByText('BOSCHLTD: one share costs more than a slot.')).toBeInTheDocument()
    expect(coming.getByText('PAGEIND: one share costs more than a slot.')).toBeInTheDocument()
    expect(coming.getByText('MARUTI: the whole shares a slot buys come to under half a slot.')).toBeInTheDocument()
  })

  it('counts sales that wait their turn as more only when a sale goes today', async () => {
    const paced = (symbol: string) => sell({ stock: { isin: symbol, symbol, name: symbol, sector: null }, order: null, later: 'paced', tax: null })
    stub(today({ day: day({ calls: [paced('LT'), paced('TCS'), buy()] }) }))
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 1 buy')
    const coming = within(screen.getByRole('region', { name: 'Coming up' }))
    expect(coming.getByText('2 sales over the next sessions: LT and TCS')).toBeInTheDocument()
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

  it('shows a value it cannot know as a dash, never ₹0', async () => {
    const split = { verb: 'no_call', stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null }, held: '100', value: null, why: 'corporate_action' } as const
    const hedge = [{ symbol: 'GOLDBEES', name: 'Nippon India ETF Gold BeES', quantity: '440', value: null }]
    stub(today({ day: day({ calls: [hold(), split], hedge }) }))
    renderApp('/')
    await headline('Nothing to do today')
    const holdings = within(screen.getByRole('region', { name: 'Your holdings' }))
    for (const label of ['No call', 'Gold and silver']) {
      const row = holdings.getByText(label).closest('tr')!
      expect(within(row).getByText('–')).toBeInTheDocument()
      expect(within(row).queryByText('₹0')).not.toBeInTheDocument()
    }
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

  it('shows the last day under a banner, as that day’s orders and not today’s', async () => {
    stub(today({ waiting: 'not_trading_day', day: day({ calls: [...day().calls, buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null } })] }) }))
    renderApp('/')
    await headline('Wed 23 Dec 2026: 2 sells and 1 buy')
    expect(screen.getByText('The market is closed today. These are the calls of Wed 23 Dec 2026.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Do today' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Orders of Wed 23 Dec 2026' })).toBeInTheDocument()
    expect(order('BUY BEL').getByText('limit ₹336.35, that day only')).toBeInTheDocument()
    expect(screen.queryByText(/today only/)).not.toBeInTheDocument()
    expect(screen.getByText('4 stocks, 2 on Wed 23 Dec 2026')).toBeInTheDocument()
  })

  it('after the session closes, heads the orders by their day and says they are worked out again', async () => {
    vi.setSystemTime(new Date('2026-12-23T10:05:00Z'))
    stub(today({ closed: true, day: day({ calls: [...day().calls, buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null } })] }) }))
    renderApp('/')
    await headline('Wed 23 Dec 2026: 2 sells and 1 buy')
    expect(screen.getByText('The session of Wed 23 Dec 2026 has closed. What is not done is worked out again the next trading morning.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Do today' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Orders of Wed 23 Dec 2026' })).toBeInTheDocument()
    expect(screen.queryByText(/today only/)).not.toBeInTheDocument()
  })

  it('words nothing as today’s once its session closes, on a page left open, with no new read', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
    vi.setSystemTime(new Date('2026-12-23T09:59:00Z'))
    stub(today())
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 2 sells')
    expect(screen.getByRole('region', { name: 'Do today' })).toBeInTheDocument()
    await act(() => vi.advanceTimersByTimeAsync(60_000))
    expect(await headline('Wed 23 Dec 2026: 2 sells')).toBeInTheDocument()
    expect(screen.getByText('The session of Wed 23 Dec 2026 has closed. What is not done is worked out again the next trading morning.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Do today' })).not.toBeInTheDocument()
    expect(vi.mocked(fetch).mock.calls.filter(([request]) => new URL((request as Request).url).pathname === '/api/today')).toHaveLength(1)
  })

  it('closes on time even when the wall clock is set back under its timer', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
    vi.setSystemTime(new Date('2026-12-23T09:59:00Z'))
    stub(today())
    renderApp('/')
    await headline('Today, Wed 23 Dec 2026: 2 sells')
    await act(() => vi.advanceTimersByTimeAsync(30_000))
    vi.setSystemTime(new Date(Date.now() - 50))
    await act(() => vi.advanceTimersByTimeAsync(30_100))
    expect(await headline('Wed 23 Dec 2026: 2 sells')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Do today' })).not.toBeInTheDocument()
  })

  it('words nothing as today’s when the day read is not today’s date', async () => {
    vi.setSystemTime(new Date('2026-12-24T05:00:00Z'))
    stub(today({ day: day({ calls: [...day().calls, buy({ stock: { isin: 'INE001', symbol: 'BEL', name: 'Bharat Electronics', sector: null } })] }) }))
    renderApp('/')
    await headline('Wed 23 Dec 2026: 2 sells and 1 buy')
    expect(screen.getByText('Today’s calls could not be read yet. These are the calls of Wed 23 Dec 2026.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Do today' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Orders of Wed 23 Dec 2026' })).toBeInTheDocument()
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
    await headline('Today, Wed 23 Dec 2026: 2 sells')
    await act(() => queryClient.refetchQueries({ queryKey: TODAY }))
    expect(await screen.findByText('Today’s calls could not be loaded (HTTP 500).', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(await headline('Wed 23 Dec 2026: 2 sells')).toBeInTheDocument()
    expect(screen.getByText('Today’s calls could not be read yet. These are the calls of Wed 23 Dec 2026.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Do today' })).not.toBeInTheDocument()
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
