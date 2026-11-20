import { QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createQueryClient } from '../api/queryClient'
import type { Backtest, BacktestWindow } from '../api/sectors'
import { SectorBacktestCard } from './SectorBacktestCard'

function tested(months: number, end: string, spread: string, cumulative: string): BacktestWindow {
  return {
    months,
    end,
    sectors: 6,
    third: 2,
    top: [
      { code: 'banks', name: 'Banks' },
      { code: 'it', name: 'Information technology' },
    ],
    bottom: [
      { code: 'fmcg', name: 'FMCG' },
      { code: 'realty', name: 'Realty' },
    ],
    top_return: '4.0000',
    bottom_return: '1.5000',
    spread,
    nifty_return: '3.0000',
    top_less_nifty: '1.0000',
    cumulative_spread: cumulative,
  }
}

function untested(months: number, end: string): BacktestWindow {
  return {
    ...tested(months, end, '0', '0'),
    sectors: 4,
    third: 0,
    top: [],
    bottom: [],
    top_return: null,
    bottom_return: null,
    spread: null,
    nifty_return: null,
    top_less_nifty: null,
    cumulative_spread: null,
  }
}

const BACKTEST: Backtest = {
  id: 2,
  taken_at: '2026-11-20T18:31:25.597844+05:30',
  by_schedule: false,
  method: 'sector-backtest/1',
  scoring_method: 'sector-z/1',
  factors: [
    { factor: 'earnings_momentum', name: 'Earnings momentum', weight: '1.00' },
    { factor: 'relative_strength', name: 'Relative strength', weight: '1.50' },
  ],
  unweighed: [{ factor: 'valuation', name: 'Valuation', weight: '0.00' }],
  reader_methods: ['annual/1'],
  thirds: 'Sectors with a composite and a return, ranked by composite, ties in funnel order.',
  first_month: '2024-01-31',
  last_month: '2024-04-30',
  cap_list_period_end: '2026-06-30',
  members: 500,
  members_with_units: 499,
  summary: [
    {
      months: 3,
      overall: {
        months: 3,
        hits: 2,
        hit_rate: '66.67',
        mean_spread: '-0.1667',
        median_spread: '1.0000',
        mean_top_less_nifty: '1.0000',
      },
      by_year: [
        {
          year: 2024,
          months: 3,
          hits: 2,
          hit_rate: '66.67',
          mean_spread: '-0.1667',
          median_spread: '1.0000',
          mean_top_less_nifty: '1.0000',
        },
      ],
    },
    {
      months: 6,
      overall: {
        months: 3,
        hits: 2,
        hit_rate: '66.67',
        mean_spread: '0.7667',
        median_spread: '0.5000',
        mean_top_less_nifty: '1.0000',
      },
      by_year: [
        {
          year: 2023,
          months: 1,
          hits: 0,
          hit_rate: '0.00',
          mean_spread: '-9.5000',
          median_spread: '-9.5000',
          mean_top_less_nifty: '-2.0000',
        },
        {
          year: 2024,
          months: 3,
          hits: 2,
          hit_rate: '66.67',
          mean_spread: '0.7667',
          median_spread: '0.5000',
          mean_top_less_nifty: '1.0000',
        },
      ],
    },
  ],
  months: [
    {
      month_end: '2024-01-31',
      factors: ['relative_strength'],
      windows: [tested(3, '2024-04-30', '2.5000', '2.5000'), tested(6, '2024-07-31', '-1.2000', '-1.2000')],
    },
    {
      month_end: '2024-02-29',
      factors: ['relative_strength'],
      windows: [untested(3, '2024-05-31'), tested(6, '2024-08-30', '3.0000', '1.8000')],
    },
    {
      month_end: '2024-03-28',
      factors: ['earnings_momentum', 'relative_strength'],
      windows: [tested(3, '2024-06-28', '-4.0000', '-1.5000'), tested(6, '2024-09-30', '0.5000', '2.3000')],
    },
    {
      month_end: '2024-04-30',
      factors: ['earnings_momentum', 'relative_strength'],
      windows: [tested(3, '2024-07-31', '1.0000', '-0.5000')],
    },
  ],
}

let resize: ((width: number) => void) | undefined

class FakeResizeObserver {
  private readonly callback: ResizeObserverCallback
  constructor(callback: ResizeObserverCallback) {
    this.callback = callback
  }
  observe() {
    resize = (width) =>
      this.callback([{ contentRect: { width } } as ResizeObserverEntry], this as unknown as ResizeObserver)
  }
  disconnect() {}
}

afterEach(() => {
  resize = undefined
})

function serve(response: () => Response) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) =>
      new URL(request.url).pathname === '/api/sectors/backtest' ? response() : new Response('not found', { status: 404 }),
    ),
  )
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

async function renderCard(backtest: Backtest | null = BACKTEST) {
  serve(() => json({ backtest }))
  render(
    <QueryClientProvider client={createQueryClient()}>
      <SectorBacktestCard />
    </QueryClientProvider>,
  )
  return backtest ? screen.findByText(/^Backtest of /) : screen.findByText('No backtest yet')
}

async function chart() {
  await renderCard()
  return screen.getByRole('img', { name: /^Top third less bottom third over/ })
}

function hiddenRows(): string[][] {
  const table = screen.getByRole('table', { name: /^Spread and running total by month/ })
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) => [...row.querySelectorAll('th, td')].map((cell) => cell.textContent ?? ''))
}

describe('Backtest card', () => {
  it('summarises each horizon and says why the hit rate overstates the evidence', async () => {
    await renderCard()

    const three = screen.getByRole('heading', { name: 'Over 3 months' }).parentElement!
    expect(three).toHaveTextContent('Months tested3')
    expect(three).toHaveTextContent('Hit rate66.67%2 of 3 months')
    expect(three).toHaveTextContent('Mean spreadDown ▼−0.17 pp')
    expect(three).toHaveTextContent('Median spreadUp ▲+1.00 pp')
    expect(three).toHaveTextContent('Mean top third less Nifty 500Up ▲+1.00 pp')
    const six = screen.getByRole('heading', { name: 'Over 6 months' }).parentElement!
    expect(six).toHaveTextContent('Mean spreadUp ▲+0.77 pp')

    const summary = screen.getByRole('region', { name: 'Summary' })
    expect(summary).toHaveTextContent(
      'a 3-month window shares 2 months with the next and a 6-month window shares 5 months with the next',
    )
    expect(summary).toHaveTextContent('so the hit rate overstates the evidence. No t-statistic is given')
  })

  it('draws the 3-month spreads as bars by sign and the running total as a line', async () => {
    const drawing = await chart()

    expect(drawing).toHaveAccessibleName(
      'Top third less bottom third over 3 months, by the month the window starts, from Jan 2024 to Apr 2024: 3 months tested, 2 above 0 and 1 below. The running total ends at −0.50 pp.',
    )
    expect(drawing.querySelectorAll('rect[data-sign="up"]')).toHaveLength(2)
    expect(drawing.querySelectorAll('rect[data-sign="down"]')).toHaveLength(1)
    expect(drawing.querySelector('path')?.getAttribute('d')).toMatch(/^M[\d.]+,[\d.]+(L[\d.]+,[\d.]+){2}$/)
    expect(hiddenRows()).toEqual([
      ['Jan 2024', '30 Apr 2024', '+2.50 pp', '+2.50 pp'],
      ['Feb 2024', '31 May 2024', 'Not tested', '–'],
      ['Mar 2024', '28 Jun 2024', '−4.00 pp', '−1.50 pp'],
      ['Apr 2024', '31 Jul 2024', '+1.00 pp', '−0.50 pp'],
    ])
  })

  it('switches the chart and the by-year table to 6 months from the keyboard', async () => {
    const user = userEvent.setup()
    await renderCard()

    const three = screen.getByRole('radio', { name: '3 months' })
    expect(three).toBeChecked()
    three.focus()
    await user.keyboard('{ArrowRight}')

    expect(screen.getByRole('radio', { name: '6 months' })).toBeChecked()
    const drawing = screen.getByRole('img', { name: /over 6 months/ })
    expect(drawing.querySelectorAll('rect[data-sign="up"]')).toHaveLength(2)
    expect(drawing.querySelectorAll('rect[data-sign="down"]')).toHaveLength(1)
    expect(hiddenRows()).toEqual([
      ['Jan 2024', '31 Jul 2024', '−1.20 pp', '−1.20 pp'],
      ['Feb 2024', '30 Aug 2024', '+3.00 pp', '+1.80 pp'],
      ['Mar 2024', '30 Sep 2024', '+0.50 pp', '+2.30 pp'],
    ])
    const years = within(screen.getByRole('table', { name: 'By year, 6-month windows' })).getAllByRole('row')
    expect(years).toHaveLength(3)
    expect(years[1]).toHaveTextContent('2023Down ▼−9.50 pp0.00%Down ▼−2.00 pp10')
  })

  it('reads a month from the keyboard, with its thirds and the Nifty 500', async () => {
    const user = userEvent.setup()
    const drawing = await chart()
    const readout = screen.getByRole('status')
    expect(readout).toHaveTextContent('to read a month')

    act(() => drawing.focus())
    await user.keyboard('{Home}')

    expect(readout).toHaveTextContent('Jan 202431 Jan 2024 to 30 Apr 2024')
    expect(readout).toHaveTextContent('SpreadUp ▲+2.50 pp')
    expect(readout).toHaveTextContent('Running total+2.50 pp')
    expect(readout).toHaveTextContent('Top less Nifty 500Up ▲+1.00 pp')
    expect(readout).toHaveTextContent('Top 2 of 6: Banks, Information technology')
    expect(readout).toHaveTextContent('Bottom 2 of 6: FMCG, Realty')

    await user.keyboard('{ArrowRight}')
    expect(readout).toHaveTextContent('Not tested: 4 sectors had a composite and a return, fewer than 5.')
  })

  it('lists each year of the selected horizon with its spread and top third less Nifty 500', async () => {
    await renderCard()

    const table = screen.getByRole('table', { name: 'By year, 3-month windows' })
    const [header, year] = within(table).getAllByRole('row')
    expect(header).toHaveTextContent('YearMean spreadHit rateTop less Nifty 500MonthsHits')
    expect(year).toHaveTextContent('2024Down ▼−0.17 pp66.67%Up ▲+1.00 pp32')
  })

  it('names the biases, the factors read and the run it is from', async () => {
    await renderCard()

    const biases = screen.getByRole('list', { name: 'What flatters it' })
    expect(biases).toHaveTextContent('today’s 500 Nifty 500 members in their current sectors')
    expect(biases).toHaveTextContent('missing from every past sector, which flatters the past')
    expect(biases).toHaveTextContent('AMFI’s market-cap list for the six months ended 30 Jun 2026')
    expect(biases).toHaveTextContent('499 of 500 members have one')
    expect(biases).toHaveTextContent('2 months after the year it covers ended. That is an assumption')
    expect(biases).toHaveTextContent('No transaction cost is taken.')
    expect(screen.getByText(/a sanity check of the sector model, not evidence of an edge\. The past/)).toBeInTheDocument()

    expect(screen.getByText(/weighed in 2 of 4 months, from Mar 2024/)).toHaveTextContent(
      'Earnings momentum, weight 1: weighed in 2 of 4 months, from Mar 2024.',
    )
    expect(screen.getByText(/weighed in every month/)).toHaveTextContent('Relative strength, weight 1.5')
    expect(screen.getByText(/so it was not/)).toHaveTextContent('Valuation weighs 0 by default, so it was not read.')
    expect(screen.getByText(/Factors 1 and 2/)).toHaveTextContent('Factor 7, foreign flows, is not built.')

    const run = screen.getByRole('region', { name: 'The run' })
    expect(run).toHaveTextContent('Taken20 Nov 2026, 18:31 IST')
    expect(run).toHaveTextContent('HowBy hand')
    expect(run).toHaveTextContent('First month31 Jan 2024')
    expect(run).toHaveTextContent('Last month30 Apr 2024')
    expect(run).toHaveTextContent('ThirdsSectors with a composite and a return, ranked by composite')
  })

  it('says how to get a backtest when none is stored', async () => {
    await renderCard(null)

    expect(await screen.findByText('No backtest yet')).toBeInTheDocument()
    expect(screen.getByText(/It runs monthly, after the month’s research run/)).toHaveTextContent(
      'To run it now: alphapulse backtest sectors.',
    )
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })

  it('shows an error when the backtest cannot be read', async () => {
    serve(() => new Response('boom', { status: 500 }))
    render(
      <QueryClientProvider client={createQueryClient()}>
        <SectorBacktestCard />
      </QueryClientProvider>,
    )

    expect(await screen.findByRole('alert')).toHaveTextContent('The backtest could not be loaded.')
  })

  it('draws inside a 320 px card, bars and labels within the measured width', async () => {
    vi.stubGlobal('ResizeObserver', FakeResizeObserver)
    const drawing = await chart()
    act(() => resize?.(246))

    expect(drawing).toHaveAttribute('width', '246')
    const right = (rect: Element) => Number(rect.getAttribute('x')) + Number(rect.getAttribute('width'))
    for (const bar of drawing.querySelectorAll('rect')) {
      expect(Number(bar.getAttribute('x'))).toBeGreaterThanOrEqual(0)
      expect(right(bar)).toBeLessThanOrEqual(246)
    }
    for (const text of drawing.querySelectorAll('text')) {
      expect(Number(text.getAttribute('x'))).toBeLessThanOrEqual(246)
    }
  })
})
