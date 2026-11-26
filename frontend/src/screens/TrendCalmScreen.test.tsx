import { focusManager } from '@tanstack/react-query'
import { act, configure, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { TrendCalm, TrendCalmAdvice, TrendCalmBuy, TrendCalmMember } from '../api/trendcalm'
import { istDateOf } from '../lib/format'
import { renderApp } from '../test/renderApp'
import { growwWaiting } from './trendCalmSentences'

// This screen makes two requests before it settles, so on a loaded machine its waits need
// longer than the defaults.
configure({ asyncUtilTimeout: 5000 })
vi.setConfig({ testTimeout: 30_000 })

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function member(name: string, sleeve: 'trend' | 'calm', overrides: Partial<TrendCalmMember> = {}): TrendCalmMember {
  return {
    isin: `INE${name.slice(0, 6).toUpperCase().padEnd(6, 'X')}01`,
    name,
    symbol: name.toUpperCase().replace(/\s/g, ''),
    sleeve,
    since: '2026-06-01',
    entry_price: '100.0000',
    trend_rank: sleeve === 'trend' ? 3 : 40,
    calm_rank: sleeve === 'calm' ? 4 : 60,
    r12_pct: '62.0',
    vol_pct: '18.4',
    sector_code: 'banks',
    sector_name: 'Banks',
    price: { close: '1402.5', close_date: '2026-11-23' },
    ...overrides,
  }
}

const MEMBERS = [member('Multi Commodity', 'trend', { since: '2024-12-02', sector_name: 'Capital markets' }), member('Tata Consultancy', 'calm', { since: '2013-06-03', sector_name: 'IT' })]

function page(overrides: Partial<TrendCalm> = {}): TrendCalm {
  const period = (key: string, start: string, end: string, rule: string) => ({ key, start, end, rule, gross: '15.87', nifty: '11.05', basket: '13.69' })
  return {
    rule_version: 1,
    first_published: null,
    waiting: null,
    rule_text: ['Twice a year the rule looks.', 'It holds Trend and Calm.', 'A stock stays while it ranks.'],
    constants: [{ label: 'Reviews', value: 'Signal at the last session of May and November' }],
    review: { rule_version: 1, trade_date: '2026-06-01', signal_date: '2026-05-29', published_at: '2026-11-26T11:30:00+05:30', open: false, universe_size: 100, eligible: 450 },
    next_review: { signal_date: '2026-11-30', trade_date: '2026-12-01' },
    members: MEMBERS,
    entrants: [{ isin: 'INEVEDL01', name: 'Vedanta', symbol: 'VEDL', sleeve: 'trend' }],
    leavers: [{ isin: 'INEMARUTI01', name: 'Maruti Suzuki', symbol: 'MARUTI', sleeve: 'calm', since: '2024-06-03', why: 'rank', rank: 27, keep_rank: 20 }],
    moved: [],
    record: {
      label: 'recomputed history',
      first_trade: '2006-06-01',
      last_session: '2026-11-23',
      years: '20.48',
      start_amount: '600000',
      reviews: 41,
      fixes: { ticks: 16, actions: 56, demergers: 4 },
      chart: [
        { day: '2006-06-01', rule: '598817', nifty: '600000' },
        { day: '2026-11-23', rule: '9459892', nifty: '4561299' },
      ],
      periods: [period('2006-11', '2006-06-01', '2011-12-30', '11.98'), period('whole', '2006-06-01', '2026-11-23', '14.51')],
      worst_fall: { rule: '-62.97', gross: '-63.05', nifty: '-59.86', basket: '-64.85' },
      calendar_years: [
        { year: 2025, rule: '6.99', nifty: '10.51' },
        { year: 2026, rule: '-7.88', nifty: '-2.98' },
      ],
      years_ahead: 13,
      sold: { rule: '9459892', rule_pct: '14.42', nifty: '4561299', nifty_pct: '10.41' },
      charges_before_final: '129948',
      tax_before_final: '1020667',
      charges_total: '140356',
      tax_total: '1148540',
      orders: 590,
      orders_a_year: '28.8',
      starts: [{ years: 5, count: 31, in_profit: 31, ahead: 31, median_rule: '16.29', median_nifty: '10.56', worst_rule: '4.88', worst_nifty: '0.02', worst_gap: '1.12', best_gap: '8.88' }],
      month_pairs: [
        { months: [2, 8], marked: '13.35', sold: '13.20', worst_fall: '-61.05', own: false },
        { months: [5, 11], marked: '14.51', sold: '14.42', worst_fall: '-62.97', own: true },
      ],
      small: { amount: '150000', marked_pct: '14.92', sold: '2556458', sold_pct: '14.85', charges_before_final: '47014', charges_total: '50458', tax_total: '199508', worst_fall: '-62.93', fell_to: '55605' },
    },
    caveats: ['The record is a replay on stocks that are in the Nifty 500 today.', 'The rule has no live record. Every figure here is a replay.'],
    taken_at: '2026-11-26T11:30:00+05:30',
    restated: false,
    ...overrides,
  }
}

function buy(name: string, sleeve: 'trend' | 'calm', overrides: Partial<TrendCalmBuy> = {}): TrendCalmBuy {
  const m = member(name, sleeve)
  return {
    isin: m.isin,
    name,
    symbol: m.symbol,
    sleeve,
    reason: { signal_date: '2026-11-30', kept_to: null, trend_rank: m.trend_rank, calm_rank: m.calm_rank, r12_pct: '62.0', universe_size: 100 },
    price: { close: '700', close_date: '2026-11-23' },
    sizing: 'shares',
    shares: 10,
    amount: '7000.00',
    charges: '9.12',
    ...overrides,
  }
}

function advice(overrides: Partial<TrendCalmAdvice> = {}): TrendCalmAdvice {
  return {
    budget: '150000.00',
    slot: '7500.00',
    sizing: true,
    sizes_until: '2099-12-31',
    in_window: true,
    groww_waiting: null,
    upcoming_trade: null,
    waiting: null,
    review_date: '2026-12-01',
    window_ends: '2026-12-30',
    next_review: '2027-06-01',
    holdings_as_of: '2026-12-01',
    groww_synced_at: '2026-12-01T16:30:00+05:30',
    buys: [buy('Multi Commodity', 'trend'), buy('Costly Mills', 'calm', { sizing: 'above_slot', shares: null, amount: null, charges: null })],
    held: [{ isin: 'INETATACO01', name: 'Tata Consultancy', symbol: 'TCS', sleeve: 'calm', reason: { signal_date: '2026-11-30', kept_to: null, trend_rank: 50, calm_rank: 2, r12_pct: '1.0', universe_size: 100 }, price: null, quantity: '4' }],
    left: [
      {
        isin: 'INEMARUTI01',
        name: 'Maruti Suzuki',
        symbol: 'MARUTI',
        sleeve: 'calm',
        since: '2024-06-03',
        left_on: '2026-12-01',
        why: 'rank',
        rank: 27,
        keep_rank: 20,
        price: null,
        quantity: '3',
        fund_rank: 12,
        pending: false,
      },
    ],
    buy_amount: '7000.00',
    buy_charges: '9.12',
    ...overrides,
  }
}

interface Stub {
  budgets: string[]
}

function stub(reading: TrendCalm | Response, answer: TrendCalmAdvice = advice(), auth: Record<string, unknown> = {}): Stub {
  const seen: Stub = { budgets: [] }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/trendcalm') return reading instanceof Response ? reading : json(reading)
      if (url.pathname === '/api/trendcalm/advice') {
        const body = (await request.json()) as { budget: string }
        seen.budgets.push(body.budget)
        return json(answer)
      }
      if (url.pathname === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null, ...auth })
      return json({})
    }),
  )
  return seen
}

describe('Trend & Calm, round 4', () => {
  it('keeps the sizes lead when the review waiting for prices is the one the advice is for', async () => {
    const waiting = { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-12-01' }
    stub(page({ waiting }), advice({ waiting, review_date: '2026-12-01' }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/sized until 31 Dec 2099/)).toBeInTheDocument()
    expect(todo.queryByText(/is waiting for the closes of/)).not.toBeInTheDocument()
  })

  it('says a review whose trade date has come is waiting for its prices, never to start then', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, in_window: false, next_review: '2020-06-01', buys: [], held: [], left: [] }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText('The review that trades on 1 Jun 2020 is waiting for its prices.')).toBeInTheDocument()
    expect(todo.queryByText(/Start then/)).not.toBeInTheDocument()
  })

  it('reads the page and the advice again together when the IST date turns', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let pages = 0
      let advices = 0
      vi.stubGlobal(
        'fetch',
        vi.fn(async (request: Request) => {
          const url = new URL(request.url)
          if (url.pathname === '/api/trendcalm') {
            pages += 1
            return json(page())
          }
          if (url.pathname === '/api/trendcalm/advice') {
            advices += 1
            return json(advice())
          }
          return json({})
        }),
      )
      renderApp('/trend-calm')
      await screen.findByRole('region', { name: 'What to do' })
      await waitFor(() => expect([pages, advices]).toEqual([1, 1]))

      vi.setSystemTime(Date.now() + 24 * 60 * 60 * 1000)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000)
      })

      await waitFor(() => expect([pages, advices]).toEqual([2, 2]))
    } finally {
      vi.useRealTimers()
    }
  })

  it('says who joins and moves at a review still to trade', async () => {
    stub(
      page({
        review: { ...page().review, open: true, trade_date: '2099-12-01', signal_date: '2099-11-30' },
        moved: [{ isin: 'INEBHARTI01', name: 'Bharti Airtel', symbol: 'BHARTIARTL', from_sleeve: 'trend', to_sleeve: 'calm' }],
      }),
    )
    renderApp('/trend-calm')
    const members = within(await screen.findByRole('region', { name: 'The 20' }))
    expect(members.getByText(/Joins at this review:/)).toBeInTheDocument()
    expect(members.getByText(/Moves group:/)).toBeInTheDocument()
    expect(members.queryByText(/Joined at this review:/)).not.toBeInTheDocument()
  })
})

describe('Trend & Calm, round 3', () => {
  it('asks again when the IST date turns, from an unsized answer, and gets sizes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const unsized = advice({ sizing: false, sizes_until: null, in_window: false, next_review: istDateOf(Date.now() + 24 * 60 * 60 * 1000), buys: [], held: [], left: [] })
      let asked = 0
      vi.stubGlobal(
        'fetch',
        vi.fn(async (request: Request) => {
          const url = new URL(request.url)
          if (url.pathname === '/api/trendcalm') return json(page())
          if (url.pathname === '/api/trendcalm/advice') {
            asked += 1
            return json(asked > 1 ? advice() : unsized)
          }
          return json({})
        }),
      )
      renderApp('/trend-calm')
      const todo = within(await screen.findByRole('region', { name: 'What to do' }))
      expect(await todo.findByText(/Start then\./)).toBeInTheDocument()

      vi.setSystemTime(Date.now() + 24 * 60 * 60 * 1000)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000)
      })

      expect(await todo.findByText('Buy 10 shares', {}, { timeout: 5000 })).toBeInTheDocument()
      expect(todo.getByText(/sized until 31 Dec 2099/)).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  }, 30_000)

  it('says a fresh Groww sync brings the sizes back during the review', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, groww_waiting: 'stale_groww_sync', window_ends: '2026-12-30' }))
    renderApp('/trend-calm')
    expect(await screen.findByText(/A fresh sync brings them back during this review, until 30 Dec 2026/)).toBeInTheDocument()
  })

  it('names a review waiting for prices instead of a date that has passed', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, in_window: false, review_date: '2026-06-01', next_review: '2026-12-01', waiting: { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-11-30' }, left: [] }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/The review that trades on 1 Dec 2026 is waiting for the closes of 30 Nov 2026/)).toBeInTheDocument()
    expect(todo.queryByText(/Start then/)).not.toBeInTheDocument()
  })

  it('shows one header line for an open review waiting for its trade session', async () => {
    stub(page({ review: { ...page().review, open: true, trade_date: '2026-12-01', signal_date: '2026-11-30' }, waiting: { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-12-01' } }))
    renderApp('/trend-calm')
    expect(await screen.findByText(/The review of 1 Dec 2026 is open/)).toHaveTextContent('its entry prices fill in once the prices of 1 Dec 2026 are stored')
    expect(screen.queryByText(/is waiting for the closes of/)).not.toBeInTheDocument()
  })

  it('says a stock leaves at a review still to trade', async () => {
    stub(page({ review: { ...page().review, open: true, trade_date: '2099-12-01', signal_date: '2099-11-30' } }))
    renderApp('/trend-calm')
    const members = within(await screen.findByRole('region', { name: 'The 20' }))
    expect(members.getByText(/Leaves at this review:/)).toBeInTheDocument()
    expect(members.queryByText(/Left at this review:/)).not.toBeInTheDocument()
  })

  it('says a stale price is waiting and sizes nothing for it', async () => {
    stub(page(), advice({ buys: [buy('Multi Commodity', 'trend', { sizing: 'stale_price', shares: null, amount: null, charges: null, price: { close: '700', close_date: '2026-11-20' } })] }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText('Price waiting: the last close is from 20 Nov 2026')).toBeInTheDocument()
  })
})

describe('Trend & Calm, round 2', () => {
  it('words a leaver of a review still to trade as leaving on that date, with no sell line', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, in_window: false, upcoming_trade: '2026-12-01', left: [{ ...advice().left[0]!, pending: true }] }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/Leaves the list on 1 Dec 2026/)).toBeInTheDocument()
    expect(todo.queryByText('If you bought it for this rule, sell all of it.')).not.toBeInTheDocument()
  })

  it('does not say he holds none from a stale sync', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, groww_waiting: 'stale_groww_sync', left: [{ ...advice().left[0]!, quantity: null }] }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/A fresh sync brings them back during this review/)).toBeInTheDocument()
    expect(todo.queryByText('You hold none.')).not.toBeInTheDocument()
  })

  it('names the coming review outside the window before any Groww state', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, in_window: false, groww_waiting: 'stale_groww_sync', next_review: '2026-12-01', left: [] }))
    renderApp('/trend-calm')
    expect(await screen.findByText('The next review is on 1 Dec 2026. Start then.')).toBeInTheDocument()
    expect(screen.queryByText(/Groww last synced/)).not.toBeInTheDocument()
  })

  it('says why a member past rank 20 is kept', async () => {
    stub(page(), advice({ buys: [buy('Multi Commodity', 'trend', { reason: { signal_date: '2026-11-30', kept_to: 40, trend_rank: 33, calm_rank: 60, r12_pct: '12.0', universe_size: 100 } })] }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/kept: under a year old and above its entry price, so it stays to 40th/, {}, { timeout: 5000 })).toBeInTheDocument()
  })

  it('puts three short warnings beside the return and the worst fall, and labels each record table by its heading', async () => {
    stub(page())
    renderApp('/trend-calm')
    const record = within(await screen.findByRole('region', { name: 'How the rule has done' }))
    const warnings = within(record.getByRole('list', { name: 'Read with these' }))
    expect(warnings.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      "Only today's Nifty 500 stocks: companies that collapsed are missing.",
      'Prices cleaned by rule before use.',
      'No live record: this is a replay.',
    ])
    const table = record.getByRole('table', { name: 'The same rule reviewed in other months' })
    expect(table.querySelector('caption')).toBeNull()
  })

  it('falls back to plain words for an unknown Groww state', () => {
    expect(growwWaiting('something_new')).toBe('Groww has not synced your whole book since the previous session, so nothing is sized.')
  })

  it('hides the sizes and reads again when their last day passes with the tab left open', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const today = istDateOf(Date.now())
      const seen = stub(page(), advice({ sizes_until: today }))
      renderApp('/trend-calm')
      const todo = within(await screen.findByRole('region', { name: 'What to do' }))
      expect(await todo.findByText('Buy 10 shares')).toBeInTheDocument()

      vi.setSystemTime(Date.now() + 24 * 60 * 60 * 1000)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000)
      })

      await waitFor(() => expect(todo.queryByText('Buy 10 shares')).not.toBeInTheDocument())
      await waitFor(() => expect(seen.budgets.length).toBe(2))
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('Trend & Calm', () => {
  it('says when the list was first published, which review waits, and a changed rule version', async () => {
    stub(
      page({
        first_published: { published_on: '2026-11-26', review_date: '2026-06-01' },
        waiting: { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-11-30' },
        restated: true,
        rule_version: 2,
      }),
    )
    renderApp('/trend-calm')
    expect(await screen.findByText('This list was first published here on 26 Nov 2026, from the review of 1 Jun 2026.')).toBeInTheDocument()
    expect(screen.getByText(/The review that trades on 1 Dec 2026 is waiting for the closes of 30 Nov 2026/)).toBeInTheDocument()
    expect(screen.getByText(/published under rule version 1, and the rule is now version 2/)).toBeInTheDocument()
  })

  it('sizes nothing while Groww has not synced, and says so', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, groww_waiting: 'no_groww_sync', holdings_as_of: null, groww_synced_at: null, held: [], buys: [buy('Multi Commodity', 'trend', { sizing: 'not_sized', shares: null, amount: null, charges: null })], left: [{ ...advice().left[0]!, quantity: null }] }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/Groww has not synced yet, so nothing is sized/)).toBeInTheDocument()
    expect(todo.queryByText(/^Buy /)).not.toBeInTheDocument()
    expect(todo.queryByText('You hold none.')).not.toBeInTheDocument()
  })

  it('names an open review still to trade instead of the one after it', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, upcoming_trade: '2026-12-01', next_review: '2027-06-01', buys: [], held: [], left: [] }))
    renderApp('/trend-calm')
    expect(await screen.findByText('The review that trades on 1 Dec 2026 is out. Start on that day.')).toBeInTheDocument()
    expect(screen.queryByText(/1 Jun 2027/)).not.toBeInTheDocument()
  })

  it('hides sizes once their last day has passed', async () => {
    stub(page(), advice({ sizes_until: '2020-01-01' }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/These sizes were for the days to 1 Jan 2020/)).toBeInTheDocument()
    expect(todo.queryByText('Buy 10 shares')).not.toBeInTheDocument()
  })

  it('hides sizes after a failed refresh and asks again when the tab is back in focus', async () => {
    let calls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/trendcalm') return json(page())
        if (url.pathname === '/api/trendcalm/advice') {
          calls += 1
          return calls === 1 ? json(advice()) : json({ detail: 'down' }, 500)
        }
        return json({})
      }),
    )
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText('Buy 10 shares')).toBeInTheDocument()

    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })

    await waitFor(() => expect(calls).toBe(2))
    await waitFor(() => expect(todo.queryByText('Buy 10 shares')).not.toBeInTheDocument())
    focusManager.setFocused(undefined)
  })

  it('counts his shares in words', async () => {
    stub(page(), advice({ held: [{ ...advice().held[0]!, quantity: '1250' }] }))
    renderApp('/trend-calm')
    expect(await screen.findByText('You hold 1,250 shares.')).toBeInTheDocument()
  })

  it('says so when no run is stored', async () => {
    stub(json({ detail: 'The Trend and Calm job has not stored a run yet.' }, 404))
    renderApp('/trend-calm')
    expect(await screen.findByText('No run of the rule yet')).toBeInTheDocument()
  })

  it('heads the page with the rule, the latest and the next review', async () => {
    stub(page({ review: { ...page().review, open: true, trade_date: '2026-12-01', signal_date: '2026-11-30' }, restated: true }))
    renderApp('/trend-calm')
    expect(await screen.findByText(/Twice a year the rule looks\. It holds Trend and Calm\./)).toBeInTheDocument()
    expect(screen.getByText(/Next review:/)).toHaveTextContent('Latest review: 1 Dec 2026 · Next review: 1 Dec 2026')
    expect(screen.getByText(/The review of 1 Dec 2026 is open/)).toBeInTheDocument()
    expect(screen.getByText(/The fresh replay's list differs from the published one/)).toBeInTheDocument()
  })

  it('in the thirty days lists the leaver, then the buys, then what he holds', async () => {
    const seen = stub(page())
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    await todo.findByText('Left the list')
    const titles = todo.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)
    expect(titles).toEqual(['Left the list', 'Buy', 'Already held'])
    expect(todo.getByText('Buy 10 shares')).toBeInTheDocument()
    expect(todo.getByText(/about ₹7,000 at ₹700, the close of 23 Nov 2026/)).toBeInTheDocument()
    expect(todo.getByText(/3rd strongest trend of 100/)).toHaveTextContent('12 months to 30 Nov 2026: Up ▲+62.0% (3rd strongest trend of 100)')
    expect(todo.getByText('One share costs more than a slot')).toBeInTheDocument()
    expect(todo.getAllByText('Among the 10 calmest of 100 for a year')).toHaveLength(2)
    expect(todo.getByText('You hold 4 shares.')).toBeInTheDocument()
    expect(todo.getByText('If you bought it for this rule, sell all of it.')).toBeInTheDocument()
    expect(todo.getByText(/taxed at 20%/)).toBeInTheDocument()
    expect(todo.getByText('Fund picks still lists it, at rank 12.')).toBeInTheDocument()
    expect(todo.getByText(/It fell to 27th in Calm, and stays only at 20th or better\./)).toBeInTheDocument()
    expect(todo.getByText(/does not yet track which shares you buy for this rule/)).toBeInTheDocument()
    expect(seen.budgets).toEqual(['150000'])
  })

  it('outside the thirty days sizes nothing and says when to start', async () => {
    stub(page(), advice({ sizing: false, buys: [buy('Multi Commodity', 'trend', { sizing: 'not_sized', shares: null, amount: null, charges: null })], left: [] }))
    renderApp('/trend-calm')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText('The next review is on 1 Jun 2027. Start then.')).toBeInTheDocument()
    expect(todo.queryByText(/^Buy /)).not.toBeInTheDocument()
    expect(todo.getByRole('heading', { name: 'The 20 for now' })).toBeInTheDocument()
  })

  it('keeps the amount in this browser and asks again with a new one', async () => {
    const user = userEvent.setup()
    localStorage.setItem('alphapulse.trendcalm.budget', '300000')
    const seen = stub(page())
    renderApp('/trend-calm')
    const field = await screen.findByLabelText('Rupees for this rule')
    expect(field).toHaveValue('300000')
    await user.clear(field)
    await user.type(field, '0')
    expect(screen.getByRole('alert')).toHaveTextContent('Enter rupees above 0')
    expect(screen.getByRole('button', { name: 'Use this amount' })).toBeDisabled()
    await user.clear(field)
    await user.type(field, '90000')
    await user.click(screen.getByRole('button', { name: 'Use this amount' }))
    await waitFor(() => expect(seen.budgets).toEqual(['300000', '90000']))
    expect(localStorage.getItem('alphapulse.trendcalm.budget')).toBe('90000')
  })

  it('while the portfolio is locked shows the unlock form and asks for no advice', async () => {
    const seen = stub(page(), advice(), { portfolio_lock_set: true })
    renderApp('/trend-calm')
    expect(await screen.findByLabelText('Portfolio password')).toBeInTheDocument()
    expect(screen.queryByLabelText('Rupees for this rule')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'What to do' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'The 20' })).toBeInTheDocument()
    expect(seen.budgets).toEqual([])
  })

  it('shows the 20, the record beside the Nifty 50 with its worst fall, and every caveat', async () => {
    stub(page())
    renderApp('/trend-calm')
    const members = within(await screen.findByRole('region', { name: 'The 20' }))
    expect(members.getByRole('table', { name: "The rule's 20 stocks" })).toBeInTheDocument()
    expect(members.getByText('Multi Commodity')).toBeInTheDocument()
    expect(members.getByText(/Joined at this review:/).parentElement).toHaveTextContent('Vedanta (Trend)')
    expect(members.getByText(/Left at this review:/).parentElement).toHaveTextContent('Maruti Suzuki (Calm)')
    expect(members.getByLabelText('The 20 by sector')).toHaveTextContent('Capital markets 1IT 1')

    const record = within(screen.getByRole('region', { name: 'How the rule has done' }))
    expect(record.getAllByText(/^Worst fall .63\.0%$/)).toHaveLength(1)
    expect(record.getByText(/fall from its peak/)).toHaveTextContent('A 63% fall from its peak at the worst: ₹1,50,000 at the peak would have become about ₹55,600.')
    expect(record.getByRole('heading', { name: 'Each calendar year: ahead of the Nifty 50 in 13 of 2' })).toBeInTheDocument()
    expect(record.getByRole('heading', { name: 'The same rule reviewed in other months' })).toBeInTheDocument()
    expect(record.getByText(/The line is the book's marked value/)).toBeInTheDocument()
    const firstYear = record.getAllByRole('row').find((row) => row.textContent?.startsWith('Year: 2025'))
    expect(firstYear).toBeDefined()
    expect(record.getByText('May and November (this rule)')).toBeInTheDocument()
    expect(record.getByText('The rule has no live record. Every figure here is a replay.')).toBeInTheDocument()
    expect(record.getByText(/momentum and low-volatility indices/)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'The exact rule' })).toHaveTextContent('Signal at the last session of May and November')
  })
})
