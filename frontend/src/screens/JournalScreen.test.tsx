import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Journal, JournalEntry, JournalHorizon, JournalSummary, RunsForward } from '../api/journal'
import { renderApp } from '../test/renderApp'

function due(months: number, day: string): JournalHorizon {
  return {
    months,
    day,
    matured: false,
    end: null,
    name_return: null,
    nifty_return: null,
    sector_return: null,
    over_nifty: null,
    over_sector: null,
    notes: [],
  }
}

function matured(months: number, day: string, overrides: Partial<JournalHorizon> = {}): JournalHorizon {
  return {
    months,
    day,
    matured: true,
    end: { day, close: '1250.50000000' },
    name_return: '12.5000',
    nifty_return: '4.2500',
    sector_return: '7.0000',
    over_nifty: '8.2500',
    over_sector: '5.5000',
    notes: [],
    ...overrides,
  }
}

const THESIS = {
  why_company: 'Order book covers three years of revenue.',
  why_now: 'Capital goods is starting.',
  must_go_right: null,
  proves_wrong: 'Order inflow below revenue.',
  exit_triggers: null,
}

function entry(id: number, overrides: Partial<JournalEntry>): JournalEntry {
  return {
    id,
    isin: `INE00000${id}01`,
    symbol: `S${id}`,
    name: `Company ${id}`,
    sector_code: 'capital_goods',
    sector_name: 'Capital goods',
    decided_at: '2026-11-20T10:00:00+05:30',
    day: '2026-11-20',
    decision: 'candidate',
    bucket: 'picked',
    thesis: THESIS,
    thesis_source: 'history',
    reject_reason: null,
    run: { id: 4, taken_at: '2026-11-19T16:12:00+05:30' },
    start: { day: '2026-11-19', close: '1111.20000000' },
    sector_basis: null,
    horizons: [due(3, '2027-02-20'), due(6, '2027-05-20'), due(12, '2027-11-20')],
    ...overrides,
  }
}

function summaryRows(): JournalSummary[] {
  const rows: JournalSummary[] = []
  for (const bucket of ['picked', 'rejected', 'undecided'] as const) {
    for (const months of [3, 6, 12]) {
      const ripe = bucket === 'rejected' && months === 3
      rows.push({
        bucket,
        months,
        matured: ripe ? 2 : 0,
        measured: ripe ? 1 : 0,
        beat: ripe ? 1 : 0,
        beat_share: ripe ? '100.00' : null,
        mean_over_nifty: ripe ? '8.2500' : null,
        median_over_nifty: ripe ? '8.2500' : null,
        warning: true,
      })
    }
  }
  return rows
}

const JOURNAL: Journal = {
  horizons: [3, 6, 12],
  min_matured: 20,
  summary: summaryRows(),
  entries: [
    entry(1, {}),
    entry(2, {
      decision: 'rejected',
      bucket: 'rejected',
      day: '2025-06-03',
      decided_at: '2025-06-03T11:00:00+05:30',
      reject_reason: 'Too expensive.',
      thesis: null,
      thesis_source: 'current',
      start: { day: '2025-06-03', close: '100.00000000' },
      horizons: [
        matured(3, '2025-09-03'),
        matured(6, '2025-12-03', {
          end: null,
          name_return: null,
          over_nifty: null,
          over_sector: null,
          notes: ['No close for S2 on 3 Dec 2025 or the 7 days before.'],
        }),
        due(12, '2026-06-03'),
      ],
    }),
  ],
}

const RUNS_NONE_MATURED: RunsForward = {
  min_runs: 12,
  thirds: 'Sectors with a composite and a return, ranked by composite, ties in funnel order.',
  first_due: '2027-02-19',
  summary: [
    { months: 3, matured: 0, stats: null },
    { months: 6, matured: 0, stats: null },
  ],
  runs: [
    {
      id: 4,
      taken_at: '2026-11-19T16:12:00+05:30',
      day: '2026-11-19',
      factors: [
        { factor: 'macro_tailwind', name: 'Macro tailwind', weight: '1.00', scored: true },
        { factor: 'activity_acceleration', name: 'Activity acceleration', weight: '1.00', scored: false },
      ],
      sectors_with_composite: 23,
      windows: [
        {
          months: 3,
          day: '2027-02-19',
          matured: false,
          sectors: null,
          third: null,
          top: [],
          bottom: [],
          top_return: null,
          bottom_return: null,
          spread: null,
          nifty_return: null,
          top_less_nifty: null,
        },
        {
          months: 6,
          day: '2027-05-19',
          matured: false,
          sectors: null,
          third: null,
          top: [],
          bottom: [],
          top_return: null,
          bottom_return: null,
          spread: null,
          nifty_return: null,
          top_less_nifty: null,
        },
      ],
    },
  ],
}

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

/** The list's own items, not those nested in an opened entry. */
function entries(list: HTMLElement): HTMLElement[] {
  return Array.from(list.children) as HTMLElement[]
}

function stubApi(journal: Journal = JOURNAL, runs: RunsForward = RUNS_NONE_MATURED) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname
      if (path === '/api/journal') return json(journal)
      if (path === '/api/journal/runs') return json(runs)
      return new Response('not found', { status: 404 })
    }),
  )
}

describe('Journal', () => {
  it('summarises each group with its sample size and warns while few have matured', async () => {
    stubApi()
    renderApp('/journal')

    const rejected = within(await screen.findByRole('region', { name: 'Rejected' }))
    expect(screen.getAllByRole('note')[0]).toHaveTextContent(
      'Fewer than 20 entries have matured in a group at 3 months, 6 months, 12 months.',
    )
    const three = rejected.getByText('3 months').closest('li')!
    expect(three).toHaveTextContent('2 matured, 1 with closes · fewer than 20')
    expect(within(three).getAllByText('+8.25 pp')).toHaveLength(2)
    expect(three).toHaveTextContent('1 of 1 (100.00%)')
    const picked = within(screen.getByRole('region', { name: 'Candidate or watchlist' }))
    expect(picked.getByText('6 months').closest('li')).toHaveTextContent('0 matured · fewer than 20')
  })

  it('lists entries newest first with due dates, filters them and opens one', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/journal')

    const items = entries(await screen.findByRole('list', { name: 'Entries' }))
    expect(items.map((item) => within(item).getByText(/^Company \d$/).textContent)).toEqual(['Company 1', 'Company 2'])
    expect(items[0]).toHaveTextContent('due 20 Feb 2027')

    const filters = within(screen.getByRole('group', { name: 'Decision' }))
    expect(filters.getAllByRole('button').map((b) => b.textContent)).toEqual([
      'All 2',
      'Started research 0',
      'Candidate 1',
      'Watchlist 0',
      'Rejected 1',
    ])
    await user.click(filters.getByRole('button', { name: 'Rejected 1' }))
    const rejected = entries(screen.getByRole('list', { name: 'Entries' }))
    expect(rejected).toHaveLength(1)

    await user.click(within(rejected[0]!).getByText('Company 2'))
    const outcomes = within(within(rejected[0]!).getByRole('region', { name: 'Outcomes' }))
    expect(outcomes.getByText(/From the close of 3 Jun 2025, ₹100\.00/)).toBeInTheDocument()
    const first = outcomes.getAllByRole('listitem')[0]!
    expect(first).toHaveTextContent('3 months: to 3 Sep 2025, close of 3 Sep 2025 ₹1,250.50')
    expect(first).toHaveTextContent('ReturnUp ▲+12.50%')
    expect(first).toHaveTextContent('Over Nifty 500Up ▲+8.25 pp')
    expect(outcomes.getByText('No close for S2 on 3 Dec 2025 or the 7 days before.')).toBeInTheDocument()
    expect(outcomes.getByText('Due on 3 Jun 2026', { exact: false })).toBeInTheDocument()
    const thesis = within(within(rejected[0]!).getByRole('region', { name: 'Thesis then' }))
    expect(thesis.getByText(/holds no thesis write for this name/)).toBeInTheDocument()
    expect(within(rejected[0]!).getByText('Too expensive.')).toBeInTheDocument()
  })

  it('shows the thesis as it stood when the decision was taken', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/journal')

    const [item] = entries(await screen.findByRole('list', { name: 'Entries' })) as [HTMLElement]
    await user.click(within(item).getByText('Company 1'))

    const thesis = within(within(item).getByRole('region', { name: 'Thesis then' }))
    expect(thesis.getByText('Why now').nextSibling).toHaveTextContent('Capital goods is starting.')
    expect(thesis.queryByText('Exit triggers')).not.toBeInTheDocument()
    expect(within(item).getByText(/research started from the run of 19 Nov 2026, 16:12 IST/)).toBeInTheDocument()
  })

  it('says when the first run matures and holds the run summary until 12 have', async () => {
    stubApi()
    renderApp('/journal')

    expect(await screen.findByText('No run has matured yet; first due on 19 Feb 2027.')).toBeInTheDocument()
    const three = within(screen.getByRole('region', { name: 'Runs over 3 months' }))
    expect(screen.getByRole('region', { name: 'Runs over 3 months' })).toHaveTextContent('0 runs matured')
    expect(three.getByText(/The summary waits for 12 matured runs/)).toBeInTheDocument()
    const [run] = entries(screen.getByRole('list', { name: 'Runs' }))
    expect(run).toHaveTextContent('Macro tailwind, Activity acceleration')
    expect(run).toHaveTextContent('3m spread due 19 Feb 2027')
  })

  it('says how to start when nothing is journaled', async () => {
    stubApi({ ...JOURNAL, entries: [] }, { ...RUNS_NONE_MATURED, first_due: null, runs: [] })
    renderApp('/journal')

    expect(await screen.findByText('No entries yet')).toBeInTheDocument()
    expect(screen.getByText('No research run yet')).toBeInTheDocument()
  })
})
