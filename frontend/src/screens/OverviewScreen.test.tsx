import { act, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Overview } from '../api/overview'
import type { Today } from '../api/today'
import { renderApp } from '../test/renderApp'
import { buy, day, hold, sell, today } from '../test/today'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const FAILED = 'This card could not be worked out. The error is in the api’s log.'

function overview(overrides: Partial<Overview> = {}): Overview {
  return {
    as_of: '2026-11-26',
    index: {
      reason: null,
      fix: null,
      value: '624000.00',
      value_as_of: '2026-11-26',
      value_from: '2026-11-26',
      put_in: '600000.00',
      taken_out: '0.00',
      gain: '24000.00',
      twin_value: '636000.00',
      twin_paid_out: '0.00',
      twin_short: '0.00',
      twin_short_since: null,
      twin_gain: '36000.00',
      ahead: '-12000.00',
      twin_as_of: '2026-11-25',
      stale_prices: [],
      points: [
        { day: '2026-09-30', priced_on: '2026-09-30', put_in: '300000.00', twin: '301000.00' },
        { day: '2026-10-30', priced_on: '2026-10-30', put_in: '600000.00', twin: '612000.00' },
        { day: '2026-11-25', priced_on: '2026-11-25', put_in: '600000.00', twin: '636000.00' },
      ],
      left_out: { count: 2, value: '45000.00', unpriced: 0 },
    },
    allowance: {
      reason: null,
      financial_year: 2026,
      allowance: '125000.00',
      used: '95000.00',
      left: '30000.00',
      above: '0.00',
      profile_note: null,
      missing_sales: 0,
      soon: [{ name: 'HDFCBANK', long_term_on: '2026-12-08', quantity: '14', units: false, gain: '2100.00' }],
      soon_reason: null,
      soon_unknown: 0,
      unvouched: [],
    },
    where: {
      reason: null,
      slices: [
        { kind: 'fund_list', value: '300000.00', percent: '48.08' },
        { kind: 'both', value: '24000.00', percent: '3.85' },
        { kind: 'mutual_fund', value: '300000.00', percent: '48.08' },
      ],
      total: '624000.00',
      unpriced: [],
      cash: '24000.00',
      cash_on: '2026-11-20',
      cash_unknown: false,
      fund_list_known: true,
      trend_calm_known: false,
      fund_list_unreadable: false,
      trend_calm_unreadable: false,
      unvouched: [],
    },
    sectors: {
      reason: null,
      bars: [
        { label: 'Banks', value: '200000.00', percent: '61.54' },
        { label: 'No sector', value: '125000.00', percent: '38.46' },
      ],
      stock_value: '325000.00',
      heavy: { label: 'Banks', value: '200000.00', percent: '61.54' },
      unpriced: 0,
      unvouched: [],
    },
    largest: {
      reason: null,
      holdings: [
        { key: '122639', label: 'Parag Parikh Flexi Cap', name: 'Parag Parikh Flexi Cap Fund', value: '300000.00', percent: '48.08', gain: '15000.00', gain_percent: '5.2600', no_lots: false },
        { key: 'INE040A01034', label: 'HDFCBANK', name: 'HDFC Bank Ltd', value: '200000.00', percent: '32.05', gain: null, gain_percent: null, no_lots: true },
      ],
      unpriced: 0,
      unvouched: [],
    },
    fund_picks: { reason: null, month: '2026-10-01', next_due: '2026-12-12', held: 9, size: 25 },
    trend_calm: {
      reason: null,
      latest_trade: '2026-06-01',
      next_trade: '2026-12-01',
      size: 20,
      held: 1,
      rule_a_year: '14.51',
      nifty_a_year: '11.05',
      rule_worst_fall: '-62.97',
      nifty_worst_fall: '-59.86',
      chart: [
        { day: '2006-06-30', rule: '598817', nifty: '600000' },
        { day: '2026-11-23', rule: '9459892', nifty: '4561299' },
      ],
      review_open: false,
      started: '2026-06-01',
      waiting: null,
    },
    freshness: {
      reason: null,
      groww: { day: '2026-11-26', age_days: 0, fresh: true, behind: 0 },
      prices: { day: '2026-11-25', age_days: 1, fresh: false, behind: 2 },
      fund_list: { day: '2026-10-01', age_days: 56, fresh: true, behind: 0 },
      trades: { day: '2026-11-20', age_days: 6, fresh: false, behind: 3 },
    },
    ...overrides,
  }
}

/** The test day's sales only, as Today v2 also places its buys. */
function sales(): Today {
  return today({ day: day({ calls: day().calls.filter((c) => c.verb !== 'buy') }) })
}

function stub(reading: Overview | Response, auth: Record<string, unknown> = {}, calls: Today = today()) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/overview') return reading instanceof Response ? reading : json(reading)
      if (url.pathname === '/api/today') return json(calls)
      if (url.pathname === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null, ...auth })
      return json({})
    }),
  )
}

/** The cards are on screen. The host these tests run on is shared, so the wait is generous. */
async function ready() {
  return screen.findByRole('heading', { name: 'Next steps' }, { timeout: 10_000 })
}

function card(name: string) {
  return within(screen.getByRole('region', { name }))
}

// Today's test day is Wed 23 Dec 2026, at 10:30 IST.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-23T05:00:00Z'))
})

afterEach(() => {
  vi.useRealTimers()
})

describe('Overview', () => {
  it('reads the overview afresh when he comes back from Today', async () => {
    const readings = [overview(), overview({ as_of: '2026-11-27' })]
    let reads = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/overview') return json(readings[Math.min(reads++, 1)])
        if (url.pathname === '/api/today') return json(today())
        if (url.pathname === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null })
        return json({})
      }),
    )
    const { router } = renderApp('/overview', { readAuth: true })
    await ready()

    await act(() => router.navigate('/'))
    await screen.findByRole('region', { name: 'Sell today' }, { timeout: 10_000 })
    await act(() => router.navigate('/overview'))

    expect(await screen.findByText(/stored up to 27 Nov 2026/, {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(reads).toBe(2)
  })

  it('says it is loading until the cards arrive', async () => {
    stub(overview())
    renderApp('/overview', { readAuth: true })
    expect(await screen.findByText('Loading the overview.')).toBeInTheDocument()
    expect(await ready()).toBeInTheDocument()
  })

  it('shows the unlock card while the portfolio is locked', async () => {
    stub(overview(), { portfolio_lock_set: true, portfolio_unlocked: false })
    renderApp('/overview', { readAuth: true })
    expect(await screen.findByLabelText('Portfolio password', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Next steps' })).not.toBeInTheDocument()
  })

  it('offers to try again when the overview cannot be read', async () => {
    stub(json({ detail: 'boom' }, 500))
    renderApp('/overview', { readAuth: true })
    expect(await screen.findByText('The overview could not be loaded (HTTP 500).', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('lays the cards out in order, each with a link to its detail', async () => {
    stub(overview())
    renderApp('/overview', { readAuth: true })
    await ready()
    const titles = screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent)
    expect(titles).toEqual([
      'Next steps',
      'Your money against an index fund',
      'Where your money is',
      'This year’s tax-free allowance',
      'Your stocks by sector',
      'Largest holdings',
      'Fund picks',
      'Trend 20',
      'Is the data fresh?',
    ])
    expect(card('Next steps').getByRole('link', { name: 'See today’s calls' })).toHaveAttribute('href', '/')
    expect(card('This year’s tax-free allowance').getByRole('link', { name: 'Portfolio, Tax' })).toHaveAttribute('href', '/portfolio/tax')
    expect(card('Is the data fresh?').getByRole('link', { name: 'Settings, System' })).toHaveAttribute('href', '/settings/system')
  })

  it('lists today’s orders from the same read as Today', async () => {
    stub(overview(), {}, sales())
    renderApp('/overview', { readAuth: true })
    await ready()
    const steps = card('Next steps')
    expect(await steps.findByText('2 of 2 orders left', {}, { timeout: 10_000 })).toBeInTheDocument()
    const first = within(steps.getByText('Reliance Industries').closest('li')!)
    expect(first.getByText('SELL 49 of 130')).toBeInTheDocument()
    expect(first.getByText('≈ ₹60,500')).toBeInTheDocument()
    expect(first.getByText('market order')).toBeInTheDocument()
    expect(steps.getByText('SELL all 104')).toBeInTheDocument()
    // A sale that waits its turn and a buy with no money yet are not today's orders.
    expect(steps.queryByText('Asian Paints')).not.toBeInTheDocument()
    expect(steps.queryByText('Eternal')).not.toBeInTheDocument()
  })

  it('drops an order Groww shows done and says when every order is done', async () => {
    const calls = sales().day?.calls ?? []
    stub(overview(), {}, today({ day: day({ calls: [sell({ progress: { state: 'done', filled: 49, left: 0 } }), ...calls.slice(1)] }) }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(await card('Next steps').findByText('1 of 2 orders left', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(card('Next steps').queryByText('Reliance Industries')).not.toBeInTheDocument()
  })

  it('shows what is left of a part-filled order beside part of it done', async () => {
    const part = buy({ order: { shares: 100, limit: '336.35', amount: '33635.00' }, progress: { state: 'partly', filled: 60, left: 40 } })
    stub(overview(), {}, today({ day: day({ calls: [part, hold()] }) }))
    renderApp('/overview', { readAuth: true })
    await ready()
    const steps = card('Next steps')
    expect(await steps.findByText('BUY 40 more of 100', {}, { timeout: 10_000 })).toBeInTheDocument()
    const row = within(steps.getByText('Eternal').closest('li')!)
    expect(row.getByText('up to ₹13,454 before charges')).toBeInTheDocument()
    expect(row.getByText('Groww shows part of it done')).toBeInTheDocument()
  })

  it('says when every order of today is done', async () => {
    stub(overview(), {}, today({ day: day({ calls: [sell({ progress: { state: 'done', filled: 49, left: 0 } }), hold()] }) }))
    renderApp('/overview', { readAuth: true })
    expect(await screen.findByText('Groww shows every order of today done.', {}, { timeout: 10_000 })).toBeInTheDocument()
  })

  it('says when there is nothing to do today', async () => {
    stub(overview(), {}, today({ day: day({ calls: [hold()] }) }))
    renderApp('/overview', { readAuth: true })
    expect(await screen.findByText('Nothing to do today', {}, { timeout: 10_000 })).toBeInTheDocument()
  })

  it('shows no orders from an earlier day, only why today’s are not out', async () => {
    stub(overview(), {}, today({ waiting: 'not_trading_day' }))
    renderApp('/overview', { readAuth: true })
    expect(await screen.findByText('The market is closed today.', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(card('Next steps').queryByText(/These are the calls of/)).not.toBeInTheDocument()
    expect(card('Next steps').queryByText('Reliance Industries')).not.toBeInTheDocument()
  })

  it('shows no orders once the session has closed, only that they are worked out again', async () => {
    stub(overview(), {}, today({ closed: true }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(await card('Next steps').findByText('The session of Wed 23 Dec 2026 has closed. What is not done is worked out again the next trading morning.', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(card('Next steps').queryByText('Reliance Industries')).not.toBeInTheDocument()
  })

  it('drops the orders at the instant the session closes, on a page left open', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
    vi.setSystemTime(new Date('2026-12-23T09:59:00Z'))
    stub(overview(), {}, sales())
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(await card('Next steps').findByText('2 of 2 orders left', {}, { timeout: 10_000 })).toBeInTheDocument()
    await act(() => vi.advanceTimersByTimeAsync(60_000))
    expect(await card('Next steps').findByText('The session of Wed 23 Dec 2026 has closed. What is not done is worked out again the next trading morning.', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(card('Next steps').queryByText('Reliance Industries')).not.toBeInTheDocument()
  })

  it('shows no orders from a read that is not of today’s date', async () => {
    vi.setSystemTime(new Date('2026-12-24T05:00:00Z'))
    stub(overview(), {}, today({ closes_at: null }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(await card('Next steps').findByText('Today’s calls could not be read yet.', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(card('Next steps').queryByText('Reliance Industries')).not.toBeInTheDocument()
  })

  it('says why there are no calls yet', async () => {
    stub(overview(), {}, today({ waiting: 'no_groww_sync', groww_synced_at: null, day: null }))
    renderApp('/overview', { readAuth: true })
    expect(await screen.findByText('Groww has not synced your holdings yet.', {}, { timeout: 10_000 })).toBeInTheDocument()
  })

  it('compares the holdings with the same rupees in the Nifty 50 index, and says what it compares', async () => {
    stub(overview())
    renderApp('/overview', { readAuth: true })
    await ready()
    const index = card('Your money against an index fund')
    expect(
      index.getByText('Your holdings are worth ₹6,24,000. The same rupees in the Nifty 50 index, without its dividends, would be worth ₹6,36,000. You are ₹12,000 behind.'),
    ).toBeInTheDocument()
    expect(index.getByText('Your prices up to 26 Nov 2026 · the index’s close of 25 Nov 2026')).toBeInTheDocument()
    expect(index.getByText('Gain since your first trade, sold and held').nextSibling).toHaveTextContent('Up ▲+₹24,000.00')
    expect(index.getByRole('img', { name: /Your holdings are worth ₹6,24,000/ })).toBeInTheDocument()
    expect(index.getByText('Your holdings, 26 Nov 2026')).toBeInTheDocument()
    expect(index.getByText(/Your value is one point, for today/)).toBeVisible()
    expect(index.getByText(/A real index fund would be a little ahead of this line/)).toBeInTheDocument()
    expect(index.getByText(/Cash dividends you received are not counted, while a mutual fund’s NAV includes its own/)).toBeInTheDocument()
    expect(index.queryByText(/Dividends are left out on both sides/)).not.toBeInTheDocument()
    expect(index.getByText(/Groww also lists 2 holdings with no lots yet, worth ₹45,000/)).toBeInTheDocument()
  })

  it('gives one date when his prices and the index close on the same day', async () => {
    stub(overview({ index: { ...overview().index, value_as_of: '2026-11-25', value_from: '2026-11-25' } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Your money against an index fund').getByText('Both at the closes of 25 Nov 2026')).toBeInTheDocument()
  })

  it('names a holding priced more than a week before the newest price', async () => {
    stub(overview({ index: { ...overview().index, stale_prices: [{ label: 'TCS', day: '2026-11-12' }] } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Your money against an index fund').getByText('TCS is priced at 12 Nov 2026, 14 days before the newest price, so its value may be out of date.')).toBeInTheDocument()
  })

  it('gives his prices’ date when only the newest of them shares the index’s', async () => {
    stub(overview({ index: { ...overview().index, value_as_of: '2026-11-25', value_from: '2026-11-20' } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Your money against an index fund').getByText('Your prices up to 25 Nov 2026 · the index’s close of 25 Nov 2026')).toBeInTheDocument()
  })

  it('never shows the index as worth less than nothing when he took out more than it had', async () => {
    stub(
      overview({
        index: {
          ...overview().index,
          value: '12500.00',
          taken_out: '15000.00',
          put_in: '-5000.00',
          twin_value: '0.00',
          twin_paid_out: '10500.00',
          twin_short: '4500.00',
          twin_short_since: '2026-10-30',
          ahead: '17000.00',
        },
      }),
    )
    renderApp('/overview', { readAuth: true })
    await ready()
    const index = card('Your money against an index fund')
    expect(
      index.getByText(
        'Counting what you took out, you have ₹27,500 (₹12,500 held and ₹15,000 taken out); the same rupees in the Nifty 50 index, without its dividends, would have ₹10,500 (₹0 held and ₹10,500 paid out), so you are ₹17,000 ahead.',
      ),
    ).toBeInTheDocument()
    expect(index.getByText('From 30 Oct 2026 you took out more than the index would have held, so it pays out only ₹10,500 of the ₹15,000 you took out.')).toBeInTheDocument()
    expect(index.getByText(/^Counting what you took out/).textContent).not.toContain('−')
    expect(index.getByText('The chart shows only what is held. The headline also counts the ₹15,000 you took out and the ₹10,500 the index paid out.')).toBeInTheDocument()
  })

  it('withholds the comparison with its reason and a link to put it right', async () => {
    stub(overview({ index: { ...overview().index, reason: 'Groww holds 7 of RELIANCE and your imported trades hold 10.', fix: 'portfolio', points: [] } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    const index = card('Your money against an index fund')
    expect(index.getByText('Groww holds 7 of RELIANCE and your imported trades hold 10.')).toBeInTheDocument()
    expect(index.getByRole('link', { name: 'Put it right on Portfolio' })).toHaveAttribute('href', '/portfolio')
    expect(index.queryByText(/Your holdings are worth/)).not.toBeInTheDocument()
  })

  it('shows the allowance used with a meter and the lots turning long-term soon', async () => {
    stub(overview())
    renderApp('/overview', { readAuth: true })
    await ready()
    const allowance = card('This year’s tax-free allowance')
    expect(allowance.getByText('₹95,000 of ₹1,25,000 used · ₹30,000 left')).toBeInTheDocument()
    expect(allowance.getByRole('meter', { name: 'Allowance used' })).toHaveAttribute('aria-valuenow', '95000')
    expect(allowance.getByText(/HDFCBANK, 14 shares/)).toBeInTheDocument()
    expect(allowance.getByText('8 Dec 2026')).toBeInTheDocument()
  })

  it('says what the allowance figure leaves out and when the lots cannot be read', async () => {
    const allowance = overview().allowance
    stub(
      overview({
        allowance: {
          ...allowance,
          missing_sales: 2,
          profile_note: 'The profile’s realised gains are for FY 2025-26, not FY 2026-27, so they are left out.',
          soon: null,
          soon_reason: 'The lots could not be read, so lots turning long-term are not shown.',
        },
      }),
    )
    renderApp('/overview', { readAuth: true })
    await ready()
    const card = within(screen.getByRole('region', { name: 'This year’s tax-free allowance' }))
    expect(card.getByText('Groww shows 2 sales that are not in your imported trades. The used figure leaves them out and may be too low.')).toBeInTheDocument()
    expect(card.getByText(/for FY 2025-26, not FY 2026-27/)).toBeInTheDocument()
    expect(card.getByText('The lots could not be read, so lots turning long-term are not shown.')).toBeInTheDocument()
    expect(card.queryByText(/No lot at a gain/)).not.toBeInTheDocument()
  })

  it('counts a fund lot in units and keeps two lots on one day apart', async () => {
    const allowance = overview().allowance
    const lot = { name: 'Flexi Fund', long_term_on: '2026-12-08', quantity: '12.345', units: true, gain: '100.00' }
    stub(overview({ allowance: { ...allowance, soon: [lot, lot] } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    const card = within(screen.getByRole('region', { name: 'This year’s tax-free allowance' }))
    expect(card.getAllByText(/Flexi Fund, 12.345 units/)).toHaveLength(2)
  })

  it('names every kind in the ring with rupees and percent, and no cash he can no longer state', async () => {
    stub(overview())
    renderApp('/overview', { readAuth: true })
    await ready()
    const where = card('Where your money is')
    const legend = within(where.getByRole('list'))
    expect(legend.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Stocks on the fund list₹3,00,00048.1%',
      'Stocks on both lists₹24,0003.9%',
      'Mutual funds₹3,00,00048.1%',
    ])
    expect(where.queryByText(/Cash in Groww/)).not.toBeInTheDocument()
    expect(where.getByText('₹6.24 L')).toBeInTheDocument()
    expect(where.getByText(/The Trend 20 list is not stored yet/)).toBeInTheDocument()
  })

  it('warns when one sector is above a quarter of the stocks, and gives each holding its gain', async () => {
    stub(overview())
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Your stocks by sector').getByText('Banks is 61.5% of your stocks, more than a quarter.')).toBeInTheDocument()
    const largest = card('Largest holdings')
    expect(largest.getByText('+₹15,000.00')).toHaveTextContent('Up ▲+₹15,000.00')
    expect(largest.getByText('No lots yet')).toBeInTheDocument()
  })

  it('says the shares are of priced holdings when some have no price', async () => {
    stub(overview({ sectors: { ...overview().sectors, unpriced: 1 }, largest: { ...overview().largest, unpriced: 2 } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Your stocks by sector').getByText('Shares are of your priced stocks: 1 has no price yet.')).toBeInTheDocument()
    expect(card('Largest holdings').getByText('Shares are of your priced holdings: 2 have no price yet.')).toBeInTheDocument()
  })

  it('says he holds no stocks when he holds only funds and ETFs', async () => {
    stub(overview({ sectors: { reason: null, bars: [], stock_value: '0.00', heavy: null, unpriced: 0, unvouched: [] } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Your stocks by sector').getByText('You hold no stocks, only funds and ETFs.')).toBeInTheDocument()
  })

  it('says an overdue fund list has been due since its date', async () => {
    stub(overview({ as_of: '2026-12-20' }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Fund picks').getByText('Next list: the Nov 2026 files have been due since 12 Dec 2026.')).toBeInTheDocument()
  })

  it('says which holdings it values at Groww’s count, with the link to import their trades', async () => {
    const flagged = [{ label: 'RELIANCE', fix: 'portfolio' as const, doubt: 'count_differs' as const, valued: true }]
    const base = overview()
    stub(
      overview({
        where: { ...base.where, unvouched: flagged },
        sectors: { ...base.sectors, unvouched: flagged },
        largest: { ...base.largest, unvouched: flagged },
        allowance: { ...base.allowance, unvouched: flagged },
      }),
    )
    renderApp('/overview', { readAuth: true })
    await ready()
    for (const name of ['Where your money is', 'Your stocks by sector', 'Largest holdings']) {
      expect(card(name).getByText('Groww’s count of RELIANCE differs from your imported trades, so it is valued at Groww’s count with no gain.')).toBeInTheDocument()
      expect(card(name).getByRole('link', { name: 'Put it right on Portfolio' })).toHaveAttribute('href', '/portfolio')
    }
    expect(card('This year’s tax-free allowance').getByText(/so its lots are left out of this list/)).toBeInTheDocument()
  })

  it('says when a list or the plan could not be read instead of dropping it', async () => {
    const where = overview().where
    stub(overview({ where: { ...where, cash: null, cash_on: null, cash_unknown: true, fund_list_known: false, fund_list_unreadable: true } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    const ring = card('Where your money is')
    expect(ring.getByText('The fund list could not be read, so its stocks count as other stocks.')).toBeInTheDocument()
    expect(ring.queryByText(/any cash you stated/)).not.toBeInTheDocument()
    expect(ring.queryByText(/fund list (and the Trend 20 list )?(is|are) not stored yet/)).toBeNull()
  })

  it('words each reason apart, names a holding it cannot value, and gives both links', async () => {
    const base = overview()
    const flagged = [
      { label: 'MCX', fix: 'alerts' as const, doubt: 'split_pending' as const, valued: true },
      { label: 'Flexi Fund', fix: 'portfolio' as const, doubt: 'ledger' as const, valued: false },
    ]
    stub(overview({ where: { ...base.where, unvouched: flagged }, largest: { ...base.largest, holdings: [{ ...base.largest.holdings[0]!, gain: null, gain_percent: null, no_lots: false }] } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    const ring = card('Where your money is')
    expect(ring.getByText('A split or bonus of MCX waits to be confirmed, so it is valued at Groww’s count with no gain.')).toBeInTheDocument()
    expect(ring.getByText('The ledger of Flexi Fund does not add up, so its value is not shown and left out here.')).toBeInTheDocument()
    expect(ring.getByRole('link', { name: 'Confirm it in Alerts' })).toHaveAttribute('href', '/alerts')
    expect(ring.getByRole('link', { name: 'Put it right on Portfolio' })).toHaveAttribute('href', '/portfolio')
    expect(card('Largest holdings').getByText('No gain shown')).toBeInTheDocument()
  })

  it('gives the two rules the same four lines', async () => {
    stub(overview())
    renderApp('/overview', { readAuth: true })
    await ready()
    const fund = card('Fund picks')
    expect(fund.getByText('Next list: after the Nov 2026 files arrive, about 12 Dec 2026.')).toBeInTheDocument()
    expect(fund.getByText('You hold 9 of its 25.')).toBeInTheDocument()
    expect(fund.getByText('Tracks the Nifty 50 closely; it has no long record.')).toBeInTheDocument()
    const rule = card('Trend 20')
    expect(rule.getByText('Next review: 1 Dec 2026. Followed here since the review of 1 Jun 2026.')).toBeInTheDocument()
    expect(rule.getByText('You hold 1 of its 20.')).toBeInTheDocument()
    expect(rule.getByText(/Replayed: 14.51% a year after charges and tax, against 11.05% for the Nifty 50, worst fall 63.0% against 59.9%/)).toBeInTheDocument()
  })

  it('says the held counts are not available when his holdings could not be read', async () => {
    stub(overview({ fund_picks: { ...overview().fund_picks, held: null }, trend_calm: { ...overview().trend_calm, held: null } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    for (const name of ['Fund picks', 'Trend 20']) {
      expect(card(name).getByText('Not available: your holdings could not be read.')).toBeInTheDocument()
      expect(card(name).queryByText(/You hold 0/)).not.toBeInTheDocument()
    }
  })

  it('says when a Trend 20 review is open or waiting for its closes', async () => {
    const base = overview().trend_calm
    stub(overview({ trend_calm: { ...base, review_open: true, latest_trade: '2026-12-01' } }))
    const first = renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Trend 20').getByText(/^The review of 1 Dec 2026 is open: its entry prices fill in once its prices are stored\./)).toBeInTheDocument()
    first.unmount()

    stub(overview({ trend_calm: { ...base, waiting: { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-11-30' } } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Trend 20').getByText(/^The review that trades on 1 Dec 2026 is waiting for the closes of 30 Nov 2026\./)).toBeInTheDocument()
  })

  it('says Trend 20 is not available yet when nothing is stored', async () => {
    stub(overview({ trend_calm: { ...overview().trend_calm, reason: 'The Trend 20 rule has no stored review and record yet.', next_trade: null, chart: [] } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Trend 20').getByText(/Not available yet\. The Trend 20 rule has no stored review/)).toBeInTheDocument()
  })

  it('says how fresh each source is in words', async () => {
    stub(overview())
    renderApp('/overview', { readAuth: true })
    await ready()
    const fresh = card('Is the data fresh?')
    const rows = fresh.getAllByRole('listitem').map((item) => item.textContent)
    expect(rows).toEqual([
      'Groww holdings26 Nov 2026Fresh',
      'Stock prices25 Nov 20262 holdings have an old or no price',
      'Fund listOct 2026Fresh',
      'Trades through20 Nov 20263 holdings do not match the trades',
    ])
  })

  it('says the trades only match Groww’s snapshot, never that they are fresh', async () => {
    const freshness = overview().freshness
    stub(overview({ freshness: { ...freshness, trades: { day: '2026-11-20', age_days: 6, fresh: true, behind: 0 } } }))
    renderApp('/overview', { readAuth: true })
    await ready()
    const rows = card('Is the data fresh?').getAllByRole('listitem').map((item) => item.textContent)
    expect(rows[3]).toBe('Trades through20 Nov 2026Quantities match Groww’s snapshot of 26 Nov 2026')
  })

  it('shows a card that cannot be worked out with its reason and leaves the others', async () => {
    stub(
      overview({
        index: { ...overview().index, reason: 'A holding in the ledger has no price yet, so the value today is not known.', points: [] },
        sectors: { reason: FAILED, bars: [], stock_value: null, heavy: null, unpriced: 0, unvouched: [] },
      }),
    )
    renderApp('/overview', { readAuth: true })
    await ready()
    expect(card('Your money against an index fund').getByText(/A holding in the ledger has no price yet/)).toBeInTheDocument()
    expect(card('Your stocks by sector').getByText(FAILED)).toBeInTheDocument()
    expect(card('Largest holdings').getByText('HDFCBANK')).toBeInTheDocument()
  })

  it('says when nothing is held yet', async () => {
    stub(
      overview({
        where: { ...overview().where, slices: [], total: '0.00', cash: null, cash_on: null },
        largest: { reason: null, holdings: [], unpriced: 0, unvouched: [] },
        sectors: { reason: null, bars: [], stock_value: '0.00', heavy: null, unpriced: 0, unvouched: [] },
      }),
    )
    renderApp('/overview', { readAuth: true })
    expect(await screen.findByText('No holdings yet', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(card('Where your money is').getByText('Nothing is held yet.')).toBeInTheDocument()
  })
})
