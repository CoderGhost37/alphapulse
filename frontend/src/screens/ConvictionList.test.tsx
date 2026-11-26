import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { convictionStock, fundConviction, fundPicks } from '../test/picks'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

/** Answers the picks, the conviction list and one stock's schemes, and records each path read. */
function stub(conviction: unknown = fundConviction(), status = 200, stock: unknown = convictionStock()) {
  const reads: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      reads.push(`${url.pathname}${url.search}`)
      if (url.pathname === '/api/picks') return json(fundPicks())
      if (url.pathname === '/api/picks/conviction') return json(conviction, status)
      if (url.pathname.startsWith('/api/picks/conviction/')) return json(stock)
      return json({})
    }),
  )
  return reads
}

function rowOf(name: string) {
  const row = screen.getByText(name).closest('tr')
  if (!row) throw new Error(`No row for ${name}`)
  return within(row)
}

describe('Bought more', () => {
  it('loads only when its tab opens, for the month shown', async () => {
    const user = userEvent.setup()
    const reads = stub()
    renderApp('/picks')
    const tabs = within(await screen.findByRole('navigation', { name: 'Fund lists' }))
    expect(reads.some((path) => path.startsWith('/api/picks/conviction'))).toBe(false)

    await user.click(tabs.getByRole('link', { name: 'Bought more' }))

    expect(await screen.findByRole('table', { name: 'Stocks funds bought more of in October 2026' })).toBeInTheDocument()
    expect(reads).toContain('/api/picks/conviction?month=2026-10')
  })

  it('shows what was compared and each stock’s buying schemes, points and largest buy', async () => {
    stub()
    renderApp('/picks?list=conviction')
    expect(await screen.findByText('Compared 580 of 589 equity schemes with September 2026. Not compared: Carnelian, Choice.')).toBeInTheDocument()
    const airtel = rowOf('Bharti Airtel Limited')
    expect(airtel.getByText('78 of 310 holders')).toBeInTheDocument()
    expect(airtel.getByText('32 fund houses, 9 sectoral or thematic')).toBeInTheDocument()
    expect(airtel.getByText('12 also bought more in September, longest run at least 4 months')).toBeInTheDocument()
    expect(airtel.getByText('+93.12 pp')).toBeInTheDocument()
    expect(airtel.getByText('Quant Multi Cap Fund, 1.49% to 8.78%')).toBeInTheDocument()
    expect(airtel.getByText('41')).toBeInTheDocument()
    expect(airtel.getByText('Yes')).toBeInTheDocument()
    expect(screen.getByText(/makes a conviction buy when it held a stock/)).toBeInTheDocument()
  })

  it('says the list never changes what Today says, and explains points added', async () => {
    stub()
    renderApp('/picks?list=conviction')
    expect(await screen.findByText('This list is for information only. It never changes what Today tells you to buy or sell.')).toBeInTheDocument()
    expect(
      await screen.findByText(
        "Points added: how far the stock's share of each buying scheme rose in October 2026, added up across those schemes, in percentage points (pp): 5% to 7% is 2 pp. Only schemes that held the stock the month before and bought more of its shares count.",
      ),
    ).toBeInTheDocument()
  })

  it('opens a row to show every compared scheme’s before and after', async () => {
    const user = userEvent.setup()
    stub()
    renderApp('/picks?list=conviction')
    const opener = await screen.findByRole('button', { name: 'Bharti Airtel Limited' })
    expect(opener).toHaveAttribute('aria-expanded', 'false')

    await user.click(opener)

    expect(opener).toHaveAttribute('aria-expanded', 'true')
    const schemes = await screen.findByRole('table', { name: '1 of 2 compared schemes that hold Bharti Airtel Limited bought more' })
    const quant = within(within(schemes).getByText('Quant Multi Cap Fund').closest('tr')!)
    expect(quant.getByText('quant · Multi Cap')).toBeInTheDocument()
    expect(quant.getByText('Bought more')).toBeInTheDocument()
    expect(quant.getByText('1.49%')).toBeInTheDocument()
    expect(quant.getByText('8.78%')).toBeInTheDocument()
    expect(quant.getByText('+7.29 pp')).toBeInTheDocument()
    expect(quant.getByText('+405.4%')).toBeInTheDocument()
    expect(within(schemes).getByRole('columnheader', { name: 'Months running' })).toBeInTheDocument()
    expect(quant.getByText('3')).toBeInTheDocument()
    expect(within(within(schemes).getByText('HDFC Flexi Cap Fund').closest('tr')!).getByText('Sold out')).toBeInTheDocument()

    await user.click(opener)
    expect(screen.queryByRole('table', { name: /compared schemes that hold/ })).not.toBeInTheDocument()
  })

  it('says nothing of the month before when no buying scheme bought more then', async () => {
    const listed = fundConviction()
    stub({ ...listed, stocks: listed.stocks.map((row) => ({ ...row, repeat_buying: 0, longest_streak: null })) })
    renderApp('/picks?list=conviction')
    await screen.findByText('Bharti Airtel Limited')
    const airtel = rowOf('Bharti Airtel Limited')
    expect(airtel.getByText('78 of 310 holders')).toBeInTheDocument()
    expect(airtel.queryByText(/also bought more/)).not.toBeInTheDocument()
  })

  it('says at least when a scheme’s run may have started before the months on file', async () => {
    const user = userEvent.setup()
    const stock = convictionStock()
    stub(fundConviction(), 200, {
      ...stock,
      schemes: stock.schemes.map((row) => (row.conviction ? { ...row, streak: { months: 2, may_be_longer: true } } : row)),
    })
    renderApp('/picks?list=conviction')
    await user.click(await screen.findByRole('button', { name: 'Bharti Airtel Limited' }))
    const schemes = await screen.findByRole('table', { name: /compared schemes that hold Bharti Airtel Limited/ })
    expect(within(within(schemes).getByText('Quant Multi Cap Fund').closest('tr')!).getByText('At least 2')).toBeInTheDocument()
  })

  it('leaves out the holdings column while the portfolio is locked', async () => {
    const locked = fundConviction()
    stub({ ...locked, stocks: locked.stocks.map((row) => ({ ...row, held: null })) })
    renderApp('/picks?list=conviction')
    await screen.findByRole('table', { name: 'Stocks funds bought more of in October 2026' })
    expect(screen.queryByRole('columnheader', { name: 'You hold it' })).not.toBeInTheDocument()
  })

  it('says so when no scheme changes are stored for the month', async () => {
    stub({ detail: 'No fund scheme changes are stored for 2026-10.' }, 404)
    renderApp('/picks?list=conviction')
    expect(await screen.findByText('No scheme by scheme changes are stored for October 2026, so this list cannot be shown for it.')).toBeInTheDocument()
    expect(screen.getByText('This list is for information only. It never changes what Today tells you to buy or sell.')).toBeInTheDocument()
    expect(screen.queryByText(/^Points added:/)).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
