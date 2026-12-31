import { focusManager } from '@tanstack/react-query'
import { act, configure, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PicksToday } from '../api/picks'
import type { TrendCalmAdvice } from '../api/trendcalm'
import { add, hold, keep, buy as pickBuy, planned, sell, step, today, trim } from '../test/picks'
import { renderApp } from '../test/renderApp'
import { advice, page } from '../test/trendcalm'
import { BUDGET_KEY } from './trendCalmShared'
import { BOOK_UNKNOWN, REREAD_NEEDED, FUND_LIST_FAILED, NO_FUND_LIST, PREVIEW_ONLY, SELL_ALL, growwWaiting, startThen } from './trendCalmSentences'

// The screen reads the rule, its advice and Today before it settles, so on a loaded machine its
// waits need longer than the defaults.
configure({ asyncUtilTimeout: 5000 })
vi.setConfig({ testTimeout: 30_000 })

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

// Today says sell of a stock Trend 20 holds, hold of the one Trend 20 says to sell, and holds a
// stock Trend 20 does not name.
const PICKS = today([
  sell('Tata Consultancy', { isin: 'INETATACO01' }),
  hold('Maruti Suzuki', { isin: 'INEMARUTI01' }),
  hold('HDFC Bank'),
  pickBuy('Reliance Industries'),
])

function stub(answer: TrendCalmAdvice = advice(), picks: PicksToday | Response = PICKS): string[] {
  const budgets: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/trendcalm') return json(page())
      if (url.pathname === '/api/trendcalm/advice') {
        budgets.push(((await request.json()) as { budget: string }).budget)
        return json(answer)
      }
      if (url.pathname === '/api/picks/today') return picks instanceof Response ? picks : json(picks)
      if (url.pathname === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null })
      return json({})
    }),
  )
  return budgets
}

afterEach(() => {
  try {
    localStorage.removeItem(BUDGET_KEY)
  } catch {
    // Nothing was stored.
  }
})

describe('Trend 20 Today', () => {
  it('lays out the review as Today does, with what the Fund picks plan says beside each stock', async () => {
    stub()
    renderApp('/trend-20-today', { readAuth: true })
    expect(await screen.findByRole('heading', { level: 1, name: 'Trend 20 Today' })).toBeInTheDocument()
    expect(await screen.findByText(PREVIEW_ONLY)).toBeInTheDocument()

    const sell = within(await screen.findByRole('region', { name: 'Step 1. What left the list' }))
    expect(sell.getByText('Maruti Suzuki')).toBeInTheDocument()
    expect(sell.getByText('You hold 3 shares.')).toBeInTheDocument()
    expect(sell.getByText(SELL_ALL)).toBeInTheDocument()
    expect(await sell.findByText('The Fund picks plan says hold it.')).toBeInTheDocument()

    const buys = within(screen.getByRole('region', { name: 'Step 2. Buy the new members' }))
    expect(buys.getByText('Buy 10 shares')).toBeInTheDocument()
    expect(buys.getByText('One share costs more than a slot')).toBeInTheDocument()
    expect(buys.getAllByText('The Fund picks plan names no action for it.')).toHaveLength(2)

    expect(screen.getByRole('heading', { name: 'Orders for the review of 1 Dec 2026' })).toBeInTheDocument()
    expect(screen.getByText('₹1,50,000')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /Nothing to do/ }))
    expect(screen.getByText('Tata Consultancy')).toBeInTheDocument()
    expect(screen.getByText('The Fund picks plan says sell all of it: the fund list no longer names it.')).toBeInTheDocument()
  })

  it('names where Today and Trend 20 part ways', async () => {
    stub()
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('0 of the rule’s 3 are also on Today’s fund list.')).toBeInTheDocument()
    expect(against.getByText('Trend 20 holds, Today sells or trims: Tata Consultancy.')).toBeInTheDocument()
    expect(against.getByText('Trend 20 says sell, Today keeps: Maruti Suzuki.')).toBeInTheDocument()
    // Costly Mills costs more than a slot, so Trend 20 buys none of it.
    expect(against.getByText('Trend 20 buys, Today does not: Multi Commodity.')).toBeInTheDocument()
    expect(against.getByText('Trend 20 says nothing of the other stock you hold: HDFC Bank.')).toBeInTheDocument()
    expect(against.queryByText(/agree/)).not.toBeInTheDocument()
  })

  it('names a trim Today asks of a stock Trend 20 holds, and a top-up of one Trend 20 sells', async () => {
    stub(advice(), today([trim('Tata Consultancy', { isin: 'INETATACO01' }), add('Maruti Suzuki', { isin: 'INEMARUTI01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 holds, Today sells or trims: Tata Consultancy.')).toBeInTheDocument()
    expect(against.getByText('Trend 20 says sell, Today buys more: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.queryByText(/agree/)).not.toBeInTheDocument()
  })

  it('names a top-up Today asks of a stock Trend 20 holds as it is', async () => {
    stub(advice(), today([add('Tata Consultancy', { isin: 'INETATACO01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 holds as it is, Today buys more: Tata Consultancy.')).toBeInTheDocument()
  })

  it('says they agree only on the rule’s stocks, and leaves out a stock a stored plan saw sold', async () => {
    const sold = sell('HDFC Bank', { step: step({ groww_done: true, groww_quantity: '0' }) })
    stub(advice({ left: [] }), planned([hold('Tata Consultancy', { isin: 'INETATACO01' }), sold]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('On the rule’s stocks you hold, Today and Trend 20 agree.')).toBeInTheDocument()
    expect(against.queryByText(/HDFC Bank/)).not.toBeInTheDocument()
  })

  it('compares nothing he holds before Groww has synced his whole book', async () => {
    stub(advice({ groww_waiting: 'no_groww_sync', sizing: false, sizes_until: null, holdings_as_of: null, held: [], left: [] }))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText(BOOK_UNKNOWN)).toBeInTheDocument()
    expect(against.queryByText(/agree|you hold:/)).not.toBeInTheDocument()
    expect(against.getByText('On Trend 20’s list and not on Today’s: Multi Commodity and Costly Mills.')).toBeInTheDocument()
    expect(screen.getByText(growwWaiting('no_groww_sync'))).toBeInTheDocument()
    expect(screen.queryByText(/you do not hold it/)).not.toBeInTheDocument()
  })

  it('hides the sizes and his lots once they expire', async () => {
    const own = { sell_now: '1', waits: [{ quantity: '2', bought: '2026-06-02', long_term_from: '2027-06-03' }], behind: '0' }
    stub(advice({ sizes_until: '2020-01-01', left: [{ ...advice().left[0], own }] }))
    renderApp('/trend-20-today', { readAuth: true })
    const sell = within(await screen.findByRole('region', { name: 'Step 1. What left the list' }))
    expect(sell.getByText(SELL_ALL)).toBeInTheDocument()
    expect(sell.queryByText(/Keep the 2 shares/)).not.toBeInTheDocument()
    expect(screen.queryByText('Buy 10 shares')).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Step 2. Buy at the review' })).toBeInTheDocument()
  })

  it('names a stock that left which Today names no action for', async () => {
    stub(advice({ held: [] }), planned([hold('HDFC Bank')]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 says sell, Today names no action: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.queryByText(/agree/)).not.toBeInTheDocument()
  })

  it('lists every member off Today’s list outside a review, held ones too', async () => {
    stub(advice({ sizing: false, sizes_until: null, in_window: false, left: [] }), today([keep('Tata Consultancy', { isin: 'INETATACO01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('On Trend 20’s list and not on Today’s: Multi Commodity, Costly Mills and Tata Consultancy.')).toBeInTheDocument()
  })

  it('reads a buy Today’s plan has seen done in Groww as Today holding it', async () => {
    const tcs = advice().held[0]
    stub(
      advice({ buys: [], held: [{ ...tcs, isin: 'INEMULTIC01', name: 'Multi Commodity', quantity: '10' }], left: [] }),
      planned([pickBuy('Multi Commodity', { isin: 'INEMULTIC01', step: step({ groww_quantity: '10', groww_done: true }) })]),
    )
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('On the rule’s stocks you hold, Today and Trend 20 agree.')).toBeInTheDocument()
    expect(against.queryByText(/buys more/)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Nothing to do/ }))
    expect(screen.getByText('The Fund picks plan’s buy is done in Groww, so it holds it now.')).toBeInTheDocument()
  })

  it('names a stock he holds that leaves at the coming review', async () => {
    stub(advice({ held: [], left: [{ ...advice().left[0], pending: true }] }), today([hold('Maruti Suzuki', { isin: 'INEMARUTI01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 sells at its coming review, Today does not: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.queryByText(/agree/)).not.toBeInTheDocument()
  })

  it('tags a stock that left as Wait when every share waits to turn long-term', async () => {
    const own = { sell_now: '0', waits: [{ quantity: '3', bought: '2026-06-02', long_term_from: '2027-06-03' }], behind: '0' }
    stub(advice({ left: [{ ...advice().left[0], own }] }))
    renderApp('/trend-20-today', { readAuth: true })
    const sell = within(await screen.findByRole('region', { name: 'Step 1. What left the list' }))
    expect(sell.getByText('Wait')).toBeInTheDocument()
    expect(sell.queryByText('Sell')).not.toBeInTheDocument()
  })

  it('offers a retry when what to do cannot be worked out', async () => {
    let asked = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/trendcalm') return json(page())
        if (url.pathname === '/api/trendcalm/advice') {
          asked += 1
          return asked > 1 ? json(advice()) : json({}, 500)
        }
        if (url.pathname === '/api/picks/today') return json(PICKS)
        if (url.pathname === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null })
        return json({})
      }),
    )
    renderApp('/trend-20-today', { readAuth: true })
    await userEvent.click(await screen.findByRole('button', { name: /Retry|Try again/ }))
    expect(await screen.findByRole('region', { name: 'Step 1. What left the list' })).toBeInTheDocument()
  })

  it('says a sale Today’s plan saw done leaves him holding none', async () => {
    stub(
      advice({ held: [], left: [] }),
      planned([
        sell('Multi Commodity', { isin: advice().buys[0].isin, step: step({ groww_done: true, groww_quantity: '0' }) }),
        trim('Costly Mills', { isin: advice().buys[1].isin, step: step({ groww_done: true, groww_quantity: '0' }) }),
      ]),
    )
    renderApp('/trend-20-today', { readAuth: true })
    const buys = within(await screen.findByRole('region', { name: 'Step 1. Buy the new members' }))
    expect(await buys.findByText('The Fund picks plan’s sell is done in Groww, and you hold none now.')).toBeInTheDocument()
    expect(buys.getByText('The Fund picks plan’s trim is done in Groww, and you hold none now.')).toBeInTheDocument()
    expect(buys.queryByText(/plan says sell|holds it now/)).not.toBeInTheDocument()
  })

  it('reads a stock that left and waits to turn long-term as kept, not sold', async () => {
    const own = { sell_now: '0', waits: [{ quantity: '3', bought: '2026-06-02', long_term_from: '2027-06-03' }], behind: '0' }
    const waits = advice({ held: [], left: [{ ...advice().left[0], own }] })
    stub(waits, today([sell('Maruti Suzuki', { isin: 'INEMARUTI01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 keeps them until they are long-term, Today sells or trims: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.queryByText(/agree/)).not.toBeInTheDocument()
  })

  it('does not say Trend 20 sells a waiting stock Today keeps', async () => {
    const own = { sell_now: '0', waits: [{ quantity: '3', bought: '2026-06-02', long_term_from: '2027-06-03' }], behind: '0' }
    stub(advice({ held: [], left: [{ ...advice().left[0], own }] }), today([hold('Maruti Suzuki', { isin: 'INEMARUTI01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('On the rule’s stocks you hold, Today and Trend 20 agree.')).toBeInTheDocument()
    expect(against.queryByText(/says sell/)).not.toBeInTheDocument()
  })

  it('stops comparing holdings when a reread fails, without blaming Groww', async () => {
    let calls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/trendcalm') return json(page())
        if (url.pathname === '/api/trendcalm/advice') {
          calls += 1
          return calls > 1 ? json({}, 500) : json(advice())
        }
        if (url.pathname === '/api/picks/today') return json(PICKS)
        if (url.pathname === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null })
        return json({})
      }),
    )
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText(/Trend 20 holds, Today sells or trims/)).toBeInTheDocument()
    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
    await waitFor(() => expect(calls).toBe(2))
    expect(await against.findByText(REREAD_NEEDED)).toBeInTheDocument()
    expect(against.queryByText(BOOK_UNKNOWN)).not.toBeInTheDocument()
    expect(screen.queryByText('Buy 10 shares')).not.toBeInTheDocument()
    focusManager.setFocused(undefined)
  })

  it('counts a buy Today cannot size to one share as no buy', async () => {
    stub(advice(), today([pickBuy('Multi Commodity', { isin: advice().buys[0].isin, sizing: { kind: 'below_one_share' } })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 buys, Today does not: Multi Commodity.')).toBeInTheDocument()
    expect(screen.getByText('The Fund picks plan cannot buy it: one share costs more than its share of your money.')).toBeInTheDocument()
  })

  it('names a waiting stock that left which Today buys more of', async () => {
    const own = { sell_now: '0', waits: [{ quantity: '3', bought: '2026-06-02', long_term_from: '2027-06-03' }], behind: '0' }
    stub(advice({ held: [], left: [{ ...advice().left[0], own }] }), today([add('Maruti Suzuki', { isin: 'INEMARUTI01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 keeps them only until they are long-term, Today buys more: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.queryByText(/agree/)).not.toBeInTheDocument()
  })

  it('names a waiting stock that left which Today names no action for', async () => {
    const own = { sell_now: '0', waits: [{ quantity: '3', bought: '2026-06-02', long_term_from: '2027-06-03' }], behind: '0' }
    stub(advice({ held: [], left: [{ ...advice().left[0], own }] }), planned([hold('HDFC Bank')]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 keeps them only until they are long-term, Today names no action: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.queryByText(/agree/)).not.toBeInTheDocument()
  })

  it('counts a buy Today has no share count for as no buy', async () => {
    stub(advice({ held: [], left: [] }), today([pickBuy('Multi Commodity', { isin: advice().buys[0].isin, sizing: { kind: 'no_budget' } })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 buys, Today does not: Multi Commodity.')).toBeInTheDocument()
    expect(screen.getByText('The Fund picks plan names it on the fund list, but has no share count for it yet.')).toBeInTheDocument()
    expect(screen.queryByText('The Fund picks plan says buy it: it is on the fund list.')).not.toBeInTheDocument()
  })

  it('does not call a trim of a stock Trend 20 sells all of agreement', async () => {
    stub(advice({ held: [] }), today([trim('Maruti Suzuki', { isin: 'INEMARUTI01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 says sell every share, Today only trims: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.queryByText(/agree/)).not.toBeInTheDocument()
  })

  it('does not call a trim of a stock leaving at the coming review agreement', async () => {
    stub(advice({ held: [], left: [{ ...advice().left[0], pending: true }] }), today([trim('Maruti Suzuki', { isin: 'INEMARUTI01' })]))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('Trend 20 sells every share at its coming review, Today only trims: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.queryByText(/agree|Today does not: Maruti/)).not.toBeInTheDocument()
  })

  it('drops what Today said once a reread of Today fails', async () => {
    let calls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/trendcalm') return json(page())
        if (url.pathname === '/api/trendcalm/advice') return json(advice())
        if (url.pathname === '/api/picks/today') {
          calls += 1
          return calls > 1 ? json({}, 500) : json(PICKS)
        }
        if (url.pathname === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null })
        return json({})
      }),
    )
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      renderApp('/trend-20-today', { readAuth: true })
      const against = within(await screen.findByRole('region', { name: 'Against Today' }))
      expect(await against.findByText(/Trend 20 holds, Today sells or trims/)).toBeInTheDocument()
      expect(screen.getByText('The Fund picks plan says hold it.')).toBeInTheDocument()
      // Past the cache's freshness, a return to the tab reads Today again, and that read fails.
      vi.setSystemTime(Date.now() + 60_000)
      act(() => {
        focusManager.setFocused(false)
        focusManager.setFocused(true)
      })
      await waitFor(() => expect(calls).toBe(2))
      expect(await against.findByText(FUND_LIST_FAILED)).toBeInTheDocument()
    } finally {
      focusManager.setFocused(undefined)
      vi.useRealTimers()
    }
    expect(screen.queryByText('The Fund picks plan says hold it.')).not.toBeInTheDocument()
  })

  it('names a stock that left which Trend 20 sells only in part, whether Today sells or trims it', async () => {
    const own = { sell_now: '1', waits: [{ quantity: '2', bought: '2026-06-02', long_term_from: '2027-06-03' }], behind: '0' }
    for (const action of [sell('Maruti Suzuki', { isin: 'INEMARUTI01' }), trim('Maruti Suzuki', { isin: 'INEMARUTI01' })]) {
      stub(advice({ held: [], left: [{ ...advice().left[0], own }] }), today([action]))
      const { unmount } = renderApp('/trend-20-today', { readAuth: true })
      const against = within(await screen.findByRole('region', { name: 'Against Today' }))
      expect(await against.findByText('Trend 20 sells some shares now and keeps the rest until they are long-term, Today sells or trims: Maruti Suzuki.')).toBeInTheDocument()
      expect(against.queryByText(/agree|every share/)).not.toBeInTheDocument()
      unmount()
    }
  })

  it('says when Today cannot be read', async () => {
    stub(advice(), new Response('{}', { status: 500 }))
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText(FUND_LIST_FAILED)).toBeInTheDocument()
    expect(against.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('lists the buys unsized outside a review, and says when to start', async () => {
    stub(advice({ sizing: false, sizes_until: null, in_window: false, next_review: '2099-06-01', left: [] }))
    renderApp('/trend-20-today', { readAuth: true })
    const later = within(await screen.findByRole('region', { name: 'Step 1. Buy at the review' }))
    expect(later.getAllByText('Not sized yet')).toHaveLength(2)
    expect(screen.getByText(startThen('2099-06-01'))).toBeInTheDocument()
    expect(screen.queryByText('Buy 10 shares')).not.toBeInTheDocument()
  })

  it('sizes from the amount the Trend 20 page saved', async () => {
    localStorage.setItem(BUDGET_KEY, '300000')
    const budgets = stub()
    renderApp('/trend-20-today', { readAuth: true })
    await screen.findByRole('region', { name: 'Step 1. What left the list' })
    await waitFor(() => expect(budgets).toEqual(['300000']))
  })

  it('says there is nothing to compare before the first fund list', async () => {
    stub(advice(), { ...PICKS, status: 'no_fund_data', month: null, portfolio: null, actions: [] })
    renderApp('/trend-20-today', { readAuth: true })
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText(NO_FUND_LIST)).toBeInTheDocument()
    expect(screen.queryByText(/^Today says/)).not.toBeInTheDocument()
  })

  it('leaves Today on Fund picks', async () => {
    stub()
    renderApp('/', { readAuth: true })
    expect(await screen.findByRole('heading', { level: 1, name: 'Today' })).toBeInTheDocument()
    expect(screen.queryByText(PREVIEW_ONLY)).not.toBeInTheDocument()
  })
})
