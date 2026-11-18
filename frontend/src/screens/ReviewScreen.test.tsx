import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Proposal } from '../api/extraction'
import { renderApp } from '../test/renderApp'

const OIL: Proposal = {
  id: 5,
  run_id: 2,
  document: { id: 7, publisher: 'International Monetary Fund', title: 'World Economic Outlook', published_on: null },
  parse_id: 11,
  title: 'Crude oil prices falling',
  geography: 'global',
  driver: 'commodity',
  direction: 'down',
  horizon: '6_to_18_months',
  stage: 'emerging',
  status: 'awaiting_review',
  reasons: [],
  theme_id: null,
  decided_at: null,
  quotes: [
    {
      page_number: 12,
      quote: 'Oil prices are projected to fall',
      result: 'found',
      excerpt: { start: 9, end: 41, before: 'In 2027, ', match: 'Oil prices are projected\r\nto fall', after: ' by 12%.' },
    },
  ],
  sectors: [
    { sector_code: 'autos', sector_name: 'Autos and auto components', positive: true, reason: 'Inferred: cheaper fuel.' },
    { sector_code: 'oil_gas', sector_name: 'Oil, gas and fuels', positive: false, reason: 'Inferred: lower prices.' },
  ],
}
const TABLE: Proposal = {
  ...OIL,
  id: 6,
  title: 'Fiscal deficit falling',
  status: 'auto_rejected',
  reasons: ['Quote 1 on page 5: partial'],
  quotes: [{ page_number: 5, quote: 'Revenue Deficit 564296', result: 'partial', excerpt: null }],
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

type Handler = (request: Request) => Response | Promise<Response>

function stubApi(writes: Record<string, Handler> = {}) {
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    const handler = writes[`${request.method} ${url.pathname}`]
    if (handler) return handler(request)
    if (url.pathname === '/api/extraction/proposals') {
      const status = url.searchParams.get('status')
      return json({ proposals: [OIL, TABLE].filter((p) => p.status === status) })
    }
    if (url.pathname === '/api/themes') {
      return json({
        today: '2026-11-18',
        themes: [{ id: 3, title: 'Oil', status: 'active' }],
      })
    }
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

describe('Review screen', () => {
  it('shows each waiting proposal with its stored excerpt, and the auto-rejected ones apart', async () => {
    stubApi()
    renderApp('/review')

    const item = within(await screen.findByRole('listitem', { name: 'Crude oil prices falling' }))
    expect(item.getByLabelText('Stored excerpt').textContent).toBe('In 2027, Oil prices are projected\nto fall by 12%.')
    expect(item.getByRole('link', { name: 'PDF page 12' })).toHaveAttribute('href', '/sources?document=7&page=12')
    expect(item.getByText('− Oil, gas and fuels')).toBeInTheDocument()
    const rejected = within(await screen.findByRole('region', { name: 'Auto-rejected' }))
    expect(rejected.getByText('Quote 1 on page 5: partial')).toBeInTheDocument()
  })

  it('accepts a proposal with the chosen strength and the sectors kept', async () => {
    const user = userEvent.setup()
    const fetchMock = stubApi({
      'POST /api/extraction/proposals/5/accept': () =>
        json({ proposal: { ...OIL, status: 'accepted', theme_id: 9 }, theme_id: 9, quotes_added: null }),
    })
    renderApp('/review')

    const item = within(await screen.findByRole('listitem', { name: 'Crude oil prices falling' }))
    await user.click(item.getByRole('button', { name: 'Accept as a new theme' }))
    const form = within(item.getByRole('form', { name: 'Accept as a new theme' }))
    await user.clear(form.getByLabelText('Title'))
    await user.type(form.getByLabelText('Title'), 'Crude oil falling')
    await user.selectOptions(form.getByLabelText('Strength'), '2')
    await user.click(form.getByRole('checkbox', { name: 'Oil, gas and fuels' }))
    await user.selectOptions(form.getByLabelText('Exposure for Autos and auto components'), '2')
    await user.click(form.getByRole('button', { name: 'Save theme' }))

    await waitFor(() => expect(sent(fetchMock, 'POST', '/api/extraction/proposals/5/accept')).toHaveLength(1))
    expect(await sent(fetchMock, 'POST', '/api/extraction/proposals/5/accept')[0]?.json()).toEqual({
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
      exposures: [{ sector_code: 'autos', exposure: 2, reason: 'Inferred: cheaper fuel.' }],
    })
  })

  it('adds a proposal to an existing theme, or rejects it', async () => {
    const user = userEvent.setup()
    const fetchMock = stubApi({
      'POST /api/extraction/proposals/5/add-to-theme': () =>
        json({ proposal: { ...OIL, status: 'added_to_theme', theme_id: 3 }, theme_id: 3, quotes_added: 1 }),
      'POST /api/extraction/proposals/5/reject': () =>
        json({ detail: 'This proposal is added to theme, so it cannot be decided again.' }, 409),
    })
    renderApp('/review')

    const item = within(await screen.findByRole('listitem', { name: 'Crude oil prices falling' }))
    await user.click(item.getByRole('button', { name: 'Reject' }))
    expect(await item.findByRole('alert')).toHaveTextContent('cannot be decided again')
    await user.click(item.getByRole('button', { name: 'Add to a theme' }))
    const form = within(item.getByRole('form', { name: 'Add to a theme' }))
    await user.selectOptions(await form.findByLabelText('Theme'), '3')
    await user.click(form.getByRole('button', { name: 'Add quotes' }))

    await waitFor(() => expect(sent(fetchMock, 'POST', '/api/extraction/proposals/5/add-to-theme')).toHaveLength(1))
    expect(await sent(fetchMock, 'POST', '/api/extraction/proposals/5/add-to-theme')[0]?.json()).toEqual({ theme_id: 3 })
  })
})
