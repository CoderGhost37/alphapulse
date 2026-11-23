import { QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { FUND_OWNERSHIP_URL } from '../api/fundOwnership'
import { createQueryClient } from '../api/queryClient'
import { FundOwnershipCard } from './FundOwnershipCard'

const ISIN = 'INE090A01021'
const OTHER = 'INE040A01034'

function snapshot(flow: number | null = -12) {
  return new Response(JSON.stringify({
    unit: 'INR_cr', month: '2025-10',
    data: {
      month: '2025-10', prev_month: '2025-09', cols: ['isin', 'cr', 'n_sch', 'flow'],
      rows: [[ISIN, 150, 2, flow], [OTHER, 50, 1, 0]],
    },
  }))
}

function card(isin = ISIN, symbol: string | null = 'ICICIBANK', client = createQueryClient()) {
  return {
    client,
    ...render(<QueryClientProvider client={client}><FundOwnershipCard isin={isin} symbol={symbol} /></QueryClientProvider>),
  }
}

describe('Fund ownership card', () => {
  it('only requests the public universe after Load and reuses it across companies', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(snapshot()))
    vi.stubGlobal('fetch', fetchMock)
    const first = card()
    expect(fetchMock).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Load ownership' }))
    expect(await screen.findByText('₹150.00 Cr')).toBeInTheDocument()
    expect(screen.getByText('75.00%')).toBeInTheDocument()
    expect(screen.getByText('#1')).toBeInTheDocument()
    expect(screen.getByText(/Positions as of Oct 2025/)).toBeInTheDocument()
    expect(screen.getByText('Estimated net flow vs Sep 2025')).toBeInTheDocument()
    expect(screen.getByText('−₹12.00 Cr')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(FUND_OWNERSHIP_URL, {
      signal: expect.any(AbortSignal), credentials: 'omit', referrerPolicy: 'no-referrer',
    })
    first.unmount()
    card(OTHER, 'HDFCBANK', first.client)
    expect(screen.getByText('₹50.00 Cr')).toBeInTheDocument()
    await act(async () => {
      window.dispatchEvent(new Event('focus'))
      window.dispatchEvent(new Event('online'))
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('keeps a successful dated snapshot when a manual refresh fails', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn().mockResolvedValueOnce(snapshot()).mockRejectedValue(new TypeError('CORS unavailable'))
    vi.stubGlobal('fetch', fetchMock)
    card()
    await user.click(screen.getByRole('button', { name: 'Load ownership' }))
    await screen.findByText('₹150.00 Cr')
    await user.click(screen.getByRole('button', { name: 'Refresh ownership' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The last loaded snapshot is still shown.')
    expect(screen.getByText('₹150.00 Cr')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('does not retry unavailable or malformed sources and keeps manual links usable', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn().mockResolvedValue(new Response('<html>unavailable</html>'))
    vi.stubGlobal('fetch', fetchMock)
    card()
    await user.click(screen.getByRole('button', { name: 'Load ownership' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Ownership could not be loaded.')
    expect(screen.getByRole('link', { name: 'MFScanner screener' })).toHaveAttribute('href', 'https://mfscanner.com/')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('disables duplicate loads while waiting and does not turn a missing ISIN into zero holdings', async () => {
    const user = userEvent.setup()
    let finish: ((response: Response) => void) | undefined
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise<Response>((resolve) => { finish = resolve })))
    card('INE002A01018')
    await user.click(screen.getByRole('button', { name: 'Load ownership' }))
    expect(screen.getByRole('button', { name: 'Loading ownership…' })).toBeDisabled()
    await act(async () => { finish?.(snapshot()) })
    expect(await screen.findByText('This snapshot has no record for this ISIN.')).toBeInTheDocument()
    expect(screen.queryByText('₹0.00 Cr')).not.toBeInTheDocument()
  })

  it.each([[0, '₹0.00 Cr'], [null, 'Unknown']])('distinguishes flow %s from missing data', async (flow, expected) => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(snapshot(flow))))
    card()
    await user.click(screen.getByRole('button', { name: 'Load ownership' }))
    const label = await screen.findByText('Estimated net flow vs Sep 2025')
    const figure = label.closest('div')
    if (figure === null) throw new Error('Flow figure missing')
    expect(within(figure).getByText(expected)).toBeInTheDocument()
  })

  it('encodes symbols, provides a no-symbol screener fallback, and suppresses referrers on source links', () => {
    const first = card(ISIN, 'M&M')
    expect(screen.getByRole('link', { name: 'Abundance company lookup' }))
      .toHaveAttribute('href', 'https://mfcalc.getabundance.in/stocks-in-funds/M%26M')
    expect(screen.getByRole('link', { name: 'amcs.fund stock rankings' })).toHaveAttribute('href', 'https://amcs.fund/stocks')
    for (const link of screen.getAllByRole('link')) expect(link).toHaveAttribute('rel', 'noreferrer')
    first.unmount()
    card(ISIN, null)
    expect(screen.getByRole('link', { name: 'Abundance stock screener' }))
      .toHaveAttribute('href', 'https://mfcalc.getabundance.in/stocks-in-funds')
  })
})
