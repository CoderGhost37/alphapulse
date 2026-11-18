import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { SourceDocument } from '../api/documents'
import type { Evidence, Tailwind, Theme, ThemeDetail } from '../api/themes'
import { renderApp } from '../test/renderApp'

const IMF: SourceDocument = {
  id: 7,
  publisher: 'International Monetary Fund',
  title: 'World Economic Outlook',
  published_on: '2026-10-13',
  uploaded_at: '2026-11-18T10:00:00+05:30',
  may_send: false,
  file: { name: 'weo.pdf', size_bytes: 1000, sha256: 'a'.repeat(64) },
  parse: { id: 11, parser: 'pdf-text/1', parsed_at: '2026-11-18T10:00:00+05:30', page_count: 30, pages_without_text: 0 },
}

const CRUDE: Theme = {
  id: 3,
  title: 'Crude oil falling',
  geography: 'global',
  driver: 'commodity',
  direction: 'down',
  horizon: '6_to_18_months',
  stage: 'emerging',
  status: 'active',
  strength: 2,
  counted_strength: '1',
  review_by: '2026-11-01',
  review_state: 'overdue',
  created_at: '2026-08-01T10:00:00+05:30',
  reviewed_at: '2026-08-01T10:00:00+05:30',
  evidence_count: 1,
}
const MONSOON: Theme = {
  ...CRUDE,
  id: 4,
  title: 'Weak monsoon risk',
  geography: 'india',
  driver: 'weather',
  status: 'retired',
  strength: -1,
  counted_strength: '0',
  review_by: '2027-01-01',
  review_state: 'retired',
}
const QUOTE: Evidence = {
  id: 21,
  document: { id: 7, publisher: IMF.publisher, title: IMF.title, published_on: IMF.published_on },
  parse_id: 11,
  page_number: 12,
  quote: 'Oil prices are projected to fall',
  policy: 'quote-check/1',
  excerpt: { start: 9, end: 41, before: 'In 2027, ', match: 'Oil prices are projected\r\nto fall', after: ' by 12 percent.' },
  added_at: '2026-08-01T10:00:00+05:30',
}

const SECTORS = [
  { sector_code: 'banks', sector_name: 'Banks' },
  { sector_code: 'autos', sector_name: 'Autos and auto components' },
  { sector_code: 'oil_gas', sector_name: 'Oil, gas and fuels' },
]
const TAILWIND: Tailwind = {
  today: '2026-11-18',
  sectors: SECTORS.map((sector) => ({ ...sector, tailwind: '0', contributions: [] })),
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

type Handler = (request: Request) => Response | Promise<Response>

function stubApi(
  themes: Theme[],
  details: Record<number, ThemeDetail>,
  writes: Record<string, Handler> = {},
  tailwind: Tailwind = TAILWIND,
) {
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    const handler = writes[`${request.method} ${url.pathname}`]
    if (handler) return handler(request)
    if (request.method !== 'GET') return json({ detail: 'not found' }, 404)
    if (url.pathname === '/api/documents') return json({ documents: [IMF], next_before: null })
    if (url.pathname === '/api/themes') return json({ today: '2026-11-18', themes })
    if (url.pathname === '/api/themes/tailwind') return json(tailwind)
    const one = /^\/api\/themes\/(\d+)$/.exec(url.pathname)
    const found = one && details[Number(one[1])]
    if (found) return json(found)
    return json({ detail: 'not found' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function sent(fetchMock: ReturnType<typeof stubApi>, method: string, path: string): Request[] {
  return fetchMock.mock.calls
    .map(([request]) => request)
    .filter((request) => request.method === method && new URL(request.url).pathname === path)
}

describe('Themes screen', () => {
  it('lists themes with what each counts for today and flags lapsed reviews', async () => {
    stubApi([CRUDE, MONSOON], {})
    renderApp('/themes')

    const table = within(await screen.findByRole('region', { name: 'Themes' }))
    const crude = within(table.getByRole('row', { name: /Crude oil falling/ }))
    expect(crude.getByText('Commodity · Global · Down')).toBeInTheDocument()
    expect(crude.getByText('+1')).toBeInTheDocument()
    expect(crude.getByText('set +2')).toBeInTheDocument()
    expect(crude.getByText('Review overdue')).toBeInTheDocument()
    const monsoon = within(table.getByRole('row', { name: /Weak monsoon risk/ }))
    expect(monsoon.getByText('Retired')).toBeInTheDocument()
    expect(monsoon.getByText('set −1')).toBeInTheDocument()
  })

  it('enters a theme with its quote and opens it', async () => {
    const user = userEvent.setup()
    const created: ThemeDetail = {
      theme: { ...CRUDE, counted_strength: '2', review_state: 'current', review_by: '2027-02-18' },
      evidence: [QUOTE],
      exposures: [],
    }
    const fetchMock = stubApi([], { 3: created }, { 'POST /api/themes': () => json(created, 201) })
    renderApp('/themes')

    const form = within(await screen.findByRole('form', { name: 'Enter a theme' }))
    await user.type(form.getByLabelText('Title'), 'Crude oil falling')
    await user.selectOptions(form.getByLabelText('Driver'), 'commodity')
    await user.selectOptions(form.getByLabelText('Geography'), 'global')
    await user.selectOptions(form.getByLabelText('Direction'), 'down')
    await user.selectOptions(form.getByLabelText('Strength'), '2')
    await user.selectOptions(await form.findByLabelText('Document'), String(IMF.id))
    await user.clear(form.getByLabelText('PDF page'))
    await user.type(form.getByLabelText('PDF page'), '12')
    await user.type(form.getByLabelText('Quote'), 'Oil prices are projected to fall')
    await user.click(form.getByRole('button', { name: 'Save theme' }))

    const [request] = sent(fetchMock, 'POST', '/api/themes')
    expect(await request?.json()).toEqual({
      details: {
        title: 'Crude oil falling',
        geography: 'global',
        driver: 'commodity',
        direction: 'down',
        horizon: '6_to_18_months',
        stage: 'emerging',
      },
      strength: 2,
      review_by: null,
      evidence: { parse_id: 11, page_number: 12, quote: 'Oil prices are projected to fall' },
    })
    const card = within(await screen.findByRole('region', { name: 'Crude oil falling' }))
    const excerpt = card.getByLabelText('Stored excerpt')
    expect(excerpt.textContent).toBe('In 2027, Oil prices are projected\nto fall by 12 percent.')
    expect(card.getByRole('link', { name: 'PDF page 12' })).toHaveAttribute('href', '/sources?document=7&page=12')
  })

  it('shows why a quote was refused and keeps what was typed', async () => {
    const user = userEvent.setup()
    stubApi([], {}, {
      'POST /api/themes': () =>
        json({ detail: 'The quote was not verified on page 1. This text is not on the stored page as typed.' }, 422),
    })
    renderApp('/themes')

    const form = within(await screen.findByRole('form', { name: 'Enter a theme' }))
    await user.type(form.getByLabelText('Title'), 'Rates falling')
    await user.selectOptions(await form.findByLabelText('Document'), String(IMF.id))
    await user.type(form.getByLabelText('Quote'), 'Rates will fall')
    await user.click(form.getByRole('button', { name: 'Save theme' }))

    expect(await form.findByRole('alert')).toHaveTextContent('This text is not on the stored page as typed.')
    expect(form.getByLabelText('Title')).toHaveValue('Rates falling')
  })

  it('reviews a theme, retires it, and keeps the last quote', async () => {
    const user = userEvent.setup()
    const detail: ThemeDetail = { theme: CRUDE, evidence: [QUOTE], exposures: [] }
    const reviewed: ThemeDetail = {
      theme: { ...CRUDE, strength: 1, counted_strength: '1', review_state: 'current', review_by: '2027-02-18' },
      evidence: [QUOTE],
      exposures: [],
    }
    const retired: ThemeDetail = {
      theme: { ...reviewed.theme, status: 'retired', counted_strength: '0', review_state: 'retired' },
      evidence: [QUOTE],
      exposures: [],
    }
    const fetchMock = stubApi([CRUDE], { 3: detail }, {
      'POST /api/themes/3/review': () => json(reviewed),
      'PUT /api/themes/3/status': () => json(retired),
    })
    renderApp('/themes?theme=3')

    const card = within(await screen.findByRole('region', { name: 'Crude oil falling' }))
    expect(card.getByText('Counts as today', { selector: 'dt' }).nextElementSibling).toHaveTextContent('+1')
    expect(card.getByRole('button', { name: 'Remove quote' })).toBeDisabled()

    const review = within(card.getByRole('form', { name: 'Review' }))
    await user.selectOptions(review.getByLabelText('Strength'), '1')
    await user.click(review.getByRole('button', { name: 'Save review' }))
    expect(await review.findByRole('status')).toHaveTextContent('Review again by 18 Feb 2027.')
    expect(await sent(fetchMock, 'POST', '/api/themes/3/review')[0]?.json()).toEqual({ strength: 1, review_by: null })

    await user.click(card.getByRole('button', { name: 'Retire' }))
    expect(await sent(fetchMock, 'PUT', '/api/themes/3/status')[0]?.json()).toEqual({ status: 'retired' })
    await waitFor(() => expect(card.getByRole('button', { name: 'Reopen' })).toBeInTheDocument())
    expect(card.queryByRole('form', { name: 'Review' })).not.toBeInTheDocument()
  })

  it('sets a sector exposure with its reason', async () => {
    const user = userEvent.setup()
    const power = {
      sector_code: 'oil_gas',
      sector_name: 'Oil, gas and fuels',
      exposure: -2,
      reason: 'Upstream earns less',
      updated_at: '2026-11-18T10:00:00+05:30',
    }
    const detail: ThemeDetail = { theme: CRUDE, evidence: [QUOTE], exposures: [power] }
    const exposed: ThemeDetail = {
      ...detail,
      exposures: [
        {
          sector_code: 'autos',
          sector_name: 'Autos and auto components',
          exposure: 2,
          reason: 'Cheaper fuel lifts demand',
          updated_at: '2026-11-18T10:00:00+05:30',
        },
      ],
    }
    const fetchMock = stubApi([CRUDE], { 3: detail }, { 'PUT /api/themes/3/exposures/autos': () => json(exposed) })
    renderApp('/themes?theme=3')

    const card = within(await screen.findByRole('region', { name: 'Crude oil falling' }))
    const form = within(card.getByRole('form', { name: 'Set an exposure' }))
    await form.findByRole('option', { name: 'Autos and auto components' })
    await user.selectOptions(form.getByLabelText('Sector'), 'oil_gas')
    expect(form.getByLabelText('Reason')).toHaveValue('Upstream earns less')
    expect(form.getByRole('button', { name: 'Replace exposure' })).toBeInTheDocument()
    await user.selectOptions(form.getByLabelText('Sector'), 'autos')
    expect(form.getByLabelText('Reason')).toHaveValue('')
    expect(form.getByLabelText('Exposure')).toHaveValue('1')
    await user.selectOptions(form.getByLabelText('Exposure'), '2')
    await user.type(form.getByLabelText('Reason'), 'Cheaper fuel lifts demand')
    await user.click(form.getByRole('button', { name: 'Save exposure' }))

    expect(await sent(fetchMock, 'PUT', '/api/themes/3/exposures/autos')[0]?.json()).toEqual({
      exposure: 2,
      reason: 'Cheaper fuel lifts demand',
    })
    const table = within(await card.findByRole('region', { name: 'Sectors Crude oil falling moves' }))
    const row = within(table.getByRole('row', { name: /Autos and auto components/ }))
    expect(row.getByText('+2')).toBeInTheDocument()
    expect(row.getByText('Cheaper fuel lifts demand')).toBeInTheDocument()
  })

  it('shows each sector tailwind with the terms that make it up', async () => {
    stubApi([CRUDE], {}, {}, {
      today: '2026-12-02',
      sectors: [
        {
          sector_code: 'autos',
          sector_name: 'Autos and auto components',
          tailwind: '3.5',
          contributions: [
            { theme_id: 3, title: 'Crude oil falling', counted_strength: '2', exposure: 2, contribution: '4' },
            { theme_id: 5, title: 'Rates rising', counted_strength: '-0.5', exposure: 1, contribution: '-0.5' },
          ],
        },
        { sector_code: 'banks', sector_name: 'Banks', tailwind: '0', contributions: [] },
      ],
    })
    renderApp('/themes')

    const table = within(await screen.findByRole('region', { name: 'Macro tailwind by sector' }))
    const autos = within(await table.findByRole('row', { name: /Autos and auto components/ }))
    expect(autos.getByText('+3.5')).toBeInTheDocument()
    expect(autos.getByText('Crude oil falling: +2 × +2 = +4')).toBeInTheDocument()
    expect(autos.getByText('Rates rising: −0.5 × +1 = −0.5')).toBeInTheDocument()
    const banks = within(table.getByRole('row', { name: /Banks/ }))
    expect(banks.getByText('No active theme')).toBeInTheDocument()
  })
})
