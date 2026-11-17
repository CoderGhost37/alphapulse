import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { LineChart } from './LineChart'

const POINTS = [
  { label: '2023', value: '9.19' },
  { label: '2024', value: '6.5' },
  { label: '2025', value: '7.56666179284244' },
]

describe('LineChart', () => {
  it('names the series for screen readers and labels the latest value', () => {
    render(<LineChart summary="Real GDP growth, IND, 2023 to 2025" points={POINTS} unit="% a year" />)

    expect(screen.getByRole('img', { name: 'Real GDP growth, IND, 2023 to 2025' })).toBeInTheDocument()
    expect(screen.getByText('7.57')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('reads values point by point from the keyboard, exact value first', async () => {
    const user = userEvent.setup()
    render(<LineChart summary="Real GDP growth" points={POINTS} unit="% a year" />)

    await user.tab()
    expect(screen.getByRole('status')).toHaveTextContent('7.566661792842442025 · % a year')

    await user.keyboard('{ArrowLeft}')
    expect(screen.getByRole('status')).toHaveTextContent('6.52024 · % a year')

    await user.keyboard('{Home}')
    expect(screen.getByRole('status')).toHaveTextContent('9.192023')

    await user.tab()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
