import { act, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FundBacktestMonth, FundSelectionResult } from '../api/backtesting'
import { TODAY } from '../api/today'
import { renderApp } from '../test/renderApp'
import { fundConviction, fundPicks } from '../test/picks'
import { day, sell, today } from '../test/today'
import { midcapPage, page } from '../test/trendcalm'
import { fundRecord, testedMonths } from './strategySentences'

const selection = (return_pct: string | null): FundSelectionResult => ({
  names: 25,
  priced: 25,
  return_pct,
  reason: return_pct === null ? 'Missing a close.' : null,
  imported_at: '2026-06-02T09:15:00+05:30',
  schemes_read: 98,
  schemes_expected: 100,
})

function month(name: string, picks: string | null, conviction: string | null, nifty: string | null): FundBacktestMonth {
  return { month: name, start: null, end: null, window_reason: null, nifty_pct: nifty, picks: selection(picks), conviction: selection(conviction) }
}

// April has only a Bought more file: it counts towards that list's stored months and not Fund picks'.
const MONTHS = [
  month('2026-01', '2.00', '-3.00', '1.00'),
  month('2026-02', '-1.00', '1.50', '0.50'),
  month('2026-03', null, '0.00', '0.25'),
  { ...month('2026-04', null, '0.10', null), picks: { ...selection(null), imported_at: null } },
]

const RUN = {
  run: { id: 7, taken_at: '2026-12-01T09:00:00+05:30' },
  sectors: [
    { sector_code: 'IT', sector_name: 'Information Technology', composite: '0.40', stage: { value: 'fading' } },
    { sector_code: 'BANK', sector_name: 'Banks', composite: null, stage: { value: null } },
    { sector_code: 'AUTO', sector_name: 'Automobiles', composite: '1.25', stage: { value: 'underway' } },
  ],
}

const BACKTEST = {
  taken_at: '2026-12-01T09:00:00+05:30',
  first_month: '2005-01-31',
  last_month: '2026-10-30',
  summary: [{ months: 3, overall: { months: 240, hits: 150, hit_rate: '62.50', mean_spread: '1.20', median_spread: '1.00', mean_top_less_nifty: '0.50' }, by_year: [] }],
}

function stub({ unlocked = true, trendStatus = 200, todays = today(), todayStatus = () => 200 }: { unlocked?: boolean; trendStatus?: number; todays?: ReturnType<typeof today>; todayStatus?: () => number } = {}) {
  const requests: string[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    requests.push(`${url.pathname}${url.search}`)
    const json = (body: unknown, status = 200) => Response.json(body, { status })
    switch (url.pathname) {
      case '/api/auth/state':
        return json({ authenticated: true, password_set: true, portfolio_lock_set: true, portfolio_unlocked: unlocked, unlocked_until: null })
      case '/api/trendcalm':
        if (trendStatus !== 200) return json({ detail: 'No run of Trend 20 is stored yet.' }, trendStatus)
        return json(url.searchParams.get('rule') === 'midcap20' ? midcapPage() : page())
      case '/api/picks':
        return json(fundPicks())
      case '/api/picks/conviction':
        return json(fundConviction())
      case '/api/backtesting/funds':
        return json({ months: MONTHS, caveats: ['Disclosures are read a month late.'] })
      case '/api/today':
        if (todayStatus() !== 200) return json({ detail: 'No.' }, todayStatus())
        return json(todays)
      case '/api/sectors/runs':
        return json({ runs: [{ id: 7 }, { id: 6 }] })
      case '/api/sectors/runs/7':
        return json(RUN)
      case '/api/sectors/backtest':
        return json({ backtest: BACKTEST })
      default:
        throw new Error(`Unexpected read: ${url.pathname}`)
    }
  })
  return requests
}

function section(name: string) {
  return within(screen.getByRole('region', { name }))
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-23T05:00:00Z'))
})

afterEach(() => {
  vi.useRealTimers()
})

describe('fund record', () => {
  it('counts only months with a return for the list and the index, and averages the lead', () => {
    const tested = testedMonths(MONTHS, (m) => m.picks)
    expect(tested.map((m) => m.month)).toEqual(['2026-01', '2026-02'])
    expect(fundRecord(tested)).toMatchObject({ tested: 2, ahead: 1, meanLead: '-0.25', best: { month: '2026-01' }, worst: { month: '2026-02' } })
    expect(fundRecord([])).toBeNull()
  })
})

describe('Strategies', () => {
  it('opens on Trend 20 with its 20 and its stored record, and links to the full page', async () => {
    const requests = stub()
    renderApp('/strategies')
    expect(screen.getByRole('heading', { level: 1, name: 'Trend 20' })).toBeInTheDocument()
    const live = section('Live signals')
    expect(await live.findByText('Multi Commodity')).toBeInTheDocument()
    expect(live.getByText(/In at this review:/).parentElement).toHaveTextContent('Vedanta')
    expect(live.getByText(/Out at this review:/).parentElement).toHaveTextContent('Maruti Suzuki')
    const backtest = section('Backtest results')
    expect(backtest.getByText('Rule, after charges and tax').parentElement).toHaveTextContent('+14.51%')
    expect(backtest.getByText(/finished ahead of the Nifty 50 in 13 of/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open the full Trend 20 page' })).toHaveAttribute('href', '/trend-20')
    expect(requests.filter((r) => r.startsWith('/api/trendcalm'))).toEqual(['/api/trendcalm?rule=trend20'])
  })

  it('reads Midcap Trend 20 by its own key', async () => {
    const requests = stub()
    renderApp('/strategies/midcap-trend-20')
    await section('Live signals').findAllByRole('row')
    expect(requests.filter((r) => r.startsWith('/api/trendcalm'))).toEqual(['/api/trendcalm?rule=midcap20'])
    expect(screen.getByRole('link', { name: 'Open the full Midcap Trend 20 page' })).toHaveAttribute('href', '/midcap-trend-20')
  })

  it('says when no run of the rule is stored', async () => {
    stub({ trendStatus: 404 })
    renderApp('/strategies')
    expect(await section('Live signals').findByText('No Trend 20 run yet')).toBeInTheDocument()
    expect(section('Backtest results').getByText('No run of Trend 20 is stored yet.')).toBeInTheDocument()
  })

  it('shows the fund list and its monthly tests against the Nifty 50', async () => {
    stub()
    renderApp('/strategies/fund-picks')
    const live = section('Live signals')
    expect(await live.findByText('ICICI Bank')).toBeInTheDocument()
    expect(live.getByText(/New this month:/).parentElement).toHaveTextContent('Reliance Industries')
    const backtest = section('Backtest results')
    expect(await backtest.findByText('1 of 2')).toBeInTheDocument()
    expect(backtest.getByText('Mean lead a month').parentElement).toHaveTextContent('−0.25 pp')
    expect(backtest.getByText(/beat the Nifty 50 in 1 of the 2 months with a return for both, out of 3 disclosure months stored/)).toBeInTheDocument()
    expect(backtest.getByText('Worst disclosure month against the Nifty 50').parentElement).toHaveTextContent('February 2026')
    expect(backtest.getByText('Disclosures are read a month late.')).toBeInTheDocument()
  })

  it('tests Bought more on its own column and reads the newest month', async () => {
    const requests = stub()
    renderApp('/strategies/bought-more')
    expect(await section('Live signals').findByText('Bharti Airtel Limited')).toBeInTheDocument()
    expect(await section('Backtest results').findByText('1 of 3')).toBeInTheDocument()
    expect(section('Backtest results').getByText(/out of 4 disclosure months stored/)).toBeInTheDocument()
    expect(requests).toContain('/api/picks/conviction')
  })

  it('keeps the daily calls behind the portfolio lock and reads nothing of the book while locked', async () => {
    const requests = stub({ unlocked: false })
    renderApp('/strategies/daily-calls')
    expect(await screen.findByRole('heading', { level: 1, name: 'Daily calls' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Live signals' })).not.toBeInTheDocument()
    expect(requests).not.toContain('/api/today')
  })

  it('shows today’s orders and the offline backtest once unlocked', async () => {
    stub({ todays: today({ day: day({ calls: day().calls.filter((c) => c.verb !== 'buy') }) }) })
    renderApp('/strategies/daily-calls')
    const live = within(await screen.findByRole('region', { name: 'Live signals' }))
    expect(await live.findByText('Today, Wed 23 Dec 2026: 2 sells')).toBeInTheDocument()
    expect(live.getAllByRole('row').map((row) => row.textContent)).toEqual(expect.arrayContaining([expect.stringMatching(/^SELLStock: RELIANCE/), expect.stringMatching(/^SELLStock: TMPV/)]))
    const backtest = section('Backtest results')
    expect(backtest.getByText('Daily calls, after costs and tax').parentElement).toHaveTextContent('+27.9% a year')
    expect(backtest.getByText('The rule of 23 Dec 2026, same backtest').parentElement).toHaveTextContent('+21.9% a year')
    expect(backtest.getByText('Offline backtest')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open Today' })).toHaveAttribute('href', '/')
  })

  it('marks an order Groww shows done, and says when the calls are not today’s', async () => {
    const done = sell({ progress: { state: 'done', filled: 49, left: 0 } })
    stub({ todays: today({ waiting: 'groww_not_today', day: day({ trade_date: '2026-12-22', calls: [done] }) }) })
    renderApp('/strategies/daily-calls')
    const live = within(await screen.findByRole('region', { name: 'Live signals' }))
    expect(await live.findByRole('note')).toHaveTextContent(/These are the calls of Tue 22 Dec 2026\.$/)
    expect(live.getByRole('table', { name: 'Orders of Tue 22 Dec 2026' })).toBeInTheDocument()
    expect(live.getByText('Groww shows it done')).toBeInTheDocument()
  })

  it('keeps the last calls under a failed refresh, and drops them when the portfolio locks', async () => {
    let status = 200
    stub({ todayStatus: () => status })
    const { queryClient, router } = renderApp('/strategies/daily-calls')
    const live = within(await screen.findByRole('region', { name: 'Live signals' }))
    expect(await live.findByRole('table', { name: 'Do today' })).toBeInTheDocument()

    status = 500
    await act(() => queryClient.refetchQueries({ queryKey: TODAY }))
    expect(await live.findByRole('alert')).toHaveTextContent('HTTP 500')
    expect(live.getByRole('table', { name: /^Orders of/ })).toBeInTheDocument()

    status = 423
    await act(() => queryClient.refetchQueries({ queryKey: TODAY }))
    await waitFor(() => expect(live.getByRole('alert')).toHaveTextContent('HTTP 423'))
    expect(live.queryByRole('table')).not.toBeInTheDocument()

    // A later failure must not bring the cached orders back; only a good read does.
    status = 500
    await act(() => queryClient.refetchQueries({ queryKey: TODAY }))
    await waitFor(() => expect(live.getByRole('alert')).toHaveTextContent('HTTP 500'))
    expect(live.queryByRole('table')).not.toBeInTheDocument()

    // Nor does leaving the tab and coming back.
    await act(() => router.navigate('/strategies'))
    await act(() => router.navigate('/strategies/daily-calls'))
    const again = within(await screen.findByRole('region', { name: 'Live signals' }))
    expect(again.queryByRole('table')).not.toBeInTheDocument()

    status = 200
    await act(() => queryClient.refetchQueries({ queryKey: TODAY }))
    expect(await again.findByRole('table', { name: 'Do today' })).toBeInTheDocument()

    // A cache entry made after the old one was evicted starts its count again, and still shows.
    status = 423
    await act(() => queryClient.refetchQueries({ queryKey: TODAY }))
    await waitFor(() => expect(again.queryByRole('table')).not.toBeInTheDocument())
    status = 200
    await act(() => router.navigate('/strategies'))
    act(() => queryClient.removeQueries({ queryKey: TODAY }))
    await act(() => router.navigate('/strategies/daily-calls'))
    const fresh = within(await screen.findByRole('region', { name: 'Live signals' }))
    expect(await fresh.findByRole('table', { name: 'Do today' })).toBeInTheDocument()
  })

  it('ranks sectors by the latest run, unscored last, beside the sector backtest', async () => {
    stub()
    renderApp('/strategies/sector-model')
    const live = section('Live signals')
    await live.findByText('Automobiles')
    const names = live.getAllByRole('row').slice(1).map((row) => row.querySelector('td')?.textContent)
    expect(names).toEqual(['Automobiles', 'Information Technology', 'Banks'])
    const backtest = section('Backtest results')
    expect(await backtest.findByText('62.50% of months')).toBeInTheDocument()
    expect(backtest.getByText('62.50% of months').parentElement).toHaveTextContent(/Mean spread.*\+1\.20 pp over 240 months/)
  })
})
