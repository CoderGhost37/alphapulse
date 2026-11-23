import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { AuditEntry, CalendarStatus, Job, JobRun, RawArtifact } from '../api/system'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

function run(overrides: Partial<JobRun>): JobRun {
  return {
    id: 1,
    job_name: 'daily_bars',
    trigger: 'scheduled',
    status: 'succeeded',
    scheduled_for: '2026-11-19T16:00:00+05:30',
    requested_at: '2026-11-19T16:00:00+05:30',
    started_at: '2026-11-19T16:00:01+05:30',
    finished_at: '2026-11-19T16:10:07+05:30',
    duration_seconds: 606,
    rows_changed: 1884940,
    error: null,
    ...overrides,
  }
}

function job(overrides: Partial<Job>): Job {
  return {
    name: 'daily_bars',
    description: 'Daily bars for the Nifty 500 members and index from Upstox.',
    schedule: '0 16,17 * * mon-fri',
    timezone: 'Asia/Kolkata',
    trading_days_only: true,
    catch_up_seconds: 345600,
    next_run_at: '2026-11-20T16:00:00+05:30',
    last_run: run({}),
    last_succeeded_at: '2026-11-19T16:10:07+05:30',
    pending_run_id: null,
    ...overrides,
  }
}

const JOBS: Job[] = [
  job({}),
  job({
    name: 'fundamentals',
    description: 'Income statements from Upstox.',
    schedule: '30 6 * * sun',
    trading_days_only: false,
    last_run: run({ id: 7, job_name: 'fundamentals', status: 'failed', rows_changed: null, error: 'UpstoxRateLimitError: 429 at request 928' }),
    last_succeeded_at: '2026-11-15T06:33:19+05:30',
  }),
  job({
    name: 'score_sectors',
    description: 'Takes a monthly research run.',
    schedule: '30 9 * * sat,sun',
    trading_days_only: false,
    last_run: null,
    last_succeeded_at: null,
  }),
  job({ name: 'heartbeat', description: 'Proves the worker is alive.', schedule: '*/5 * * * *', trading_days_only: false, pending_run_id: 42 }),
]

const CALENDAR: CalendarStatus = {
  today: '2026-11-20',
  is_trading_day: true,
  market_open: false,
  today_session: { day: '2026-11-20', opens_at: '2026-11-20T09:15:00+05:30', closes_at: '2026-11-20T15:30:00+05:30', special: null },
  next_session: { day: '2026-11-20', opens_at: '2026-11-20T09:15:00+05:30', closes_at: '2026-11-20T15:30:00+05:30', special: null },
  previous_trading_day: '2026-11-19',
  holiday_lists: [
    { year: 2026, loaded: true, source: 'upstox', fetched_at: '2026-11-20T05:41:21+05:30' },
    { year: 2027, loaded: false, source: null, fetched_at: null },
  ],
  days: [
    {
      day: '2026-02-01',
      kind: 'special_session',
      description: 'Union Budget',
      opens_at: '2026-02-01T09:15:00+05:30',
      closes_at: '2026-02-01T15:30:00+05:30',
      source: 'upstox',
      fetched_at: '2026-11-20T05:41:21+05:30',
    },
    {
      day: '2026-11-09',
      kind: 'holiday',
      description: 'Diwali Balipratipada',
      opens_at: null,
      closes_at: null,
      source: 'upstox',
      fetched_at: '2026-11-20T05:41:21+05:30',
    },
  ],
  warnings: ['No holiday list is loaded for 2027. Until one is imported, every weekday counts as a trading day.'],
}

const SHA = 'b0c43004bfb9c17c1ad230da562cfaf16df71044a0927a755120d70939ebbe30'

function artifact(overrides: Partial<RawArtifact>): RawArtifact {
  return {
    id: 2053,
    source: 'upstox',
    name: 'https://api.upstox.com/v2/fundamentals/INE002A01018/income-statement?type=consolidated&time_period=quarterly',
    sha256: SHA,
    fetched_at: '2026-11-20T03:12:44+05:30',
    content_type: 'application/json',
    size_bytes: 32765,
    exact_bytes: false,
    ...overrides,
  }
}

const ARTIFACTS: RawArtifact[] = [
  artifact({}),
  artifact({
    id: 3,
    source: 'amfi',
    name: 'AverageMarketCapitalization30Jun2026.xlsx',
    content_type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    size_bytes: 582050,
    exact_bytes: true,
  }),
]

const AUDIT: AuditEntry[] = [
  {
    id: 502,
    occurred_at: '2026-11-20T04:00:00+05:30',
    actor: 'user',
    action: 'set_allocation',
    entity_type: 'user_settings',
    entity_id: 'allocation',
    before: { mode: 'concentrated', top_n: 6, lambda: '0.50' },
    after: { mode: 'benchmark_tilt', top_n: 6, lambda: '0.50' },
  },
  {
    id: 1,
    occurred_at: '2026-11-19T21:00:00+05:30',
    actor: 'universe import',
    action: 'place_in_sector',
    entity_type: 'instrument',
    entity_id: 'INE002A01018',
    before: null,
    after: { sector: 'oil_gas', basis: 'nse_industry' },
  },
]

type Handler = (request: Request) => Response | Promise<Response>

/** A fake API: each `METHOD /path` answers from its handler, and anything else fails the test. */
function fakeApi(overrides: Record<string, Handler> = {}) {
  const routes: Record<string, Handler> = {
    'GET /healthz': () => json({ status: 'ok', database: 'ok' }),
    'GET /api/extraction/spend': () => json({ month: '2026-11-01', spent_usd: '0', cap_usd: '10', remaining_usd: '10' }),
    'GET /api/jobs': () => json(JOBS),
    'GET /api/connections': () => json({ connections: [] }),
    'GET /api/feed': () => json({ health: 'not_running', detail: null, next_at: null, status: null }),
    'GET /api/calendar': () => json(CALENDAR),
    'GET /api/raw-artifacts': () => json({ artifacts: ARTIFACTS, next_before: null }),
    'GET /api/audit-log': () => json({ entries: AUDIT, next_before: null, entity_types: ['instrument', 'user_settings'] }),
    ...overrides,
  }
  const fetchMock = vi.fn(async (request: Request) => {
    const handler = routes[`${request.method} ${new URL(request.url).pathname}`]
    if (!handler) throw new Error(`unexpected ${request.method} ${request.url}`)
    return handler(request)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function calls(fetchMock: ReturnType<typeof fakeApi>, method: string, path: string): URL[] {
  return fetchMock.mock.calls
    .map(([request]) => request)
    .filter((request) => request.method === method && new URL(request.url).pathname === path)
    .map((request) => new URL(request.url))
}

async function card(name: string) {
  return within(await screen.findByRole('region', { name }))
}

function jobRow(name: string) {
  return within(screen.getByRole('button', { name }).closest('tr')!)
}

describe('System screen jobs', () => {
  it('shows each job with its schedule, last run and next run, and makes a failure obvious', async () => {
    fakeApi()
    renderApp('/settings/system')
    const jobs = await card('Jobs')

    expect(await jobs.findByText(/1 of 4 jobs failed on their last run: fundamentals\. 1 job has never run\./)).toBeInTheDocument()

    const bars = jobRow('daily_bars')
    expect(bars.getByText('Weekdays at 16:00 and 17:00 IST, trading days only')).toBeInTheDocument()
    expect(bars.getByText('Succeeded')).toBeInTheDocument()
    expect(bars.getByText('Started 19 Nov 2026, 16:00 IST')).toBeInTheDocument()
    expect(bars.getByText('Finished 19 Nov 2026, 16:10 IST')).toBeInTheDocument()
    expect(bars.queryByText(/Last success/)).not.toBeInTheDocument()
    expect(bars.getByText('10 min 6 s')).toBeInTheDocument()
    expect(bars.getByText('18,84,940')).toBeInTheDocument()
    expect(bars.getByText('Next 20 Nov 2026, 16:00 IST')).toBeInTheDocument()

    const fundamentals = jobRow('fundamentals')
    expect(fundamentals.getByText('Failed').closest('[data-status]')).toHaveAttribute('data-status', 'error')
    expect(fundamentals.getByText('UpstoxRateLimitError: 429 at request 928')).toBeInTheDocument()
    expect(fundamentals.getByText('Last success 15 Nov 2026, 06:33 IST')).toBeInTheDocument()

    const scores = jobRow('score_sectors')
    expect(scores.getByText('Never run')).toBeInTheDocument()
    expect(scores.queryByText(/Started/)).not.toBeInTheDocument()

    expect(jobRow('heartbeat').getByText('Run requested')).toBeInTheDocument()
  })

  it('opens a job with its run history, paged from newest to oldest', async () => {
    const user = userEvent.setup()
    const fetchMock = fakeApi({
      'GET /api/jobs/fundamentals/runs': (request) =>
        new URL(request.url).searchParams.get('before') === '6'
          ? json({ runs: [run({ id: 5, job_name: 'fundamentals', duration_seconds: 199, rows_changed: 11865 })], next_before: null })
          : json({
              runs: [
                run({ id: 7, job_name: 'fundamentals', status: 'failed', rows_changed: null, error: 'UpstoxRateLimitError: 429 at request 928' }),
                run({ id: 6, job_name: 'fundamentals', trigger: 'manual', rows_changed: 0 }),
              ],
              next_before: 6,
            }),
    })
    renderApp('/settings/system')
    const jobs = await card('Jobs')
    await user.click(await jobs.findByRole('button', { name: 'fundamentals' }))

    const sheet = within(screen.getByRole('dialog', { name: 'Job fundamentals' }))
    expect(sheet.getByText('Sundays at 06:30 IST')).toBeInTheDocument()
    expect(sheet.getByText('30 6 * * sun')).toBeInTheDocument()
    const history = within(await sheet.findByRole('list', { name: 'Runs of fundamentals' }))
    expect(history.getByText('#7')).toBeInTheDocument()
    expect(history.getByText('Manual')).toBeInTheDocument()
    expect(history.getByText('UpstoxRateLimitError: 429 at request 928')).toBeInTheDocument()

    await user.click(sheet.getByRole('button', { name: 'Show older runs' }))

    expect(await history.findByText('#5')).toBeInTheDocument()
    expect(history.getByText('Started 19 Nov 2026, 16:00 IST, took 3 min 19 s, 11,865 rows changed')).toBeInTheDocument()
    expect(sheet.queryByRole('button', { name: 'Show older runs' })).not.toBeInTheDocument()
    expect(calls(fetchMock, 'GET', '/api/jobs/fundamentals/runs').map((url) => url.searchParams.get('before'))).toEqual([null, '6'])
  })

  it('says a job has never run in its history', async () => {
    const user = userEvent.setup()
    fakeApi({ 'GET /api/jobs/score_sectors/runs': () => json({ runs: [], next_before: null }) })
    renderApp('/settings/system')
    await user.click(await (await card('Jobs')).findByRole('button', { name: 'score_sectors' }))

    const sheet = within(screen.getByRole('dialog', { name: 'Job score_sectors' }))
    expect(await sheet.findByText('This job has never run.')).toBeInTheDocument()
  })

  it('asks the worker to run a job now and shows the waiting request instead of a second one', async () => {
    const user = userEvent.setup()
    let pending: number | null = null
    let answerPost: (response: Response) => void = () => {}
    const fetchMock = fakeApi({
      'GET /api/jobs': () => json(JOBS.map((j) => (j.name === 'daily_bars' ? { ...j, pending_run_id: pending } : j))),
      'GET /api/jobs/daily_bars/runs': () =>
        json({ runs: pending ? [run({ id: pending, status: 'pending', trigger: 'manual', started_at: null, finished_at: null, duration_seconds: null, rows_changed: null })] : [run({})], next_before: null }),
      'POST /api/jobs/daily_bars/runs': () =>
        new Promise<Response>((resolve) => {
          answerPost = resolve
        }),
    })
    renderApp('/settings/system')
    await user.click(await (await card('Jobs')).findByRole('button', { name: 'daily_bars' }))
    const sheet = within(screen.getByRole('dialog', { name: 'Job daily_bars' }))

    await user.click(sheet.getByRole('button', { name: 'Run now' }))

    expect(sheet.getByRole('button', { name: 'Requesting…' })).toBeDisabled()
    pending = 43
    answerPost(json(run({ id: 43, status: 'pending', trigger: 'manual', started_at: null }), 202))

    expect(await sheet.findByRole('status')).toHaveTextContent('Run #43 is waiting for the worker.')
    expect(sheet.getByRole('button', { name: 'Run now' })).toBeDisabled()
    const history = within(sheet.getByRole('list', { name: 'Runs of daily_bars' }))
    await waitFor(() => expect(history.getByText('Waiting')).toBeInTheDocument())
    expect(history.getByText('Requested 19 Nov 2026, 16:00 IST')).toBeInTheDocument()
    expect(calls(fetchMock, 'POST', '/api/jobs/daily_bars/runs')).toHaveLength(1)
  })

  it('does not offer to run a job whose request is already waiting', async () => {
    const user = userEvent.setup()
    fakeApi({ 'GET /api/jobs/heartbeat/runs': () => json({ runs: [], next_before: null }) })
    renderApp('/settings/system')
    await user.click(await (await card('Jobs')).findByRole('button', { name: 'heartbeat' }))

    const sheet = within(screen.getByRole('dialog', { name: 'Job heartbeat' }))
    expect(sheet.getByRole('button', { name: 'Run now' })).toBeDisabled()
    expect(sheet.getByRole('status')).toHaveTextContent('Run #42 is waiting for the worker.')
  })
})

describe('System screen market calendar', () => {
  it('shows the loaded years and every holiday and special session with its hours', async () => {
    fakeApi()
    renderApp('/settings/system')
    const calendar = await card('Market calendar')

    expect(await calendar.findByText(/Fri 20 Nov 2026 is a trading day\. The market is closed now\./)).toBeInTheDocument()
    expect(calendar.getByText(/No holiday list is loaded for 2027/)).toBeInTheDocument()
    const lists = within(calendar.getByRole('table', { name: 'Holiday lists' }))
    expect(within(lists.getByText('2026').closest('tr')!).getByText('Loaded')).toBeInTheDocument()
    expect(within(lists.getByText('2026').closest('tr')!).getByText('20 Nov 2026, 05:41 IST')).toBeInTheDocument()
    expect(within(lists.getByText('2027').closest('tr')!).getByText('Not loaded')).toBeInTheDocument()
    const days = within(calendar.getByRole('table', { name: 'Holidays and special sessions' }))
    expect(within(days.getByText('Sun 1 Feb 2026').closest('tr')!).getByText('Special session, 09:15 to 15:30 IST')).toBeInTheDocument()
    expect(within(days.getByText('Mon 9 Nov 2026').closest('tr')!).getByText('Holiday')).toBeInTheDocument()
  })
})

describe('System screen raw data', () => {
  it('lists stored files with a shortened hash to copy, and filters by source', async () => {
    const user = userEvent.setup()
    const fetchMock = fakeApi()
    renderApp('/settings/system')
    const raw = await card('Raw data')

    const row = within((await raw.findByTitle(ARTIFACTS[0]!.name)).closest('tr')!)
    expect(row.getByText('32.8 KB')).toBeInTheDocument()
    expect(row.getByText(`${SHA.slice(0, 12)}…`)).toHaveAttribute('title', SHA)
    await user.click(row.getByRole('button', { name: 'Copy SHA-256' }))
    expect(await navigator.clipboard.readText()).toBe(SHA)
    expect(row.getByRole('button', { name: 'SHA-256 copied' })).toBeInTheDocument()

    await user.selectOptions(raw.getByLabelText('Source'), 'AMFI')

    await waitFor(() =>
      expect(calls(fetchMock, 'GET', '/api/raw-artifacts').map((url) => url.searchParams.get('source'))).toEqual([null, 'amfi']),
    )
  })

  it('shows a stored response as redacted text, never as markup', async () => {
    const user = userEvent.setup()
    fakeApi({
      'GET /api/raw-artifacts/2053/content': () =>
        new Response('{"status":"success","note":"<img src=x onerror=alert(1)>","auth":"[REDACTED]"}', {
          headers: { 'content-type': 'text/plain; charset=utf-8' },
        }),
    })
    renderApp('/settings/system')
    await user.click(await (await card('Raw data')).findByTitle(ARTIFACTS[0]!.name))

    const sheet = within(screen.getByRole('dialog', { name: 'Raw file #2053' }))
    const text = await sheet.findByLabelText('Stored text, redacted')
    expect(text).toHaveTextContent('"note":"<img src=x onerror=alert(1)>"')
    expect(text.querySelector('img')).toBeNull()
    expect(sheet.getByText(SHA)).toBeInTheDocument()
    expect(sheet.queryByRole('link', { name: /Download/ })).not.toBeInTheDocument()
  })

  it('offers a workbook the API sends as exact bytes as a download, not as text', async () => {
    const user = userEvent.setup()
    const fetchMock = fakeApi()
    renderApp('/settings/system')
    await user.click(await (await card('Raw data')).findByTitle('AverageMarketCapitalization30Jun2026.xlsx'))

    const sheet = within(screen.getByRole('dialog', { name: 'Raw file #3' }))
    expect(sheet.getByRole('link', { name: 'Download the stored file' })).toHaveAttribute('href', '/api/raw-artifacts/3/content')
    expect(sheet.queryByLabelText('Stored text, redacted')).not.toBeInTheDocument()
    expect(calls(fetchMock, 'GET', '/api/raw-artifacts/3/content')).toEqual([])
  })
})

describe('System screen audit log', () => {
  it('lists changes newest first, filters by what changed, and compares before and after', async () => {
    const user = userEvent.setup()
    const fetchMock = fakeApi()
    renderApp('/settings/system')
    const audit = await card('Audit log')

    const rows = within(await audit.findByRole('table', { name: 'Audit log entries' })).getAllByRole('row')
    expect(within(rows[1]!).getByText('Set allocation')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('User settings allocation')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('You')).toBeInTheDocument()
    expect(within(rows[2]!).getByText('universe import')).toBeInTheDocument()

    await user.click(audit.getByRole('button', { name: 'Set allocation' }))
    const sheet = within(screen.getByRole('dialog', { name: 'Set allocation' }))
    const mode = within(sheet.getByRole('rowheader', { name: /^mode/ }).closest('tr')!)
    expect(mode.getByText('concentrated')).toBeInTheDocument()
    expect(mode.getByText('benchmark_tilt')).toBeInTheDocument()
    expect(mode.getByText('Changed')).toBeInTheDocument()
    const topN = within(sheet.getByRole('rowheader', { name: /^top_n/ }).closest('tr')!)
    expect(topN.getAllByText('6')).toHaveLength(2)
    expect(topN.queryByText('Changed')).not.toBeInTheDocument()
    await user.click(sheet.getByRole('button', { name: 'Close' }))

    await user.click(audit.getByRole('button', { name: 'Place in sector' }))
    const created = within(screen.getByRole('dialog', { name: 'Place in sector' }))
    expect(created.getByText('Nothing was there before.')).toBeInTheDocument()
    expect(within(created.getByRole('rowheader', { name: /^sector/ }).closest('tr')!).getByText('Not set')).toBeInTheDocument()
    await user.click(created.getByRole('button', { name: 'Close' }))

    await user.selectOptions(audit.getByLabelText('What changed'), 'User settings')
    await waitFor(() =>
      expect(calls(fetchMock, 'GET', '/api/audit-log').map((url) => url.searchParams.get('entity_type'))).toEqual([null, 'user_settings']),
    )
  })
})
