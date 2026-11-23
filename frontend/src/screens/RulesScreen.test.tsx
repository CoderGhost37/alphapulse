import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ConditionSpec, Evidence, Rule, RuleEvent, Rules } from '../api/rules'
import type { Watchable } from '../api/watchlist'
import { renderApp } from '../test/renderApp'

const CONDITIONS: ConditionSpec[] = [
  {
    kind: 'price_cross',
    label: 'Close crosses a price',
    description: 'The close crosses a price level. Re-arms when it crosses back.',
    parameters: [
      { name: 'direction', title: 'Direction', kind: 'choice', unit: null, default: null, minimum: null, maximum: null, exclusive_minimum: false, exclusive_maximum: false, choices: ['up', 'down'] },
      { name: 'level', title: 'Price level', kind: 'decimal', unit: 'rupees', default: null, minimum: '0', maximum: null, exclusive_minimum: true, exclusive_maximum: false, choices: [] },
    ],
  },
  {
    kind: 'ema_cross',
    label: 'EMA cross',
    description: 'EMA(fast) crosses EMA(slow) in a direction, on daily closes.',
    parameters: [
      { name: 'fast', title: 'Fast EMA period', kind: 'integer', unit: null, default: null, minimum: '1', maximum: '500', exclusive_minimum: false, exclusive_maximum: false, choices: [] },
      { name: 'slow', title: 'Slow EMA period', kind: 'integer', unit: null, default: null, minimum: '1', maximum: '500', exclusive_minimum: false, exclusive_maximum: false, choices: [] },
      { name: 'direction', title: 'Direction', kind: 'choice', unit: null, default: null, minimum: null, maximum: null, exclusive_minimum: false, exclusive_maximum: false, choices: ['up', 'down'] },
    ],
  },
]

const CROSSED: Evidence = {
  day: '2026-11-18',
  close: '1520.40000000',
  formula: 'EMA = previous EMA + k * (close - previous EMA)',
  readings: [
    { label: 'Close', day: '2026-11-18', value: '1520.40000000', unit: 'rupees', inputs: {} },
    { label: 'EMA(9)', day: '2026-11-18', value: '1502.25', unit: 'rupees', inputs: { input: '1520.4', k: '0.2', previous_ema: '1497.71' } },
    { label: 'EMA(21)', day: '2026-11-18', value: '1499.80', unit: 'rupees', inputs: { input: '1520.4', previous_ema: '1497.74' } },
  ],
  comparison: {
    left: { label: 'EMA(9)', value: '1502.25', unit: 'rupees' },
    relation: 'crossed above',
    right: { label: 'EMA(21)', value: '1499.80', unit: 'rupees' },
  },
}

const DRAWDOWN: Evidence = {
  day: '2026-11-18',
  close: '210.00000000',
  formula: '(close - peak) / peak * 100',
  readings: [{ label: 'Close', day: '2026-11-18', value: '210.00000000', unit: 'rupees', inputs: {} }],
  comparison: {
    left: { label: 'Close from the peak', value: '-12.5', unit: 'percent' },
    relation: 'above',
    right: { label: 'your threshold', value: '-20', unit: 'percent' },
  },
}

function rule(overrides: Partial<Rule> = {}): Rule {
  return {
    id: 1,
    name: '9x21 up on watchlist',
    condition: 'ema_cross',
    parameters: { fast: 9, slow: 21, direction: 'up' },
    scope: 'watchlist',
    isin: null,
    symbol: null,
    instrument_name: null,
    book: 'long_term',
    cadence: 'end_of_day',
    cooldown_sessions: 5,
    stop: null,
    enabled: true,
    version: 2,
    version_from: '2026-11-01T10:00:00+05:30',
    created_at: '2026-10-01T10:00:00+05:30',
    subjects: [
      {
        isin: 'INEHDFC01',
        symbol: 'HDFCBANK',
        name: 'HDFC Bank',
        phase: 'fired',
        starts_on: '2026-11-01',
        evaluated_through: '2026-11-18',
        fired_on: '2026-11-18',
        suppressed: 1,
        latest: CROSSED,
        latest_reason: null,
      },
      {
        isin: 'INENEW01',
        symbol: 'NEWCO',
        name: 'Newco',
        phase: 'armed',
        starts_on: '2026-11-01',
        evaluated_through: '2026-11-18',
        fired_on: null,
        suppressed: 0,
        latest: null,
        latest_reason: 'EMA(21) needs 21 sessions; 12 are stored.',
      },
    ],
    ...overrides,
  }
}

const RULES: Rules = { as_of: '2026-11-21', conditions: CONDITIONS, rules: [rule()] }

const EVENTS: RuleEvent[] = [
  {
    id: 7,
    session: '2026-11-18',
    recorded_at: '2026-11-18T17:30:00+05:30',
    trigger: 'condition',
    traded_at: null,
    isin: 'INEHDFC01',
    symbol: 'HDFCBANK',
    name: 'HDFC Bank',
    rule: { id: 1, version: 2, name: '9x21 up on watchlist', condition: 'ema_cross', parameters: {}, scope: 'watchlist', book: 'long_term', cooldown_sessions: 5, stop: null },
    evidence: CROSSED,
  },
]

const WATCHABLE: Watchable[] = [
  { isin: 'INEABB01', symbol: 'ABB', name: 'ABB Ltd', asset_class: 'equity', sector_name: null, watched: false, has_bars: true },
  { isin: 'INENOBARS01', symbol: 'ABBNEW', name: 'ABB New', asset_class: 'equity', sector_name: null, watched: false, has_bars: false },
]

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(rules: Rules = RULES, refuse?: string) {
  const writes: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/rules') return json(rules)
      if (key === 'GET /api/rules/events') return json(EVENTS)
      if (key === 'GET /api/watchlist/instruments') return json(WATCHABLE)
      const body = request.method === 'DELETE' ? null : await request.json()
      writes.push({ key, body })
      if (refuse) return json({ detail: refuse }, 422)
      return json({})
    }),
  )
  return { writes }
}

describe('RulesScreen', () => {
  it('shows each rule with where it stands for every name, and the events it fired', async () => {
    stubApi()
    renderApp('/rules')
    const card = (await screen.findByRole('heading', { name: '9x21 up on watchlist' })).closest('section')
    if (!card) throw new Error('no rule card')
    const rules = within(card)
    expect(rules.getByText('EMA cross: Fast EMA period 9, Slow EMA period 21, Direction up')).toBeInTheDocument()
    expect(rules.getByText('Watchlist, long-term book')).toBeInTheDocument()
    expect(rules.getByText('5 sessions after firing')).toBeInTheDocument()
    expect(rules.getByText('Fired, 1 held back by the cooldown')).toBeInTheDocument()
    expect(rules.getByText('EMA(21) needs 21 sessions; 12 are stored.')).toBeInTheDocument()

    const events = within(screen.getByRole('region', { name: 'Rule events' }))
    expect(events.getByText('18 Nov 2026')).toBeInTheDocument()
    expect(events.getByText('HDFCBANK')).toBeInTheDocument()
  })

  it('opens an event’s working with every reading and the comparison', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/rules')
    await user.click(await screen.findByRole('button', { name: /fired for HDFCBANK on 18 Nov 2026, how was this calculated/ }))
    const drawer = await screen.findByRole('dialog')
    expect(within(drawer).getAllByText('EMA(9) ₹1,502.25 crossed above EMA(21) ₹1,499.80').length).toBeGreaterThan(0)
    expect(within(drawer).getByText('EMA(9), 18 Nov 2026')).toBeInTheDocument()
    expect(within(drawer).getByText('input 1520.4 · k 0.2 · previous ema 1497.71')).toBeInTheDocument()
  })

  it('shows a percent comparison signed', async () => {
    stubApi({
      ...RULES,
      rules: [rule({ subjects: [{ ...rule().subjects[0], latest: DRAWDOWN }] })],
    })
    renderApp('/rules')
    expect(await screen.findByText(/Close from the peak −12\.50% is above your threshold −20\.00%/)).toBeInTheDocument()
  })

  it('adds a rule on one instrument with its parameters', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/rules')
    await user.type(await screen.findByLabelText('Name'), 'ABB above 7000')
    await user.selectOptions(screen.getByLabelText('Condition'), 'price_cross')
    await user.type(screen.getByLabelText('Price level'), '7000')
    await user.type(screen.getByLabelText('Instrument'), 'abb')
    const matches = within(await screen.findByRole('list', { name: 'Matching instruments' }))
    expect(matches.queryByText('ABB New')).not.toBeInTheDocument()
    await user.click(matches.getByRole('button', { name: /ABB Ltd/ }))
    await user.clear(screen.getByLabelText('Cooldown, sessions'))
    await user.type(screen.getByLabelText('Cooldown, sessions'), '3')
    await user.click(screen.getByRole('button', { name: 'Add rule' }))

    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]).toEqual({
      key: 'POST /api/rules',
      body: {
        name: 'ABB above 7000',
        condition: { kind: 'price_cross', direction: 'up', level: '7000' },
        scope: 'instrument',
        isin: 'INEABB01',
        book: 'long_term',
        cadence: 'end_of_day',
        cooldown_sessions: 3,
        stop: null,
        enabled: true,
      },
    })
  })

  it('sends the live cadence for a price crossing on one instrument', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/rules')
    await user.type(await screen.findByLabelText('Name'), 'ABB live cross')
    await user.selectOptions(screen.getByLabelText('Condition'), 'price_cross')
    await user.selectOptions(screen.getByLabelText('Evaluate'), 'tick')
    await user.type(screen.getByLabelText('Price level'), '7000')
    await user.type(screen.getByLabelText('Instrument'), 'abb')
    const matches = within(await screen.findByRole('list', { name: 'Matching instruments' }))
    await user.click(matches.getByRole('button', { name: /ABB Ltd/ }))
    await user.click(screen.getByRole('button', { name: 'Add rule' }))
    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0].body).toMatchObject({ cadence: 'tick', scope: 'instrument', isin: 'INEABB01' })
  })

  it('switches a rule off with the rule as it is and shows a refusal', async () => {
    const { writes } = stubApi(RULES, 'A short-term rule cannot be switched on without a stop.')
    const user = userEvent.setup()
    renderApp('/rules')
    await user.click(await screen.findByRole('button', { name: 'Switch off' }))
    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]).toEqual({
      key: 'PUT /api/rules/1',
      body: {
        name: '9x21 up on watchlist',
        condition: { kind: 'ema_cross', fast: 9, slow: 21, direction: 'up' },
        scope: 'watchlist',
        isin: null,
        book: 'long_term',
        cadence: 'end_of_day',
        cooldown_sessions: 5,
        stop: null,
        enabled: false,
      },
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot be switched on without a stop')
  })
})
