import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Valuation, ValuationUploaded } from '../api/valuation'
import { renderApp } from '../test/renderApp'
import { EMPTY_VALUATION, SHORT_VALUATION, UPLOAD, VALUATION } from '../test/valuation'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

function stubApi(valuation: Valuation, upload?: (request: Request) => Response | Promise<Response>) {
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/market/valuation') return json(valuation)
    if (url.pathname === '/api/market/valuation/uploads' && request.method === 'POST' && upload) return upload(request)
    if (url.pathname === '/api/macro/series') return json([])
    return json({ detail: 'Not found' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function card() {
  const heading = await screen.findByRole('heading', { level: 2, name: 'Nifty 50 P/E, P/B and dividend yield' })
  return within(heading.closest('section') as HTMLElement)
}

async function figureTile(name: string) {
  const tiles = await screen.findByRole('list', { name: 'Valuation' })
  return within(within(tiles).getByRole('heading', { name }).closest('li') as HTMLElement)
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Nifty 50 valuation on Market', () => {
  it('asks for the history with the download steps when nothing is stored', async () => {
    stubApi(EMPTY_VALUATION)
    renderApp('/market')

    const found = await card()
    expect(await found.findByText('Upload the Nifty 50 P/E history from niftyindices.com')).toBeInTheDocument()
    const steps = found.getAllByRole('listitem').map((item) => item.textContent)
    expect(steps).toContain('Open niftyindices.com in a browser and go to Reports, then Historical Data.')
    expect(steps).toContain('Download the table as CSV.')
    expect(await found.findByLabelText('P/E CSV files')).toBeInTheDocument()
    expect(found.queryByRole('list', { name: 'Valuation' })).not.toBeInTheDocument()
  })

  it('shows each figure with its percentile and median over each window, its day and source', async () => {
    stubApi(VALUATION)
    renderApp('/market')

    const pe = await figureTile('NIFTY 50 P/E')
    expect(pe.getByRole('button', { name: 'NIFTY 50 P/E 22.45: how was this calculated' })).toHaveTextContent('22.45')
    expect(pe.getByText('Whole stored history').nextElementSibling).toHaveTextContent('Percentile 62.0, median 21.40')
    expect(pe.getByText('10 years').nextElementSibling).toHaveTextContent('Percentile 64.8, median 22.10')
    expect(pe.getByText('5 years').nextElementSibling).toHaveTextContent('Percentile 40.5, median 22.75')
    expect(pe.getByText('Day of 20 Nov 2026 · NSE Indices')).toBeInTheDocument()
    expect((await figureTile('NIFTY 50 P/B')).getByRole('button', { name: /P\/B 3.61/ })).toBeInTheDocument()
    expect((await figureTile('NIFTY 50 Dividend yield')).getByRole('button', { name: /Dividend yield 1.28%/ })).toBeInTheDocument()
    const found = await card()
    expect(found.getByText(/3712 days stored, 21 Nov 2011 to 20 Nov 2026/)).toBeInTheDocument()
    expect(found.getByText(/Last upload/)).toHaveTextContent(
      'Last upload 21 Nov 2026, 10:00 IST: NIFTY 50_PE_2026.csv, 21 Nov 2025 to 20 Nov 2026: 248 added, 0 revised, 1 unchanged, 1 line rejected.',
    )
    expect(found.getByRole('link', { name: 'NIFTY 50_PE_2026.csv' })).toHaveAttribute('href', '/api/raw-artifacts/81/content')
    expect(found.getByText('Line 7 has no P/E:', { exact: false })).toBeInTheDocument()
  })

  it('opens the working behind the P/E: the counts, the formula and the median pair', async () => {
    const user = userEvent.setup()
    stubApi(VALUATION)
    renderApp('/market')

    await user.click((await figureTile('NIFTY 50 P/E')).getByRole('button', { name: /P\/E 22.45/ }))
    const drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('NIFTY 50 P/E against its own history')).toBeInTheDocument()
    expect(drawer.getByText('Percentile over the 3712 stored days')).toBeInTheDocument()
    expect(drawer.getByText('(2300 + 2 ÷ 2) ÷ 3712 × 100')).toBeInTheDocument()
    expect(drawer.getByText('(1600 + 3 ÷ 2) ÷ 2470 × 100')).toBeInTheDocument()
    expect(drawer.getByText('(22.74 + 22.76) ÷ 2')).toBeInTheDocument()
    expect(drawer.getByText('Median 22.75')).toBeInTheDocument()
    expect(drawer.getByText('P/E on 20 Nov 2026')).toBeInTheDocument()
    expect(drawer.getByText(/uploaded as NIFTY 50_PE_2026.csv \(#81\)/)).toBeInTheDocument()
    expect(drawer.getByRole('link', { name: 'niftyindices.com, Reports, Historical Data' })).toBeInTheDocument()
  })

  it('says a window the history does not reach is not stored, and a stale latest day with its date', async () => {
    const user = userEvent.setup()
    stubApi(SHORT_VALUATION)
    renderApp('/market')

    const pe = await figureTile('NIFTY 50 P/E')
    expect(pe.getByText('10 years').nextElementSibling).toHaveTextContent('Not stored that far back')
    expect((await card()).getByText(/latest stored day is 13 Nov 2026, 8 days ago/)).toBeInTheDocument()
    await user.click(pe.getByRole('button', { name: /P\/E 22.45/ }))
    const drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText(/10 years: The stored history starts on 17 Nov 2026/)).toBeInTheDocument()
  })

  it('uploads several files one after another and lists each outcome with its rejected lines', async () => {
    const user = userEvent.setup()
    const sent: { name: string | null; body: string; type: string | null }[] = []
    stubApi(EMPTY_VALUATION, async (request) => {
      const name = new URL(request.url).searchParams.get('file_name')
      sent.push({ name, body: await request.text(), type: request.headers.get('content-type') })
      if (name === 'bad.csv') return json({ detail: 'no header with a Date and a P/E column in the first 10 lines' }, 422)
      const uploaded: ValuationUploaded = { ...UPLOAD, file: { ...UPLOAD.file, name: name ?? '' }, header: ['Date', 'P/E'] }
      return json(uploaded, 201)
    })
    renderApp('/market')

    const found = await card()
    await user.upload(await found.findByLabelText('P/E CSV files'), [
      new File(['Date,P/E\n20-Nov-2026,22.45\n'], '2026.csv', { type: 'text/csv' }),
      new File(['x'], 'bad.csv', { type: 'text/csv' }),
    ])
    await user.click(found.getByRole('button', { name: 'Upload' }))

    const results = within(await found.findByRole('list', { name: 'Upload results' }))
    expect(await results.findByRole('alert')).toHaveTextContent('no header with a Date and a P/E column')
    expect(results.getByText(/^Loaded 2026.csv/)).toHaveTextContent(
      'Loaded 2026.csv, 21 Nov 2025 to 20 Nov 2026: 248 added, 0 revised, 1 unchanged, 1 line rejected.',
    )
    expect(results.getByText('Rejected lines in 2026.csv')).toBeInTheDocument()
    expect(sent.map((item) => item.name)).toEqual(['2026.csv', 'bad.csv'])
    expect(sent[0]).toEqual({ name: '2026.csv', body: 'Date,P/E\n20-Nov-2026,22.45\n', type: 'text/csv' })
  })

  it('refuses a file over 1 MiB without sending it', async () => {
    const user = userEvent.setup()
    const fetchMock = stubApi(EMPTY_VALUATION, () => json(UPLOAD, 201))
    renderApp('/market')

    const found = await card()
    await user.upload(await found.findByLabelText('P/E CSV files'), new File([new Uint8Array(1024 * 1024 + 1)], 'large.csv', { type: 'text/csv' }))
    await user.click(found.getByRole('button', { name: 'Upload' }))

    expect(await found.findByRole('alert')).toHaveTextContent('large.csv is larger than 1 MiB')
    expect(fetchMock.mock.calls.some(([request]) => request.method === 'POST')).toBe(false)
  })
})
