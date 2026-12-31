import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { renderApp } from '../test/renderApp'
import { page } from '../test/trendcalm'
import type { FundBacktestMonth, FundSelectionResult } from '../api/backtesting'

const selection: FundSelectionResult = {
  names: 25,
  priced: 25,
  return_pct: '0.00',
  imported_at: '2026-06-02T09:15:00+05:30',
  schemes_read: 98,
  schemes_expected: 100,
  reason: null,
}

const month: FundBacktestMonth = {
  month: '2026-01',
  start: '2026-03-02',
  end: '2026-04-01',
  window_reason: null,
  nifty_pct: '-1.00',
  picks: selection,
  conviction: { ...selection, return_pct: '-2.00' },
}

function routes(fundMonths: FundBacktestMonth[], trendStatus = 200) {
  const requested = new Set<string>()
  vi.stubGlobal('fetch', async (request: Request) => {
    const path = new URL(request.url).pathname
    requested.add(path)
    const response = (body: unknown, status = 200) => Response.json(body, { status })
    switch (path) {
      case '/api/auth/state':
        return response({
          authenticated: true,
          password_set: true,
          portfolio_lock_set: true,
          portfolio_unlocked: false,
        })
      case '/api/backtesting/funds':
        return response({ months: fundMonths, caveats: ['Latest corrected disclosures.'] })
      case '/api/trendcalm':
        return response(trendStatus === 200 ? page() : { detail: 'Unavailable' }, trendStatus)
      case '/api/sectors/backtest':
        return response({ backtest: null })
      case '/api/journal/runs':
        return response({ runs: [], summary: [], first_due: null, min_runs: 12, thirds: 'Top and bottom third' })
      default:
        throw new Error(`Unexpected report read: ${path}`)
    }
  })
  return requested
}

describe('Backtesting', () => {
  it('compares only matched months, preserves zero returns and prints while the portfolio is locked', async () => {
    const requests = routes([
      month,
      { ...month, month: '2026-02', picks: { ...selection, priced: 24, return_pct: null, reason: 'Missing a close.' } },
    ])
    const print = vi.fn()
    vi.stubGlobal('print', print)
    renderApp('/backtesting', { readAuth: true })
    expect(await screen.findByText('1 of 2 disclosure months')).toBeInTheDocument()
    const table = within(screen.getByRole('table', { name: 'Monthly fund selections and Nifty 50 returns' }))
    expect(table.getByText('Missing a close.')).toBeVisible()
    expect(table.getByText(/24 of 25 stocks priced/)).toBeVisible()
    expect(table.getAllByText(/after test entry/).length).toBeGreaterThan(0)
    expect(table.getByText(/0\.00%/)).toBeVisible()
    expect(screen.getByText('Recomputed history')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Print / Save PDF' }))
    expect(print).toHaveBeenCalledOnce()
    expect([...requests].sort()).toEqual([
      '/api/auth/state',
      '/api/backtesting/funds',
      '/api/journal/runs',
      '/api/sectors/backtest',
      '/api/trendcalm',
    ])
  })

  it('keeps an unavailable replay distinct from missing history in other methods', async () => {
    routes([], 503)
    renderApp('/backtesting', { readAuth: true })
    expect(await screen.findByText(/Trend 20 page could not be loaded/)).toBeVisible()
    expect(screen.getByText('No monthly fund disclosures are stored yet.')).toBeVisible()
    expect(screen.getByText('No sector replay stored')).toBeVisible()
    expect(screen.getByText('No recorded research runs')).toBeVisible()
  })
})
