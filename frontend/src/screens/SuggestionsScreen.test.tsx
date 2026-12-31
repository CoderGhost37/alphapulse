import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Evidence } from '../api/rules'
import type { Suggestion, Suggestions } from '../api/suggestions'
import { renderApp } from '../test/renderApp'

const CROSSED: Evidence = {
  day: '2026-11-18',
  close: '1520.40000000',
  formula: 'EMA = previous EMA + k * (close - previous EMA)',
  readings: [
    { label: 'Close', day: '2026-11-18', value: '1520.40000000', unit: 'rupees', inputs: {} },
    { label: 'EMA(9)', day: '2026-11-18', value: '1502.25', unit: 'rupees', inputs: { input: '1520.4', k: '0.2', previous_ema: '1497.71' } },
  ],
  comparison: {
    left: { label: 'EMA(9)', value: '1502.25', unit: 'rupees' },
    relation: 'crossed below',
    right: { label: 'EMA(21)', value: '1509.80', unit: 'rupees' },
  },
}

const DELIVERED = [{ channel: 'in_app', status: 'delivered', attempted_at: '2026-11-18T17:35:00+05:30', delivered_at: '2026-11-18T17:35:00+05:30', detail: null }] as const

const RULE: Suggestion = {
  id: 11,
  kind: 'rule',
  state: 'open',
  snoozed_until: null,
  headline: '9x21 down fired for HDFCBANK',
  action: 'Consider trimming HDFCBANK. Check the position, your stop and the tax on its lots before you decide.',
  created_at: '2026-11-18T17:35:00+05:30',
  state_changed_at: '2026-11-18T17:35:00+05:30',
  note: null,
  event: {
    id: 7,
    session: '2026-11-18',
    recorded_at: '2026-11-18T17:30:00+05:30',
    trigger: 'condition',
    traded_at: null,
    isin: 'INEHDFC01',
    symbol: 'HDFCBANK',
    name: 'HDFC Bank',
    rule: { id: 1, version: 2, name: '9x21 down', condition: 'ema_cross', parameters: { fast: 9, slow: 21, direction: 'down' }, scope: 'holdings', book: 'short_term', cooldown_sessions: 0, stop: '1450' },
    evidence: CROSSED,
  },
  health: null,
  notifications: [...DELIVERED],
}

const BLOCKED: Suggestion = {
  ...RULE,
  id: 13,
  kind: 'alert',
  headline: 'TRENT, a top Today buy, waits for a slot',
  action: 'Every slot is taken, so Today’s call is to wait.',
  event: null,
  alert: {
    alert: 'buy_blocked',
    isin: 'INE849A01020',
    symbol: 'TRENT',
    name: 'Trent',
    trade_date: '2026-12-31',
    rank: 2,
    why: 'book_full',
    limit: '5010.50',
    shares: 9,
    money_needed: '45159.03',
    slots: 12,
  },
  notifications: [
    ...DELIVERED,
    { channel: 'grok_bot', status: 'failed', attempted_at: '2026-12-31T16:00:00+05:30', delivered_at: null, detail: 'Grok Bot answered HTTP 503' },
  ],
}

const MOVE: Suggestion = {
  ...BLOCKED,
  id: 14,
  headline: 'TATASTEEL is down sharply today',
  alert: {
    alert: 'big_move',
    isin: 'INE081A01020',
    symbol: 'TATASTEEL',
    name: 'Tata Steel',
    day: '2026-12-31',
    price: '138.00',
    previous_close: '150.00',
    change_pct: '-8.00',
    threshold_pct: '8',
    circuit: null,
  },
  notifications: [...DELIVERED],
}

const CIRCUIT: Suggestion = {
  ...MOVE,
  id: 15,
  headline: 'TATASTEEL hit its upper circuit',
  alert: {
    alert: 'big_move',
    isin: 'INE081A01020',
    symbol: 'TATASTEEL',
    name: 'Tata Steel',
    day: '2026-12-31',
    price: '165.00',
    previous_close: null,
    change_pct: null,
    threshold_pct: '8',
    circuit: 'upper',
  },
}

const JOB: Suggestion = {
  ...RULE,
  id: 12,
  kind: 'data_health',
  headline: 'The daily_bars job failed',
  action: 'Open the job on System, read the error and fix what it names, then run the job again.',
  event: null,
  health: { reason: 'job_failed', job: 'daily_bars', run_id: 345, error: 'UpstoxError: 503 Service Unavailable', failed_at: '2026-11-18T16:00:04+05:30' },
}

const ACTED: Suggestion = {
  ...RULE,
  id: 10,
  state: 'acted',
  headline: '9x21 down fired for INFY',
  note: 'Sold 5 myself on Groww.',
  state_changed_at: '2026-11-19T10:15:00+05:30',
}

const BONUS_TERMS = {
  reason: 'action_pending',
  isin: 'INE040A01034',
  type: 'bonus',
  ex_date: '2026-11-03',
  source: 'upstox',
  ratio_from: 1,
  ratio_to: 1,
  dispute: null,
} as const

const BONUS: Suggestion = {
  ...JOB,
  id: 13,
  headline: "Review HDFCBANK's bonus with ex-date 3 Nov 2026",
  action: 'Check the terms and confirm the action. Until it is confirmed, the holding\'s value and tax preview may use the wrong share count.',
  health: BONUS_TERMS,
}

const DIGEST: Suggestion = {
  ...RULE,
  id: 14,
  kind: 'fund_picks',
  headline: 'October 2026 fund picks are ready',
  action: "Consider these changes to follow what India's fund managers hold. Every order is at the market, about the last close, and you place each one yourself.",
  created_at: '2026-11-25T18:05:00+05:30',
  state_changed_at: '2026-11-25T18:05:00+05:30',
  event: null,
  picks: {
    message: 'digest',
    month: '2026-10-01',
    previous_month: '2026-09-01',
    file_sha256: '9f2c4e7a1b3d5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8',
    schemes_read: 472,
    schemes_expected: 480,
    holdings_as_of: '2026-10-31',
    counts: { sell: 1, trim: 1, buy: 1, add: 1 },
    entered: ['ICICI Bank'],
    left: ['Hindustan Unilever'],
    lines: [
      { action: 'sell', isin: 'INE030A01027', name: 'Hindustan Unilever', shares: '12', amount: '28950.00', close: '2412.50' },
      { action: 'buy', isin: 'INE090A01021', name: 'ICICI Bank', shares: '20', amount: '25840.00', close: '1292.00' },
    ],
  },
}

function inbox(rows: Suggestion[]): Suggestions {
  const count = (state: Suggestion['state']) => rows.filter((row) => row.state === state).length
  return {
    as_of: '2026-11-21T09:00:00+05:30',
    counts: { open: count('open'), snoozed: count('snoozed'), acted: count('acted'), dismissed: count('dismissed') },
    suggestions: rows,
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(rows: Suggestion[], refuse?: string) {
  const writes: { key: string; body: unknown }[] = []
  const reads: URLSearchParams[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/suggestions') {
        reads.push(url.searchParams)
        const state = url.searchParams.get('state')
        const kind = url.searchParams.get('kind')
        const shown = rows.filter((row) => (!state || row.state === state) && (!kind || row.kind === kind))
        return json({ ...inbox(rows), suggestions: shown })
      }
      if (key === 'GET /api/rules') return json({ as_of: '2026-11-21', conditions: [], rules: [] })
      if (request.method === 'GET') return json({})
      const text = await request.text()
      writes.push({ key, body: text ? JSON.parse(text) : null })
      if (refuse) return json({ detail: refuse }, 409)
      return json(rows[0])
    }),
  )
  return { writes, reads }
}


describe('Alerts', () => {
  it('lists what a due input is missing and links where to get it', async () => {
    const amcs: Suggestion = {
      ...JOB,
      id: 20,
      headline: 'November 2026 portfolio files are missing for 2 AMCs',
      health: { reason: 'input_due', input: 'amc_portfolios', period: '2026-11', items: ['kotak-mahindra', 'lic'] },
    }
    const policy: Suggestion = {
      ...JOB,
      id: 21,
      headline: 'RBI published a monetary policy statement on 7 Oct 2026',
      health: { reason: 'input_due', input: 'rbi_policy', period: '2026-10-07:5', items: ['https://example.test/statement'] },
    }
    stubApi([amcs, policy])
    renderApp('/alerts')
    const list = within(await screen.findByRole('list', { name: 'Alerts' }))
    const first = within(list.getByRole('listitem', { name: amcs.headline }))
    expect(first.getByText('AMCs without a file')).toBeInTheDocument()
    expect(first.getByText('kotak-mahindra, lic')).toBeInTheDocument()
    const second = within(list.getByRole('listitem', { name: policy.headline }))
    expect(second.getByRole('link', { name: 'https://example.test/statement' })).toHaveAttribute('href', 'https://example.test/statement')
  })

  it('shows the trade time and identifies a live stop separately from the rule condition', async () => {
    const event = RULE.event
    if (!event) throw new Error('Expected the rule event fixture')
    const headline = 'HDFCBANK reached the stop in Bank watch'
    stubApi([{
      ...RULE,
      headline,
      event: {
        ...event,
        trigger: 'stop',
        traded_at: '2026-11-18T10:15:00+05:30',
        recorded_at: '2026-11-18T10:15:02+05:30',
      },
    }])
    renderApp('/alerts')
    const card = within(await screen.findByRole('listitem', { name: headline }))
    expect(card.getByText('Live stop reached')).toBeInTheDocument()
    expect(card.getByText(/Trade at 18 Nov 2026, 10:15 IST/)).toBeInTheDocument()
  })

  it('shows a corporate action dispute and its listed terms', async () => {
    const split: Suggestion = {
      ...JOB,
      headline: "Review TCS's split with ex-date 2 Jun 2026",
      state: 'acted',
      note: 'Confirmed on Import.',
      health: {
        reason: 'action_pending', isin: 'INE467B01029', type: 'split', ex_date: '2026-06-02',
        source: 'upstox', ratio_from: 1, ratio_to: 2, dispute: 'The source ratios differ.',
      },
    }
    stubApi([split])
    renderApp('/alerts')
    const card = within(await screen.findByRole('listitem', { name: split.headline }))
    expect(card.getByText('Split, each share held becomes 2, ex-date 2 Jun 2026')).toBeInTheDocument()
    expect(card.getByText('The source ratios differ.')).toBeInTheDocument()
    expect(card.queryByText('Confirm on')).not.toBeInTheDocument()
    expect(card.getByText(/^Marked acted .*Confirmed on Import\.$/)).toBeInTheDocument()
  })

  it('says which channels took a suggestion and why one did not', async () => {
    const copied: Suggestion = {
      ...JOB,
      notifications: [...DELIVERED, { channel: 'telegram', status: 'delivered', attempted_at: '2026-11-18T17:40:00+05:30', delivered_at: '2026-11-18T17:40:00+05:30', detail: null }],
    }
    const refused: Suggestion = {
      ...RULE,
      notifications: [...DELIVERED, { channel: 'telegram', status: 'failed', attempted_at: '2026-11-18T17:45:00+05:30', delivered_at: null, detail: 'Telegram answered HTTP 403: Forbidden: bot was blocked by the user' }],
    }
    stubApi([refused, copied])
    renderApp('/alerts')
    const list = within(await screen.findByRole('list', { name: 'Alerts' }))
    const job = within(list.getByRole('listitem', { name: 'The daily_bars job failed' }))
    expect(job.getByText(/delivered in app 18 Nov 2026, 17:35 IST, on Telegram 18 Nov 2026, 17:40 IST\./)).toBeInTheDocument()
    const rule = within(list.getByRole('listitem', { name: '9x21 down fired for HDFCBANK' }))
    expect(
      rule.getByText('Not delivered on Telegram, last tried 18 Nov 2026, 17:45 IST: Telegram answered HTTP 403: Forbidden: bot was blocked by the user'),
    ).toBeInTheDocument()
  })

  it('shows an alert with its figures and which channel did not take it', async () => {
    const { reads } = stubApi([RULE, BLOCKED, MOVE, CIRCUIT])
    const user = userEvent.setup()
    renderApp('/alerts')
    const list = within(await screen.findByRole('list', { name: 'Alerts' }))
    const blocked = within(list.getByRole('listitem', { name: 'TRENT, a top Today buy, waits for a slot' }))
    expect(blocked.getByText('₹45,159.03')).toBeInTheDocument()
    expect(blocked.getByText('9 shares at the ₹5,010.50 limit')).toBeInTheDocument()
    expect(blocked.getByText('All 12 taken')).toBeInTheDocument()
    expect(blocked.getByText('Not delivered to Grok Bot, last tried 31 Dec 2026, 16:00 IST: Grok Bot answered HTTP 503')).toBeInTheDocument()

    const move = within(list.getByRole('listitem', { name: 'TATASTEEL is down sharply today' }))
    expect(move.getByText('From the previous close of ₹150.00')).toBeInTheDocument()
    expect(move.getByText(/8\.00%/)).toHaveTextContent(/^Down/)

    const circuit = within(list.getByRole('listitem', { name: 'TATASTEEL hit its upper circuit' }))
    expect(circuit.getByText('From the previous close')).toBeInTheDocument()
    expect(circuit.getByText('Not known')).toBeInTheDocument()

    await user.click(within(screen.getByRole('group', { name: 'Kind' })).getByRole('button', { name: 'Holdings and buys' }))
    await waitFor(() => expect(screen.queryByRole('listitem', { name: '9x21 down fired for HDFCBANK' })).not.toBeInTheDocument())
    expect(reads.at(-1)?.get('kind')).toBe('alert')
  })

  it('lists each suggestion with its action, rule, numbers and delivery', async () => {
    stubApi([RULE, JOB, ACTED])
    renderApp('/alerts')
    const list = within(await screen.findByRole('list', { name: 'Alerts' }))
    const rule = within(list.getByRole('listitem', { name: '9x21 down fired for HDFCBANK' }))
    expect(rule.getByText(/Consider trimming HDFCBANK/)).toBeInTheDocument()
    expect(rule.getByText('9x21 down, version 2')).toBeInTheDocument()
    expect(rule.getByText('₹1,450.00')).toBeInTheDocument()
    expect(rule.getByText('EMA(9) ₹1,502.25 crossed below EMA(21) ₹1,509.80')).toBeInTheDocument()
    expect(rule.getByText(/delivered in app 18 Nov 2026/)).toBeInTheDocument()

    const job = within(list.getByRole('listitem', { name: 'The daily_bars job failed' }))
    expect(job.getByText('UpstoxError: 503 Service Unavailable')).toBeInTheDocument()
    expect(job.getByRole('link', { name: 'System' })).toHaveAttribute('href', '/settings/system')

    const acted = within(list.getByRole('listitem', { name: '9x21 down fired for INFY' }))
    expect(acted.getByText(/You acted on it, marked .*: Sold 5 myself on Groww\./)).toBeInTheDocument()
    expect(acted.queryByRole('button', { name: 'Dismiss' })).not.toBeInTheDocument()

    expect(screen.getByRole('button', { name: 'Open 2' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Acted 1' })).toBeInTheDocument()
  })

  it('opens the working behind a rule suggestion', async () => {
    stubApi([RULE])
    const user = userEvent.setup()
    renderApp('/alerts')
    await user.click(await screen.findByRole('button', { name: /9x21 down for HDFCBANK on 18 Nov 2026, how was this calculated/ }))
    const drawer = within(await screen.findByRole('dialog'))
    expect(drawer.getByText('EMA(9), 18 Nov 2026')).toBeInTheDocument()
    expect(drawer.getByText('input 1520.4 · k 0.2 · previous ema 1497.71')).toBeInTheDocument()
  })

  it('filters by state and kind', async () => {
    const { reads } = stubApi([RULE, JOB, ACTED])
    const user = userEvent.setup()
    renderApp('/alerts')
    await screen.findByRole('list', { name: 'Alerts' })
    await user.click(within(screen.getByRole('group', { name: 'Kind' })).getByRole('button', { name: 'Data health' }))
    await waitFor(() => expect(screen.queryByRole('listitem', { name: '9x21 down fired for HDFCBANK' })).not.toBeInTheDocument())
    expect(screen.getByRole('listitem', { name: 'The daily_bars job failed' })).toBeInTheDocument()
    expect(reads.at(-1)?.get('kind')).toBe('data_health')

    await user.click(within(screen.getByRole('group', { name: 'State' })).getByRole('button', { name: 'Acted 1' }))
    expect(await screen.findByText('Nothing acted')).toBeInTheDocument()
    expect(reads.at(-1)?.get('state')).toBe('acted')
  })

  it('filters for the monthly fund picks digest', async () => {
    const { reads } = stubApi([RULE, JOB, DIGEST])
    const user = userEvent.setup()
    renderApp('/alerts')
    await screen.findByRole('list', { name: 'Alerts' })
    await user.click(within(screen.getByRole('group', { name: 'Kind' })).getByRole('button', { name: 'Fund picks' }))
    await waitFor(() => expect(screen.queryByRole('listitem', { name: '9x21 down fired for HDFCBANK' })).not.toBeInTheDocument())
    expect(screen.queryByRole('listitem', { name: 'The daily_bars job failed' })).not.toBeInTheDocument()
    expect(screen.getByRole('listitem', { name: 'October 2026 fund picks are ready' })).toBeInTheDocument()
    expect(reads.at(-1)?.get('kind')).toBe('fund_picks')
  })

  it('snoozes for a day or a week, dismisses, and marks acted with a note', async () => {
    const { writes } = stubApi([RULE])
    const user = userEvent.setup()
    renderApp('/alerts')
    const moves = within(await screen.findByRole('group', { name: 'Moves for 9x21 down fired for HDFCBANK' }))
    const before = Date.now()
    await user.click(moves.getByRole('button', { name: 'Snooze 1 week' }))
    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]?.key).toBe('POST /api/suggestions/11/snooze')
    const sent = writes[0]?.body as { until: string }
    const until = Date.parse(sent.until)
    expect(until - before).toBeGreaterThanOrEqual(7 * 24 * 60 * 60 * 1000)
    expect(until - Date.now()).toBeLessThanOrEqual(7 * 24 * 60 * 60 * 1000)

    await user.click(moves.getByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(writes).toHaveLength(2))
    expect(writes[1]).toEqual({ key: 'POST /api/suggestions/11/dismiss', body: null })

    await user.click(moves.getByRole('button', { name: 'Mark acted' }))
    await user.type(screen.getByLabelText('What you did (optional)'), '  Sold 5 myself.  ')
    await user.click(screen.getByRole('button', { name: 'Save as acted' }))
    await waitFor(() => expect(writes).toHaveLength(3))
    expect(writes[2]).toEqual({ key: 'POST /api/suggestions/11/act', body: { note: 'Sold 5 myself.' } })
  })

  it('shows why a move was refused', async () => {
    stubApi([RULE], 'This suggestion was dismissed, so it cannot be marked acted.')
    const user = userEvent.setup()
    renderApp('/alerts')
    await user.click(await screen.findByRole('button', { name: 'Mark acted' }))
    await user.click(screen.getByRole('button', { name: 'Save as acted' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This suggestion was dismissed, so it cannot be marked acted.')
  })

  it('confirms a pending bonus on the terms the suggestion lists', async () => {
    const { writes } = stubApi([BONUS])
    const user = userEvent.setup()
    renderApp('/alerts')
    const moves = within(await screen.findByRole('group', { name: `Moves for ${BONUS.headline}` }))
    await user.click(moves.getByRole('button', { name: 'Confirm bonus: 1 new share for each share held' }))
    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]).toEqual({ key: 'POST /api/suggestions/13/confirm-action', body: null })
  })

  it('words the terms by what the shares held get, whatever the ratio', async () => {
    const bonus: Suggestion = { ...BONUS, health: { ...BONUS_TERMS, ratio_from: 2, ratio_to: 1 } }
    const split: Suggestion = {
      ...BONUS,
      id: 14,
      headline: "Review INFY's split with ex-date 3 Nov 2026",
      health: { ...BONUS_TERMS, type: 'split', ratio_from: 1, ratio_to: 5 },
    }
    stubApi([bonus, split])
    renderApp('/alerts')
    const bonusCard = within(await screen.findByRole('listitem', { name: bonus.headline }))
    expect(bonusCard.getByRole('button', { name: 'Confirm bonus: 1 new share for every 2 shares held' })).toBeInTheDocument()
    expect(bonusCard.getByText('Bonus, 1 new share for every 2 shares held, ex-date 3 Nov 2026')).toBeInTheDocument()
    const splitCard = within(screen.getByRole('listitem', { name: split.headline }))
    expect(splitCard.getByRole('button', { name: 'Confirm split: each share held becomes 5' })).toBeInTheDocument()
  })

  it('shows why a confirmation was refused', async () => {
    stubApi([BONUS], 'This suggestion was acted, so it cannot be confirmed.')
    const user = userEvent.setup()
    renderApp('/alerts')
    await user.click(await screen.findByRole('button', { name: 'Confirm bonus: 1 new share for each share held' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This suggestion was acted, so it cannot be confirmed.')
  })

  it('offers no confirmation when the sources disagree on the terms', async () => {
    const disputed: Suggestion = {
      ...BONUS,
      health: { ...BONUS_TERMS, dispute: 'Upstox lists a 1:1 bonus; an NSE file lists a 1:2 bonus.' },
    }
    stubApi([disputed])
    renderApp('/alerts')
    const card = within(await screen.findByRole('listitem', { name: BONUS.headline }))
    expect(card.queryByRole('button', { name: /^Confirm/ })).not.toBeInTheDocument()
    expect(card.getByText('The sources disagree on the terms, so check them before the action is confirmed.')).toBeInTheDocument()
    expect(card.getByRole('button', { name: 'Dismiss' })).toBeInTheDocument()
  })

  it('says when nothing has arrived yet', async () => {
    stubApi([])
    renderApp('/alerts')
    expect(await screen.findByText('No alerts yet')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'rules' })).toHaveAttribute('href', '/rules')
  })
})
