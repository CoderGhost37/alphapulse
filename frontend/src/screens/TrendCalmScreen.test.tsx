import { focusManager } from '@tanstack/react-query'
import { act, configure, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { RuleKey, TrendCalm, TrendCalmAdvice } from '../api/trendcalm'
import { istDateOf } from '../lib/format'
import { renderApp } from '../test/renderApp'
import { MEMBERS, advice, buy, midcapPage, page } from '../test/trendcalm'
import { growwWaiting, leftWhy, oilLines, trendAfter } from './trendCalmSentences'

// This screen makes two requests before it settles, so on a loaded machine its waits need
// longer than the defaults.
configure({ asyncUtilTimeout: 5000 })
vi.setConfig({ testTimeout: 30_000 })

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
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

/** Each rule's page, answered by the rule the request names, and the rule every request named. */
function stubRules(pages: Record<RuleKey, TrendCalm>, answer: TrendCalmAdvice = advice()): { pages: string[]; advices: string[] } {
  const asked: { pages: string[]; advices: string[] } = { pages: [], advices: [] }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/trendcalm') {
        const rule = url.searchParams.get('rule') as RuleKey
        asked.pages.push(rule)
        return json(pages[rule])
      }
      if (url.pathname === '/api/trendcalm/advice') {
        const body = (await request.json()) as { rule: string }
        asked.advices.push(body.rule)
        return json(answer)
      }
      if (url.pathname === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null })
      return json({})
    }),
  )
  return asked
}

const MIDCAP_POOL = { words: '101st to 300th most traded', above: '100 most traded' }
const TREND_POOL = { words: '200 most traded', above: null }
const OIL_TITLE = 'Oil against a year earlier'

describe('Midcap Trend 20', () => {
  it('opens under its own name, and each page asks for its own rule and money', async () => {
    const asked = stubRules({ trend20: page(), midcap20: midcapPage() })
    const { router } = renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByRole('heading', { level: 1, name: 'Trend 20' })).toBeInTheDocument()
    await screen.findByRole('region', { name: 'What to do' })
    await waitFor(() => expect(asked).toEqual({ pages: ['trend20'], advices: ['trend20'] }))

    // Both pages live off the sidebar since the Strategies hub, so the same app moves between them by address.
    await act(() => router.navigate('/midcap-trend-20'))

    expect(await screen.findByRole('heading', { level: 1, name: 'Midcap Trend 20' })).toBeInTheDocument()
    expect(document.title).toBe('Midcap Trend 20 · AlphaPulse')
    // A reading kept under one key for both rules would show Trend 20's page here.
    expect(await screen.findByRole('region', { name: 'The 20' })).toHaveTextContent('out of the 101st to 300th most traded.')
    await waitFor(() => expect(asked).toEqual({ pages: ['trend20', 'midcap20'], advices: ['trend20', 'midcap20'] }))
  })

  it('puts what the research found beside the rule, the members, the record and the fall', async () => {
    const found = midcapPage()
    stubRules({ trend20: page(), midcap20: found })
    renderApp('/midcap-trend-20', { readAuth: true })
    expect(await screen.findByRole('region', { name: 'The exact rule' })).toHaveTextContent(found.notes.pool!)
    expect(screen.getByRole('region', { name: 'The 20' })).toHaveTextContent(found.notes.members!)
    expect(screen.getByRole('region', { name: 'How the rule has done' })).toHaveTextContent(found.notes.record!)
    expect(screen.getByRole('region', { name: 'Your money for this rule' })).toHaveTextContent(found.notes.fall!)
  })

  it('marks a stock the other rule holds, among the 20 and in what to do', async () => {
    const both = MEMBERS[0]!.isin
    stubRules({ trend20: page({ shared: [both] }), midcap20: midcapPage({ shared: [both] }) }, advice({ shared: [both, 'INEMARUTI01'] }))
    const { unmount } = renderApp('/trend-20', { readAuth: true })
    const members = within(await screen.findByRole('region', { name: 'The 20' }))
    expect(members.getAllByText('Also in Midcap Trend 20')).toHaveLength(1)
    expect(members.getByText('Also in Midcap Trend 20').closest('tr')).toHaveTextContent('Multi Commodity')
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect((await todo.findAllByText('Also in Midcap Trend 20')).map((mark) => mark.closest('li')?.textContent?.slice(0, 13))).toEqual(['Maruti Suzuki', 'Multi Commodi'])
    unmount()

    renderApp('/midcap-trend-20', { readAuth: true })
    expect(await within(await screen.findByRole('region', { name: 'The 20' })).findAllByText('Also in Trend 20')).toHaveLength(1)
  })

  it('words a stock outside the pool by the pool its rule picks from', () => {
    expect(leftWhy({ why: 'above', rank: null, keep_rank: 50 }, MIDCAP_POOL)).toBe('It rose into the 100 most traded, above the stocks the rule picks from.')
    expect(leftWhy({ why: 'universe', rank: null, keep_rank: 50 }, MIDCAP_POOL)).toBe('It is no longer among the 101st to 300th most traded stocks the rule picks from.')
    expect(leftWhy({ why: 'universe', rank: null, keep_rank: 50 }, TREND_POOL)).toBe('It is no longer among the 200 most traded stocks the rule picks from.')
    expect(leftWhy({ why: 'rank', rank: 57, keep_rank: 50 }, MIDCAP_POOL)).toBe('It fell to 57th, and stays only at 50th or better.')
    const outside = { signal_date: '2026-11-30', kept_young: true, rank: null, r12_pct: '12.0', universe_size: 200 }
    expect(trendAfter(outside, MIDCAP_POOL)).toBe(' (no longer among the 101st to 300th most traded)')
    expect(trendAfter(outside, TREND_POOL)).toBe(' (no longer among the 200 most traded)')
  })
})

describe('The oil note', () => {
  it('says on Trend 20 how Brent in rupees stands against a year earlier, and what the research found at 1.20 or above', async () => {
    stubRules({ trend20: page(), midcap20: midcapPage() })
    renderApp('/trend-20', { readAuth: true })
    const note = within(await screen.findByRole('region', { name: OIL_TITLE }))
    expect(note.getByText('Brent in rupees, October 2026 average: 2.08 times October 2025 (FRED).')).toBeInTheDocument()
    expect(note.getByText(/^The research looked at a cap at 1\.20 or above: at such reviews Trend 20 bought only until it held 10 stocks/)).toHaveTextContent(
      "The research looked at a cap at 1.20 or above: at such reviews Trend 20 bought only until it held 10 stocks, sold nothing for it, and left the open slots in cash. In the research replay that cut the 2008 fall from about 69% to about 55%, all of it from November 2007 and May 2008. It gave no protection in 2020, and outside 2007-08 it cost about 0.6 points a year. This changes nothing in Trend 20's rule.",
    )
    expect(note.queryByRole('button')).not.toBeInTheDocument()
  })

  it('is not on the midcap page', async () => {
    stubRules({ trend20: page(), midcap20: midcapPage() })
    renderApp('/midcap-trend-20', { readAuth: true })
    await screen.findByRole('region', { name: 'The 20' })
    expect(screen.queryByRole('region', { name: OIL_TITLE })).not.toBeInTheDocument()
    expect(screen.queryByText(/Brent in rupees/)).not.toBeInTheDocument()
  })

  it('says less below 1.20, and says so when FRED has no month with its year before', async () => {
    expect(oilLines({ month: '2026-09', year_before: '2025-09', ratio: 1.1949 })).toEqual([
      'Brent in rupees, September 2026 average: 1.19 times September 2025 (FRED).',
      "The research looked at a cap at 1.20 or above. This changes nothing in Trend 20's rule.",
    ])
    expect(oilLines({ month: '2026-09', year_before: '2025-09', ratio: 1.2 })[1]).toMatch(/^The research looked at a cap at 1\.20 or above: at such reviews/)

    stubRules({ trend20: page({ oil: null }), midcap20: midcapPage() })
    renderApp('/trend-20', { readAuth: true })
    const note = await screen.findByRole('region', { name: OIL_TITLE })
    expect(note).toHaveTextContent('Oil comparison unavailable: FRED has not published both series for a month and the year before.')
    expect(note).not.toHaveTextContent('The research looked')
  })
})

describe('Trend 20, round 4', () => {
  it('keeps the sizes lead when the review waiting for prices is the one the advice is for', async () => {
    const waiting = { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-12-01' }
    stub(page({ waiting }), advice({ waiting, review_date: '2026-12-01' }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/sized until 31 Dec 2099/)).toBeInTheDocument()
    expect(todo.queryByText(/is waiting for the closes of/)).not.toBeInTheDocument()
  })

  it('says a review whose trade date has come is waiting for its prices, never to start then', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, in_window: false, next_review: '2020-06-01', buys: [], held: [], left: [] }))
    renderApp('/trend-20', { readAuth: true })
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
      renderApp('/trend-20', { readAuth: true })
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

  it('says who joins and leaves at a review still to trade', async () => {
    stub(page({ review: { ...page().review, open: true, trade_date: '2099-12-01', signal_date: '2099-11-30' } }))
    renderApp('/trend-20', { readAuth: true })
    const members = within(await screen.findByRole('region', { name: 'The 20' }))
    expect(members.getByText(/Joins at this review:/)).toBeInTheDocument()
    expect(members.getByText(/Leaves at this review:/)).toBeInTheDocument()
    expect(members.queryByText(/Joined at this review:/)).not.toBeInTheDocument()
  })
})

describe('Trend 20, round 3', () => {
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
      renderApp('/trend-20', { readAuth: true })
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
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText(/A fresh sync brings them back during this review, until 30 Dec 2026/)).toBeInTheDocument()
  })

  it('names a review waiting for prices instead of a date that has passed', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, in_window: false, review_date: '2026-06-01', next_review: '2026-12-01', waiting: { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-11-30' }, left: [] }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/The review that trades on 1 Dec 2026 is waiting for the closes of 30 Nov 2026/)).toBeInTheDocument()
    expect(todo.queryByText(/Start then/)).not.toBeInTheDocument()
  })

  it('shows one header line for an open review waiting for its trade session', async () => {
    stub(page({ review: { ...page().review, open: true, trade_date: '2026-12-01', signal_date: '2026-11-30' }, waiting: { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-12-01' } }))
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText(/The review of 1 Dec 2026 is open/)).toHaveTextContent('its entry prices fill in once the prices of 1 Dec 2026 are stored')
    expect(screen.queryByText(/is waiting for the closes of/)).not.toBeInTheDocument()
  })

  it('says a stock leaves at a review still to trade', async () => {
    stub(page({ review: { ...page().review, open: true, trade_date: '2099-12-01', signal_date: '2099-11-30' } }))
    renderApp('/trend-20', { readAuth: true })
    const members = within(await screen.findByRole('region', { name: 'The 20' }))
    expect(members.getByText(/Leaves at this review:/)).toBeInTheDocument()
    expect(members.queryByText(/Left at this review:/)).not.toBeInTheDocument()
  })

  it('says a stale price is waiting and sizes nothing for it', async () => {
    stub(page(), advice({ buys: [buy('Multi Commodity', { sizing: 'stale_price', shares: null, amount: null, charges: null, price: { close: '700', close_date: '2026-11-20' } })] }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText('Price waiting: the last close is from 20 Nov 2026')).toBeInTheDocument()
  })
})

describe('Trend 20, round 2', () => {
  it('words a leaver of a review still to trade as leaving on that date, with no sell line', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, in_window: false, upcoming_trade: '2026-12-01', left: [{ ...advice().left[0]!, pending: true }] }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/Leaves the list on 1 Dec 2026/)).toBeInTheDocument()
    expect(todo.queryByText('If you bought it for this rule, sell all of it.')).not.toBeInTheDocument()
  })

  it('does not say he holds none from a stale sync', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, groww_waiting: 'stale_groww_sync', left: [{ ...advice().left[0]!, quantity: null }] }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/A fresh sync brings them back during this review/)).toBeInTheDocument()
    expect(todo.queryByText('You hold none.')).not.toBeInTheDocument()
  })

  it('names the coming review outside the window before any Groww state', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-30T12:00:00+05:30'))
    stub(page(), advice({ sizing: false, sizes_until: null, in_window: false, groww_waiting: 'stale_groww_sync', next_review: '2026-12-01', left: [] }))
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText('The next review is on 1 Dec 2026. Start then.')).toBeInTheDocument()
    expect(screen.queryByText(/Groww last synced/)).not.toBeInTheDocument()
  })

  it('says why a young winner far down the ranks is kept', async () => {
    stub(page(), advice({ buys: [buy('Multi Commodity', { reason: { signal_date: '2026-11-30', kept_young: true, rank: 133, r12_pct: '12.0', universe_size: 200 } })] }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/133rd strongest trend of 200\); kept: it is under a year old and above its entry price, so it stays whatever its rank/, {}, { timeout: 5000 })).toBeInTheDocument()
  })

  it('puts three short warnings beside the return and the worst fall, and labels each record table by its heading', async () => {
    stub(page())
    renderApp('/trend-20', { readAuth: true })
    const record = within(await screen.findByRole('region', { name: 'How the rule has done' }))
    const warnings = within(record.getByRole('list', { name: 'Read with these' }))
    expect(warnings.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      "Only today's Nifty 500 stocks: companies that collapsed are missing, which flatters a rule like this by several points a year.",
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
      const left = advice().left[0]!
      const seen = stub(page(), advice({ sizes_until: today, left: [{ ...left, own: { sell_now: '3', waits: [], behind: '0' } }] }))
      renderApp('/trend-20', { readAuth: true })
      const todo = within(await screen.findByRole('region', { name: 'What to do' }))
      expect(await todo.findByText('Buy 10 shares')).toBeInTheDocument()
      expect(todo.getByText(/sell all of it: by your trades/)).toBeInTheDocument()

      vi.setSystemTime(Date.now() + 24 * 60 * 60 * 1000)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000)
      })

      await waitFor(() => expect(todo.queryByText('Buy 10 shares')).not.toBeInTheDocument())
      // What his own lots said was for the day it was read, so it goes with the sizes.
      expect(todo.queryByText(/sell all of it: by your trades/)).not.toBeInTheDocument()
      expect(todo.getByText(/The app cannot read your own buy dates and prices for these shares right now/)).toBeInTheDocument()
      await waitFor(() => expect(seen.budgets.length).toBe(2))
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('Trend 20', () => {
  it('says when the list was first published, which review waits, and a changed rule version', async () => {
    stub(
      page({
        first_published: { published_on: '2026-11-26', review_date: '2026-06-01' },
        waiting: { signal_date: '2026-11-30', trade_date: '2026-12-01', prices_of: '2026-11-30' },
        restated: true,
        rule_version: 3,
      }),
    )
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText('This list was first published here on 26 Nov 2026, from the review of 1 Jun 2026.')).toBeInTheDocument()
    expect(screen.getByText(/The review that trades on 1 Dec 2026 is waiting for the closes of 30 Nov 2026/)).toBeInTheDocument()
    expect(screen.getByText(/published under rule version 2, and the rule is now version 3/)).toBeInTheDocument()
  })

  it('sizes nothing while Groww has not synced, and says so', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, groww_waiting: 'no_groww_sync', holdings_as_of: null, groww_synced_at: null, held: [], buys: [buy('Multi Commodity', { sizing: 'not_sized', shares: null, amount: null, charges: null })], left: [{ ...advice().left[0]!, quantity: null }] }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/Groww has not synced yet, so nothing is sized/)).toBeInTheDocument()
    expect(todo.queryByText(/^Buy /)).not.toBeInTheDocument()
    expect(todo.queryByText('You hold none.')).not.toBeInTheDocument()
  })

  it('names an open review still to trade instead of the one after it', async () => {
    stub(page(), advice({ sizing: false, sizes_until: null, upcoming_trade: '2026-12-01', next_review: '2027-06-01', buys: [], held: [], left: [] }))
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText('The review that trades on 1 Dec 2026 is out. Start on that day.')).toBeInTheDocument()
    expect(screen.queryByText(/1 Jun 2027/)).not.toBeInTheDocument()
  })

  it('hides sizes once their last day has passed', async () => {
    stub(page(), advice({ sizes_until: '2020-01-01' }))
    renderApp('/trend-20', { readAuth: true })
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
    renderApp('/trend-20', { readAuth: true })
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
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText('You hold 1,250 shares.')).toBeInTheDocument()
  })

  it('says so when no run is stored', async () => {
    stub(json({ detail: 'The Trend 20 job has not stored a run yet.' }, 404))
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText('No run of the rule yet')).toBeInTheDocument()
  })

  it('heads the page with the rule, the latest and the next review', async () => {
    stub(page({ review: { ...page().review, open: true, trade_date: '2026-12-01', signal_date: '2026-11-30' }, restated: true }))
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText(/Twice a year the rule looks\. It holds the 20 steadiest risers\./)).toBeInTheDocument()
    expect(screen.getByText(/Next review:/)).toHaveTextContent('Latest review: 1 Dec 2026 · Next review: 1 Dec 2026')
    expect(screen.getByText(/The review of 1 Dec 2026 is open/)).toBeInTheDocument()
    expect(screen.getByText(/The fresh replay's list differs from the published one/)).toBeInTheDocument()
  })

  it('in the thirty days lists the leaver, then the buys, then what he holds', async () => {
    const seen = stub(page())
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    await todo.findByText('Left the list')
    const titles = todo.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)
    expect(titles).toEqual(['Left the list', 'Buy', 'Already held'])
    expect(todo.getByText('Buy 10 shares')).toBeInTheDocument()
    expect(todo.getByText(/about ₹7,000 at ₹700, the close of 23 Nov 2026/)).toBeInTheDocument()
    expect(todo.getByText(/3rd strongest trend of 200/)).toHaveTextContent('12 months to 30 Nov 2026: Up ▲+62.0% (3rd strongest trend of 200)')
    expect(todo.getByText('One share costs more than a slot')).toBeInTheDocument()
    expect(todo.getByText(/44th strongest trend of 200/)).toBeInTheDocument()
    expect(todo.getByText('You hold 4 shares.')).toBeInTheDocument()
    expect(todo.getByText('If you bought it for this rule, sell all of it.')).toBeInTheDocument()
    expect(todo.getByText(/taxed at 20%\. The app cannot read your own buy dates and prices for these shares right now/)).toBeInTheDocument()
    expect(todo.getByText('Fund picks still lists it, at rank 12.')).toBeInTheDocument()
    expect(todo.getByText(/It fell to 57th, and stays only at 50th or better\./)).toBeInTheDocument()
    expect(todo.getByText(/does not yet track which shares you buy for this rule/)).toBeInTheDocument()
    expect(seen.budgets).toEqual(['150000'])
  })

  it('outside the thirty days sizes nothing and says when to start', async () => {
    stub(page(), advice({ sizing: false, buys: [buy('Multi Commodity', { sizing: 'not_sized', shares: null, amount: null, charges: null })], left: [] }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText('The next review is on 1 Jun 2027. Start then.')).toBeInTheDocument()
    expect(todo.queryByText(/^Buy /)).not.toBeInTheDocument()
    expect(todo.getByRole('heading', { name: 'The 20 for now' })).toBeInTheDocument()
  })

  it('keeps the amount in this browser and asks again with a new one', async () => {
    const user = userEvent.setup()
    localStorage.setItem('alphapulse.trendcalm.budget', '300000')
    const seen = stub(page())
    renderApp('/trend-20', { readAuth: true })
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
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByLabelText('Portfolio password')).toBeInTheDocument()
    expect(screen.queryByLabelText('Rupees for this rule')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'What to do' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'The 20' })).toBeInTheDocument()
    expect(seen.budgets).toEqual([])
  })

  it('shows the 20, the record beside the Nifty 50 with its worst fall, and every caveat', async () => {
    stub(page())
    renderApp('/trend-20', { readAuth: true })
    const members = within(await screen.findByRole('region', { name: 'The 20' }))
    expect(members.getByRole('table', { name: "The rule's 20 stocks" })).toBeInTheDocument()
    expect(members.getByText('Multi Commodity')).toBeInTheDocument()
    expect(members.getByText(/Joined at this review:/).parentElement).toHaveTextContent('Joined at this review: Vedanta.')
    expect(members.getByText(/Left at this review:/).parentElement).toHaveTextContent('Left at this review: Maruti Suzuki.')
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
    expect(record.queryByText(/[Ii]ndex fund/)).not.toBeInTheDocument()
    expect(record.getByRole('columnheader', { name: 'All 200, equal parts, no costs' })).toBeInTheDocument()
    expect(members.getAllByRole('row')[1]).toHaveTextContent('Multi Commodity')
    expect(screen.getByRole('region', { name: 'The exact rule' })).toHaveTextContent('Signal at the last session of May and November')
  })

  it('reads a stock that left from his own buy dates when his trades give them', async () => {
    const left = advice().left[0]!
    stub(
      page(),
      advice({
        left: [{ ...left, quantity: '5', own: { sell_now: '2', waits: [{ quantity: '3', bought: '2026-02-03', long_term_from: '2027-02-04' }], behind: '1' } }],
      }),
    )
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/sell 2 shares now, your oldest: by your trades they are over a year old, or at or below what you paid\./)).toBeInTheDocument()
    expect(todo.getByText(/Keep the 3 shares bought on 3 Feb 2026 until 4 Feb 2027/)).toHaveTextContent('a sale before then is taxed at 20%, and from then at 12.5%')
    expect(todo.getByText(/Keep your other 1 share for now too/)).toHaveTextContent('Groww sells your oldest shares first, so they can be sold only after the shares you are keeping that were bought before them or on the same day.')
    expect(todo.queryByText('If you bought it for this rule, sell all of it.')).not.toBeInTheDocument()
    expect(todo.queryByText(/The app cannot read your own buy dates/)).not.toBeInTheDocument()
  })

  it('says to sell all of a stock that left when every lot of his is old or at a loss', async () => {
    const left = advice().left[0]!
    stub(page(), advice({ left: [{ ...left, own: { sell_now: '3', waits: [], behind: '0' } }] }))
    renderApp('/trend-20', { readAuth: true })
    const todo = within(await screen.findByRole('region', { name: 'What to do' }))
    expect(await todo.findByText(/sell all of it: by your trades every share is over a year old, or at or below what you paid\./)).toBeInTheDocument()
  })

  it('warns how far the book fell beside the money', async () => {
    stub(page())
    renderApp('/trend-20', { readAuth: true })
    expect(await screen.findByText(/In the replay this book fell by 63% at its worst, and nothing in the rule limits a fall/)).toBeInTheDocument()
  })
})
