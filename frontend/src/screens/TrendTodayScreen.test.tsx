import { configure, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PicksToday } from '../api/picks'
import type { TrendCalmAdvice } from '../api/trendcalm'
import { hold, buy as pickBuy, sell, today } from '../test/picks'
import { renderApp } from '../test/renderApp'
import { advice, page } from '../test/trendcalm'
import { BUDGET_KEY } from './trendCalmShared'
import { NO_FUND_LIST, PREVIEW_ONLY, SELL_ALL, startThen } from './trendCalmSentences'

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
  it('lays out the review as Today does, with what Today says beside each stock', async () => {
    stub()
    renderApp('/trend-20-today')
    expect(await screen.findByRole('heading', { level: 1, name: 'Trend 20 Today' })).toBeInTheDocument()
    expect(await screen.findByText(PREVIEW_ONLY)).toBeInTheDocument()

    const sell = within(await screen.findByRole('region', { name: 'Step 1. Sell what left the list' }))
    expect(sell.getByText('Maruti Suzuki')).toBeInTheDocument()
    expect(sell.getByText('You hold 3 shares.')).toBeInTheDocument()
    expect(sell.getByText(SELL_ALL)).toBeInTheDocument()
    expect(await sell.findByText('Today says hold it.')).toBeInTheDocument()

    const buys = within(screen.getByRole('region', { name: 'Step 2. Buy the new members' }))
    expect(buys.getByText('Buy 10 shares')).toBeInTheDocument()
    expect(buys.getByText('One share costs more than a slot')).toBeInTheDocument()
    expect(buys.getAllByText('Today: not on its fund list, and you do not hold it.')).toHaveLength(2)

    expect(screen.getByRole('heading', { name: 'Orders for the review of 1 Dec 2026' })).toBeInTheDocument()
    expect(screen.getByText('₹1,50,000')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /Nothing to do/ }))
    expect(screen.getByText('Tata Consultancy')).toBeInTheDocument()
    expect(screen.getByText('Today says sell all of it: the fund list no longer names it.')).toBeInTheDocument()
  })

  it('names where Today and Trend 20 part ways', async () => {
    stub()
    renderApp('/trend-20-today')
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText('0 of the rule’s 3 are also on Today’s fund list.')).toBeInTheDocument()
    expect(against.getByText('Today says sell, Trend 20 keeps: Tata Consultancy.')).toBeInTheDocument()
    expect(against.getByText('Trend 20 says sell, Today keeps: Maruti Suzuki.')).toBeInTheDocument()
    expect(against.getByText('Trend 20 buys, Today does not: Multi Commodity and Costly Mills.')).toBeInTheDocument()
    expect(against.getByText('Trend 20 says nothing of the other stock you hold: HDFC Bank.')).toBeInTheDocument()
  })

  it('lists the buys unsized outside a review, and says when to start', async () => {
    stub(advice({ sizing: false, sizes_until: null, in_window: false, next_review: '2099-06-01', left: [] }))
    renderApp('/trend-20-today')
    const later = within(await screen.findByRole('region', { name: 'Step 1. Buy at the review' }))
    expect(later.getAllByText('Not sized yet')).toHaveLength(2)
    expect(screen.getByText(startThen('2099-06-01'))).toBeInTheDocument()
    expect(screen.queryByText('Buy 10 shares')).not.toBeInTheDocument()
  })

  it('sizes from the amount the Trend 20 page saved', async () => {
    localStorage.setItem(BUDGET_KEY, '300000')
    const budgets = stub()
    renderApp('/trend-20-today')
    await screen.findByRole('region', { name: 'Step 1. Sell what left the list' })
    await waitFor(() => expect(budgets).toEqual(['300000']))
  })

  it('says there is nothing to compare before the first fund list', async () => {
    stub(advice(), { ...PICKS, status: 'no_fund_data', month: null, portfolio: null, actions: [] })
    renderApp('/trend-20-today')
    const against = within(await screen.findByRole('region', { name: 'Against Today' }))
    expect(await against.findByText(NO_FUND_LIST)).toBeInTheDocument()
    expect(screen.queryByText(/^Today says/)).not.toBeInTheDocument()
  })

  it('leaves Today on Fund picks', async () => {
    stub()
    renderApp('/')
    expect(await screen.findByRole('heading', { level: 1, name: 'Today' })).toBeInTheDocument()
    expect(screen.queryByText(PREVIEW_ONLY)).not.toBeInTheDocument()
  })
})
