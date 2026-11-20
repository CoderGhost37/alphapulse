import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { BoardState, CandidateBoard, CandidateDetail } from '../api/candidates'
import type { SourceDocument } from '../api/documents'
import type { Consensus, Report } from '../api/reports'
import { renderApp } from '../test/renderApp'

const ISIN = 'INEBHG01'
const RUN = { id: 7, taken_at: '2026-11-20T15:18:00+05:30' }

function board(): CandidateBoard {
  const states: BoardState[] = ['screened', 'researching', 'candidate', 'watchlist', 'rejected']
  return { run: RUN, groups: states.map((state) => ({ state, rows: [] })) }
}

const DETAIL: CandidateDetail = {
  isin: ISIN,
  symbol: 'BHG',
  name: 'Bharat Gears Ltd',
  sector_code: 'capital_goods',
  sector_name: 'Capital goods',
  state: 'researching',
  candidate: {
    isin: ISIN,
    state: 'researching',
    run_id: RUN.id,
    started_at: '2026-11-20T16:00:00+05:30',
    changed_at: '2026-11-20T16:00:00+05:30',
    reject_reason: null,
  },
  thesis: null,
  thesis_updated_at: null,
  sector_newest: null,
  sector_started: null,
  score: { at: '2026-11-20T16:10:00+05:30', member: true, composite: null, partial: false, rank: null, ranked: 0 },
  screen: null,
}

function cite(page: number, quote: string) {
  return { parse_id: 31, page_number: page, quote, policy: 'quote-check/1', start: 0, end: quote.length }
}

const DOCUMENT = { id: 12, publisher: 'Example Securities', title: 'Bharat Gears initiation', published_on: '2026-11-18' }

function report(overrides: Partial<Report>): Report {
  return {
    id: 1,
    document: DOCUMENT,
    broker: 'Example Securities',
    report_date: '2026-11-18',
    rating: 'buy',
    rating_text: 'BUY',
    rating_citation: cite(1, 'Rating: BUY'),
    target_price: '1450.00000000',
    horizon_months: 12,
    target_citation: cite(1, 'Target price: Rs 1,450 (12 months)'),
    upside: '20.83',
    stale: false,
    estimates: [
      { fiscal_year: 2027, metric: 'revenue', value: '12450.5', unit: 'crore', citation: cite(2, 'Revenue') },
      { fiscal_year: 2027, metric: 'eps', value: '45.2', unit: 'rupees', citation: cite(2, 'EPS') },
      { fiscal_year: 2028, metric: 'revenue', value: '14320', unit: 'crore', citation: cite(2, 'Revenue') },
      { fiscal_year: 2028, metric: 'eps', value: '53.85', unit: 'rupees', citation: cite(2, 'EPS') },
    ],
    entered_at: '2026-11-20T16:20:00+05:30',
    changed_at: '2026-11-20T16:20:00+05:30',
    ...overrides,
  }
}

const CONSENSUS: Consensus = {
  isin: ISIN,
  today: '2026-11-20',
  current_from: '2026-05-20',
  close: { day: '2026-11-18', price: '1200.00000000' },
  reports: [
    report({}),
    report({
      id: 2,
      document: { ...DOCUMENT, id: 13, title: 'Older note' },
      broker: 'Other Broking',
      report_date: '2026-03-20',
      rating: 'hold',
      rating_text: 'Neutral',
      target_price: '1100.00000000',
      upside: '-8.33',
      stale: true,
      estimates: [],
    }),
  ],
  summary: {
    current: 1,
    ratings: [
      { rating: 'buy', count: 1 },
      { rating: 'add', count: 0 },
      { rating: 'hold', count: 0 },
      { rating: 'reduce', count: 0 },
      { rating: 'sell', count: 0 },
      { rating: 'not_rated', count: 0 },
    ],
    with_target: 1,
    median_target: '1450.00000000',
    upside: '20.83',
  },
}

const STORED: SourceDocument = {
  id: 12,
  publisher: 'Example Securities',
  title: 'Bharat Gears initiation',
  published_on: '2026-11-18',
  uploaded_at: '2026-11-20T16:00:00+05:30',
  may_send: false,
  file: { name: 'bhg.pdf', size_bytes: 2048, sha256: 'a'.repeat(64) },
  parse: { id: 31, parser: 'pdfium', parsed_at: '2026-11-20T16:00:00+05:30', page_count: 2, pages_without_text: 0 },
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(consensus: Consensus = CONSENSUS) {
  const writes: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/candidates') return json(board())
      if (key === `GET /api/candidates/${ISIN}`) return json(DETAIL)
      if (key === `GET /api/companies/${ISIN}/reports`) return json(consensus)
      if (key === 'GET /api/documents') return json({ documents: [STORED], next_before: null })
      if (key === 'POST /api/document-parses/31/pages/1/quote-check') {
        const { quote } = (await request.json()) as { quote: string }
        const found = quote === 'Rating: BUY'
        return json({
          document_id: 12,
          parse_id: 31,
          number: 1,
          policy: 'quote-check/1',
          result: found
            ? { status: 'found', message: 'Found.', excerpt: { start: 0, end: 11, before: '', match: quote, after: '' } }
            : {
                status: 'not_verified',
                reason: 'not_found',
                message: 'This text is not on the stored page as typed.',
                excerpt: null,
              },
        })
      }
      if (key === `POST /api/companies/${ISIN}/reports`) {
        writes.push({ key, body: await request.json() })
        return json(consensus, 201)
      }
      return new Response('not found', { status: 404 })
    }),
  )
  return { writes }
}

async function openSheet() {
  renderApp(`/candidates?isin=${ISIN}`)
  const sheet = within(await screen.findByRole('dialog', { name: 'Candidate' }))
  return within(await sheet.findByRole('region', { name: 'Research reports' }))
}

describe('Research reports in the candidate sheet', () => {
  it('shows the consensus of the uploads with the older report stale', async () => {
    stubApi()
    const section = await openSheet()

    expect(section.getByText(/A consensus of the reports you uploaded only/)).toBeInTheDocument()
    const summary = within(await section.findByLabelText('Consensus'))
    expect(summary.getByText(/1 of 2\. Reports dated before 20 May 2026 are stale/)).toBeInTheDocument()
    expect(summary.getByText('Buy 1')).toBeInTheDocument()
    expect(summary.getByText('₹1,450.00')).toBeInTheDocument()
    expect(summary.getByText(/\+20\.83%/)).toBeInTheDocument()
    expect(summary.getByText('₹1,200.00')).toBeInTheDocument()

    const reports = within(section.getByRole('list', { name: 'Reports, newest first' })).getAllByRole('listitem')
    expect(reports).toHaveLength(2)
    expect(within(reports[0]!).queryByText(/Stale/)).not.toBeInTheDocument()
    expect(within(reports[1]!).getByText('Stale, over 6 months old')).toBeInTheDocument()
    expect(within(reports[1]!).getByText(/Hold or neutral/)).toBeInTheDocument()

    const estimates = within(within(reports[0]!).getByRole('table'))
    expect(estimates.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual(['Estimate', 'FY27', 'FY28'])
    const revenue = estimates.getByRole('row', { name: /Revenue/ })
    expect(within(revenue).getAllByRole('cell').map((cell) => cell.textContent)).toEqual([
      '₹12,450.50 Cr',
      '₹14,320.00 Cr',
    ])
    const eps = estimates.getByRole('row', { name: /EPS/ })
    expect(within(eps).getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['₹45.20', '₹53.85'])
    expect(within(reports[0]!).getAllByRole('link', { name: 'p. 1' })[0]).toHaveAttribute(
      'href',
      '/sources?document=12&page=1',
    )
  })

  it('says when there is no close and no report', async () => {
    stubApi({
      ...CONSENSUS,
      close: null,
      reports: [],
      summary: { ...CONSENSUS.summary, current: 0, with_target: 0, median_target: null, upside: null },
    })
    const section = await openSheet()

    expect(await section.findByText('No report on this company yet.')).toBeInTheDocument()
    expect(section.getByText('No stored close, so no upside.')).toBeInTheDocument()
    expect(section.getByText('No current report has a target.')).toBeInTheDocument()
  })

  it('adds a report and shows a quote that fails its check beside the figure', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    const section = await openSheet()

    await user.click(await section.findByRole('button', { name: 'Add report' }))
    const form = within(section.getByRole('form', { name: 'Add report' }))
    await user.type(form.getByLabelText('Find the document by title or publisher'), 'bharat')
    await user.click(await form.findByRole('button', { name: /Bharat Gears initiation/ }))
    expect(form.getByText('Bharat Gears initiation')).toBeInTheDocument()
    expect(form.getByLabelText('Broker')).toHaveValue('Example Securities')
    expect(form.getByLabelText('Report date')).toHaveValue('2026-11-18')

    await user.type(form.getByLabelText('Broker’s word'), 'BUY')
    const rating = within(form.getByRole('group', { name: 'Rating' }))
    await user.type(rating.getByLabelText('PDF page'), '1')
    await user.type(rating.getByLabelText('Quote'), 'Rating: SELL')
    await user.click(rating.getByRole('button', { name: 'Check quote' }))
    expect(await rating.findByRole('status')).toHaveTextContent(
      'Could not verify on PDF page 1. This text is not on the stored page as typed.',
    )

    await user.clear(rating.getByLabelText('Quote'))
    await user.type(rating.getByLabelText('Quote'), 'Rating: BUY')
    expect(rating.queryByRole('status')).not.toBeInTheDocument()
    await user.click(rating.getByRole('button', { name: 'Check quote' }))
    expect(await rating.findByRole('status')).toHaveTextContent('Found on PDF page 1.')

    await user.type(form.getByLabelText('Price, ₹ per share'), '1450.50')
    const target = within(form.getByRole('group', { name: 'Target price' }))
    await user.type(target.getByLabelText('PDF page'), '1')
    await user.type(target.getByLabelText('Quote'), 'Target price: Rs 1,450.50')
    await user.click(form.getByRole('button', { name: 'Add estimate' }))
    const estimate = within(form.getByRole('group', { name: 'FY28 Revenue' }))
    await user.selectOptions(estimate.getByLabelText('Estimate'), 'eps')
    await user.type(estimate.getByLabelText('Value, ₹ per share'), '53.85')
    await user.type(estimate.getByLabelText('PDF page'), '2')
    await user.type(estimate.getByLabelText('Quote'), 'EPS (Rs) 45.20 53.85')
    await user.click(form.getByRole('button', { name: 'Save report' }))

    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]!.body).toEqual({
      document_id: 12,
      broker: 'Example Securities',
      report_date: '2026-11-18',
      rating: { word: 'BUY', bucket: null, citation: { parse_id: 31, page_number: 1, quote: 'Rating: BUY' } },
      target: {
        price: '1450.50',
        horizon_months: null,
        citation: { parse_id: 31, page_number: 1, quote: 'Target price: Rs 1,450.50' },
      },
      estimates: [
        {
          fiscal_year: 2028,
          metric: 'eps',
          value: '53.85',
          citation: { parse_id: 31, page_number: 2, quote: 'EPS (Rs) 45.20 53.85' },
        },
      ],
    })
    await waitFor(() => expect(section.queryByRole('form', { name: 'Add report' })).not.toBeInTheDocument())
  })

  it('names the figures that lack a page or a quote before asking the API', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    const section = await openSheet()

    await user.click(await section.findByRole('button', { name: 'Add report' }))
    const form = within(section.getByRole('form', { name: 'Add report' }))
    await user.click(await form.findByRole('button', { name: /Bharat Gears initiation/ }))
    await user.type(form.getByLabelText('Broker’s word'), 'BUY')
    await user.click(form.getByRole('button', { name: 'Add estimate' }))
    await user.click(form.getByRole('button', { name: 'Save report' }))

    expect(form.getByRole('alert')).toHaveTextContent('Give a PDF page and a quote for the rating, FY28 Revenue.')
    expect(writes).toEqual([])
  })

  it('refuses a price typed with commas and a horizon in words before asking the API', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    const section = await openSheet()

    await user.click(await section.findByRole('button', { name: 'Add report' }))
    const form = within(section.getByRole('form', { name: 'Add report' }))
    await user.click(await form.findByRole('button', { name: /Bharat Gears initiation/ }))
    await user.type(form.getByLabelText('Broker’s word'), 'BUY')
    for (const name of ['Rating', 'Target price']) {
      if (name === 'Target price') await user.type(form.getByLabelText('Price, ₹ per share'), '1,450')
      const group = within(form.getByRole('group', { name }))
      await user.type(group.getByLabelText('PDF page'), '1')
      await user.type(group.getByLabelText('Quote'), 'Some quote')
    }
    await user.click(form.getByRole('button', { name: 'Save report' }))
    expect(form.getByRole('alert')).toHaveTextContent('Type the target price as rupees without commas, such as 1450.50.')

    await user.clear(form.getByLabelText('Price, ₹ per share'))
    await user.type(form.getByLabelText('Price, ₹ per share'), '1450')
    await user.type(form.getByLabelText('Horizon, months'), '12m')
    await user.click(form.getByRole('button', { name: 'Save report' }))
    expect(form.getByRole('alert')).toHaveTextContent('Type the horizon as whole months, such as 12.')
    expect(writes).toEqual([])
  })
})
