import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Change } from './Change'

describe('Change', () => {
  it('shows a gain with a plus sign, an up arrow and the word Up', () => {
    const { container } = render(<Change kind="inr" value="1240.5" />)
    expect(container).toHaveTextContent('Up ▲+₹1,240.50')
    expect(screen.getByText('Up')).toHaveClass('sr-only')
  })

  it('shows a loss with a minus sign, a down arrow and the word Down', () => {
    const { container } = render(<Change kind="percent" value="-0.8" />)
    expect(container).toHaveTextContent('Down ▼−0.80%')
  })

  it('shows a percent to the places asked for, and two by default', () => {
    const { container, rerender } = render(<Change kind="percent" value="62" decimals={1} />)
    expect(container).toHaveTextContent('Up ▲+62.0%')
    rerender(<Change kind="percent" value="62" />)
    expect(container).toHaveTextContent('Up ▲+62.00%')
  })

  it('shows no arrow and no sign for a flat value', () => {
    const { container } = render(<Change kind="inr" value="-0.004" />)
    expect(container).toHaveTextContent('Unchanged ₹0.00')
    expect(container).not.toHaveTextContent('▲')
    expect(container).not.toHaveTextContent('▼')
  })

  it('shows a net amount in crore of rupees', () => {
    const { container } = render(<Change kind="crore" value="-4859.80" />)
    expect(container).toHaveTextContent('Down ▼−₹4,859.80 Cr')
  })

  it('shows a change in a Z-score signed to two places', () => {
    const { container } = render(<Change kind="z" value="-1.5000" />)
    expect(container).toHaveTextContent('Down ▼−1.50')
  })

  it('shows a difference of two percentages in percentage points', () => {
    const { container } = render(<Change kind="points" value="2.2200" />)
    expect(container).toHaveTextContent('Up ▲+2.22 pp')
  })
})
