import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { Button } from './Button'

describe('Button', () => {
  it('keeps its safe button type and disabled behavior', async () => {
    const user = userEvent.setup()
    const onClick = vi.fn()
    render(<Button disabled onClick={onClick}>Refresh</Button>)
    const button = screen.getByRole('button', { name: 'Refresh' })
    expect(button).toHaveAttribute('type', 'button')
    await user.click(button)
    expect(onClick).not.toHaveBeenCalled()
  })

  it('composes a link without a nested button or button-only attributes', () => {
    render(<Button asChild variant="primary"><a href="/research">Research</a></Button>)
    const link = screen.getByRole('link', { name: 'Research' })
    expect(link).toHaveAttribute('href', '/research')
    expect(link).not.toHaveAttribute('type')
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})
