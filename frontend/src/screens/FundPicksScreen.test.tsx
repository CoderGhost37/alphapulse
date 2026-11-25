import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { FundPicks } from '../api/picks'
import { fundPicks, OCTOBER } from '../test/picks'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

/** Answers each picks read in turn, and records the month each one asked for. */
function stubPicks(...answers: (FundPicks | Response)[]) {
  const months: (string | null)[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/picks') {
        months.push(url.searchParams.get('month'))
        const answer = answers.length > 1 ? answers.shift() : answers[0]
        return answer instanceof Response ? answer : json(answer)
      }
      return json({})
    }),
  )
  return months
}

function rowOf(name: string) {
  const cell = screen.getByText(name)
  const row = cell.closest('tr')
  if (!row) throw new Error(`No row for ${name}`)
  return within(row)
}

describe('Fund picks', () => {
  it('shows the month, how the list is made and the top list', async () => {
    stubPicks(fundPicks())
    renderApp('/picks')
    expect(await screen.findByRole('table', { name: 'October 2026 top 4 stocks' })).toBeInTheDocument()
    expect(screen.getByText(/472 of 480 schemes read, 465 of them compared with September 2026\./)).toBeInTheDocument()
    const method = within(screen.getByRole('region', { name: 'How this list is made' }))
    expect(method.getByText('Every order is at the market, about the last close.')).toBeInTheDocument()

    const icici = rowOf('ICICI Bank')
    expect(icici.getByText('10.00%')).toBeInTheDocument()
    expect(icici.getByText('₹1,402')).toBeInTheDocument()
    expect(icici.getByText('↑ 1')).toBeInTheDocument()
    expect(icici.getByText('No')).toBeInTheDocument()
    expect(icici.getByText('234')).toBeInTheDocument()
    expect(icici.getByText('46')).toBeInTheDocument()
    expect(icici.getByText('31')).toBeInTheDocument()
    expect(rowOf('HDFC Bank').getByText('↓ 1')).toBeInTheDocument()
    expect(rowOf('HDFC Bank').getByText('Yes')).toBeInTheDocument()
    expect(rowOf('Bharti Airtel').getByText('Same')).toBeInTheDocument()
    expect(rowOf('Reliance Industries').getByText('New')).toBeInTheDocument()
    expect(rowOf('Reliance Industries').getByText('–')).toBeInTheDocument()
    const headers = screen.getAllByRole('columnheader').map((header) => header.textContent)
    expect(headers).toEqual(expect.arrayContaining(['Schemes that bought', 'Schemes that sold']))
    expect(headers).not.toContain('Bought more')
    expect(screen.getByText(/Schemes that bought and schemes that sold count the schemes that bought or sold shares of each stock in October\./)).toBeInTheDocument()
  })

  it('switches lists from tabs that mark the current one', async () => {
    const user = userEvent.setup()
    stubPicks(fundPicks({ entered: [] }))
    renderApp('/picks')
    const tabs = within(await screen.findByRole('navigation', { name: 'Fund lists' }))
    expect(tabs.getAllByRole('link').map((tab) => tab.textContent)).toEqual(['Top 4', 'Most bought', 'Most sold', 'New and dropped', 'Bought more'])
    expect(tabs.getByRole('link', { name: 'Top 4' })).toHaveAttribute('aria-current', 'page')

    await user.click(tabs.getByRole('link', { name: 'Most bought' }))
    expect(tabs.getByRole('link', { name: 'Most bought' })).toHaveAttribute('aria-current', 'page')
    expect(tabs.getByRole('link', { name: 'Top 4' })).not.toHaveAttribute('aria-current')
    expect(screen.getByRole('table', { name: 'Stocks most funds bought in October' })).toBeInTheDocument()
    expect(rowOf('Kotak Mahindra Bank').getByText('42')).toBeInTheDocument()

    await user.click(tabs.getByRole('link', { name: 'Most sold' }))
    const infosys = rowOf('Infosys')
    expect(infosys.getByText('15')).toBeInTheDocument()
    expect(infosys.getByText('38')).toBeInTheDocument()
    expect(infosys.getByText('53')).toBeInTheDocument()

    await user.click(tabs.getByRole('link', { name: 'New and dropped' }))
    expect(screen.getByText('No stock joined the list in October.')).toBeInTheDocument()
    expect(rowOf('Tata Steel').getByText('22')).toBeInTheDocument()
    expect(rowOf('Tata Steel').getByText('27')).toBeInTheDocument()
  })

  it('says when a newer month covers too few schemes to use', async () => {
    stubPicks(fundPicks({ newer_month: { ...OCTOBER, month: '2026-11', previous_month: '2026-10', schemes_read: 300 } }))
    renderApp('/picks')
    expect(await screen.findByText('November 2026 is in, but covers only 300 of 480 schemes, so the October 2026 list stands.')).toBeInTheDocument()
  })

  it('reads another stored month from the month select', async () => {
    const user = userEvent.setup()
    const september = fundPicks({ month: { ...OCTOBER, month: '2026-09', previous_month: '2026-08' } })
    const months = stubPicks(fundPicks(), september)
    renderApp('/picks')
    const select = await screen.findByRole('combobox', { name: 'Month' })
    await user.selectOptions(select, 'September 2026')
    expect(await screen.findByRole('table', { name: 'September 2026 top 4 stocks' })).toBeInTheDocument()
    expect(months).toEqual([null, '2026-09'])
  })

  it('shows no month select with one stored month', async () => {
    stubPicks(fundPicks({ months: ['2026-10'] }))
    renderApp('/picks')
    await screen.findByRole('table')
    expect(screen.queryByRole('combobox', { name: 'Month' })).not.toBeInTheDocument()
  })

  it('says plainly when no fund list has been loaded', async () => {
    stubPicks(json({ detail: 'No month of fund holdings is stored that covers enough schemes.' }, 404))
    renderApp('/picks')
    expect(await screen.findByText('The first month of fund holdings has not been loaded yet. The list appears here once it is.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('keeps the page when the read fails and reads again on request', async () => {
    const user = userEvent.setup()
    stubPicks(json({ detail: 'boom' }, 500), fundPicks())
    renderApp('/picks')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The fund list could not be loaded (HTTP 500).')
    expect(screen.getByRole('heading', { level: 1, name: 'Fund picks' })).toBeInTheDocument()
    await user.click(within(alert).getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('table', { name: 'October 2026 top 4 stocks' })).toBeInTheDocument()
  })
})
