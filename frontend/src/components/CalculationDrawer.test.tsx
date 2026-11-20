import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CalculationDrawer, HowCalculated, type Calculation } from './CalculationDrawer'

// A fixture for the component's contract. It is not data the app ever shows.
const calculation: Calculation = {
  title: 'Example figure',
  result: { label: 'Result', value: '₹300.00' },
  formula: 'result = quantity × price',
  inputs: [
    { name: 'Quantity', value: '3', source: 'Lot ledger', asOf: '2026-11-14' },
    {
      name: 'Price',
      value: '₹100.00',
      source: 'Example feed',
      asOf: '2026-11-15T09:59:58Z',
      stale: true,
    },
  ],
  steps: [
    { description: 'Multiply', expression: '3 × 100.00', result: '300.00' },
    { description: 'Round to the paisa', result: '₹300.00' },
  ],
}

describe('CalculationDrawer', () => {
  it('shows nothing while closed', () => {
    render(<CalculationDrawer calculation={calculation} open={false} onClose={() => {}} />)
    expect(screen.queryByText('Formula')).not.toBeInTheDocument()
  })

  it('shows the formula, every input with source and IST as-of time, and the steps', () => {
    render(<CalculationDrawer calculation={calculation} open onClose={() => {}} />)
    const dialog = screen.getByRole('dialog', { name: 'How was this calculated' })

    expect(within(dialog).getByText('result = quantity × price')).toBeInTheDocument()
    expect(within(dialog).getByText('Lot ledger, as of 14 Nov 2026')).toBeInTheDocument()
    expect(within(dialog).getByText(/Example feed, as of 15 Nov 2026, 15:29 IST/)).toBeInTheDocument()
    expect(within(dialog).getByText('3 × 100.00')).toBeInTheDocument()
    expect(within(dialog).getAllByRole('listitem').length).toBeGreaterThanOrEqual(4)
  })

  it('links the sources a figure rests on, and has no sources section without them', () => {
    const { unmount } = render(<CalculationDrawer calculation={calculation} open onClose={() => {}} />)
    expect(screen.queryByText('Sources')).not.toBeInTheDocument()
    unmount()
    const sourced = { ...calculation, references: [{ label: 'Example rule page', href: 'https://example.org/rule', detail: 'Verified 20 Nov 2026' }] }
    render(<CalculationDrawer calculation={sourced} open onClose={() => {}} />)
    expect(screen.getByRole('link', { name: 'Example rule page' })).toHaveAttribute('href', 'https://example.org/rule')
    expect(screen.getByText('Verified 20 Nov 2026')).toBeInTheDocument()
  })

  it('marks a stale input', () => {
    render(<CalculationDrawer calculation={calculation} open onClose={() => {}} />)
    expect(screen.getByText('Stale')).toBeInTheDocument()
  })

  it('reports a close request', async () => {
    const onClose = vi.fn()
    render(<CalculationDrawer calculation={calculation} open onClose={onClose} />)
    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalled()
  })

  it('opens from its trigger button', async () => {
    render(<HowCalculated calculation={calculation} />)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /how was this calculated/i }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})
