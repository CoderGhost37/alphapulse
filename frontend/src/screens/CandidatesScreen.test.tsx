import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { BoardRow, BoardState, CandidateBoard, CandidateDetail, CandidateState, Thesis } from '../api/candidates'
import type { Consensus } from '../api/reports'
import { renderApp } from '../test/renderApp'

const RUN = { id: 7, taken_at: '2026-11-20T15:18:00+05:30' }

function row(symbol: string, state: BoardState, overrides: Partial<BoardRow> = {}): BoardRow {
  const started = state !== 'screened'
  return {
    isin: `INE${symbol}01`,
    symbol,
    name: `${symbol} Ltd`,
    sector_code: 'capital_goods',
    sector_name: 'Capital goods',
    state,
    on_shortlist: true,
    run_id: started ? RUN.id : null,
    started_at: started ? '2026-11-20T16:00:00+05:30' : null,
    changed_at: started ? '2026-11-20T16:05:00+05:30' : null,
    reject_reason: state === 'rejected' ? 'Promoter sold 5%.' : null,
    ...overrides,
  }
}

const ROWS = [
  row('BEL', 'screened'),
  row('HAL', 'screened'),
  row('ABB', 'researching'),
  row('SIEMENS', 'rejected', { on_shortlist: false }),
]

function board(rows: BoardRow[]): CandidateBoard {
  const states: BoardState[] = ['screened', 'researching', 'candidate', 'watchlist', 'rejected']
  return { run: RUN, groups: states.map((state) => ({ state, rows: rows.filter((r) => r.state === state) })) }
}

const EMPTY_THESIS = { why_company: null, why_now: null, must_go_right: null, proves_wrong: null, exit_triggers: null }

function detail(found: BoardRow, thesis: CandidateDetail['thesis']): CandidateDetail {
  const reading = {
    run: RUN,
    composite: '1.2345',
    stage: 'starting' as const,
    stage_detail: null,
    early: true,
  }
  return {
    isin: found.isin,
    symbol: found.symbol,
    name: found.name,
    sector_code: found.sector_code,
    sector_name: found.sector_name,
    state: found.state,
    candidate:
      found.state === 'screened'
        ? null
        : {
            isin: found.isin,
            state: found.state,
            run_id: found.run_id,
            started_at: found.started_at!,
            changed_at: found.changed_at!,
            reject_reason: found.reject_reason,
          },
    thesis,
    thesis_updated_at: thesis ? '2026-11-20T16:05:00+05:30' : null,
    sector_newest: reading,
    sector_started: found.state === 'screened' ? null : reading,
    score: { at: '2026-11-20T16:10:00+05:30', member: true, composite: '0.98765', partial: false, rank: 2, ranked: 69 },
    screen: { run: RUN, passes: true, dropped_at: null, step_name: null, reason: null },
  }
}

const NO_REPORTS: Consensus = {
  isin: '',
  today: '2026-11-20',
  current_from: '2026-05-20',
  close: null,
  reports: [],
  summary: { current: 0, ratings: [], with_target: 0, median_target: null, upside: null },
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(theses: Record<string, CandidateDetail['thesis']> = {}) {
  const rows = [...ROWS]
  const writes: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/candidates') return json(board(rows))
      if (/^GET \/api\/companies\/\w+\/reports$/.test(key)) return json(NO_REPORTS)
      if (key === 'POST /api/candidates') {
        const body = (await request.json()) as { isin: string }
        writes.push({ key, body })
        const index = rows.findIndex((r) => r.isin === body.isin)
        rows[index] = row(rows[index]!.symbol!, 'researching')
        return json({})
      }
      const [, isin, part] = /^\/api\/candidates\/(\w+)(?:\/(\w+))?$/.exec(url.pathname) ?? []
      const found = rows.find((r) => r.isin === isin)
      if (!found) return new Response('not found', { status: 404 })
      if (request.method === 'GET') return json(detail(found, theses[found.isin] ?? null))
      const body = (await request.json()) as { state: CandidateState; reason: string | null } | Thesis
      writes.push({ key, body })
      if (part === 'state' && 'state' in body) {
        const index = rows.indexOf(found)
        rows[index] = { ...found, state: body.state, reject_reason: body.reason }
      }
      return json({})
    }),
  )
  return { writes }
}

describe('Candidates', () => {
  it('counts each state and filters the board by it', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/candidates')

    const states = within(await screen.findByRole('group', { name: 'State' }))
    expect(states.getAllByRole('button').map((b) => b.textContent)).toEqual([
      'Screened 2',
      'Researching 1',
      'Candidate 0',
      'Watchlist 0',
      'Rejected 1',
    ])
    expect(screen.getByText(/shortlist of the run taken 20 Nov 2026, 15:18 IST/)).toBeInTheDocument()
    let table = within(screen.getByRole('table', { name: 'Screened names' }))
    expect(table.getAllByRole('row')).toHaveLength(3)

    await user.click(states.getByRole('button', { name: 'Rejected 1' }))
    expect(states.getByRole('button', { name: 'Rejected 1' })).toHaveAttribute('aria-pressed', 'true')
    table = within(screen.getByRole('table', { name: 'Rejected names' }))
    const siemens = table.getByText('SIEMENS Ltd').closest('tr')!
    expect(within(siemens).getByText('Not on it')).toBeInTheDocument()
    expect(within(siemens).getByText('20 Nov 2026, 16:05 IST')).toBeInTheDocument()

    await user.click(states.getByRole('button', { name: 'Candidate 0' }))
    expect(screen.getByText('No name is candidate.')).toBeInTheDocument()
  })

  it('starts research from a screened row’s sheet', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    const { router } = renderApp('/candidates')

    await user.click(await screen.findByRole('button', { name: /BEL Ltd/ }))
    expect(router.state.location.search).toBe('?isin=INEBEL01')
    const sheet = within(await screen.findByRole('dialog', { name: 'Candidate' }))
    expect(await sheet.findByText('Start research to write a thesis.')).toBeInTheDocument()
    expect(sheet.getByText(/\+0\.9877, 2 of 69 in Capital goods/)).toBeInTheDocument()
    expect(sheet.getAllByText(/Starting, early, composite \+1\.23/).length).toBeGreaterThan(0)

    await user.click(sheet.getByRole('button', { name: 'Start research' }))

    await waitFor(() => expect(writes).toEqual([{ key: 'POST /api/candidates', body: { isin: 'INEBEL01', run_id: null } }]))
    expect(await sheet.findByRole('form', { name: 'Thesis' })).toBeInTheDocument()
    expect(sheet.getByRole('button', { name: 'Make candidate' })).toBeInTheDocument()
  })

  it('says which thesis fields a candidate needs before asking the API', async () => {
    const { writes } = stubApi({ INEABB01: { ...EMPTY_THESIS, why_company: 'Order book.' } })
    const user = userEvent.setup()
    renderApp('/candidates?isin=INEABB01')
    const sheet = within(await screen.findByRole('dialog', { name: 'Candidate' }))

    await user.click(await sheet.findByRole('button', { name: 'Make candidate' }))

    expect(sheet.getByRole('alert')).toHaveTextContent(
      'Write why now and what would prove the thesis wrong in the thesis before making it a candidate.',
    )
    expect(writes).toEqual([])

    const form = within(sheet.getByRole('form', { name: 'Thesis' }))
    await user.type(form.getByLabelText(/^Why now/), 'Capital goods is starting.')
    await user.click(form.getByRole('button', { name: 'Save thesis' }))
    await waitFor(() =>
      expect(writes).toEqual([
        {
          key: 'PUT /api/candidates/INEABB01/thesis',
          body: {
            why_company: 'Order book.',
            why_now: 'Capital goods is starting.',
            must_go_right: '',
            proves_wrong: '',
            exit_triggers: '',
          },
        },
      ]),
    )
    expect(await form.findByText('Thesis saved.')).toBeInTheDocument()
  })

  it('keeps a candidate’s needed fields when its thesis is edited', async () => {
    const full = {
      why_company: 'Order book.',
      why_now: 'Starting.',
      must_go_right: null,
      proves_wrong: 'Inflows fall.',
      exit_triggers: null,
    }
    const { writes } = stubApi({ INEABB01: full })
    const user = userEvent.setup()
    renderApp('/candidates?isin=INEABB01')
    const sheet = within(await screen.findByRole('dialog', { name: 'Candidate' }))
    await user.click(await sheet.findByRole('button', { name: 'Make candidate' }))
    await waitFor(() => expect(writes).toHaveLength(1))
    expect(await sheet.findByRole('button', { name: 'Add to watchlist' })).toBeInTheDocument()

    const form = within(sheet.getByRole('form', { name: 'Thesis' }))
    await user.clear(form.getByLabelText(/^Why now/))
    await user.click(form.getByRole('button', { name: 'Save thesis' }))

    expect(form.getByRole('alert')).toHaveTextContent(
      'A candidate keeps why this company, why now and what would prove the thesis wrong. Fill in why now.',
    )
    expect(writes).toHaveLength(1)
  })

  it('asks for a reason to reject and sends it', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/candidates?isin=INEABB01')
    const sheet = within(await screen.findByRole('dialog', { name: 'Candidate' }))

    await user.click(await sheet.findByRole('button', { name: 'Reject' }))
    const form = within(sheet.getByRole('form', { name: 'Reject' }))
    expect(form.getByRole('button', { name: 'Reject' })).toBeDisabled()
    await user.type(form.getByLabelText('Why reject it'), 'Valuation too rich.')
    await user.click(form.getByRole('button', { name: 'Reject' }))

    await waitFor(() =>
      expect(writes).toEqual([
        { key: 'PUT /api/candidates/INEABB01/state', body: { state: 'rejected', reason: 'Valuation too rich.' } },
      ]),
    )
    expect(await sheet.findByText('Rejected: Valuation too rich.')).toBeInTheDocument()
    expect(sheet.getByRole('button', { name: 'Reopen' })).toBeInTheDocument()
  })
})
