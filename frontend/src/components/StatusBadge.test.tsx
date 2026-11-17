import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StatusBadge, type Status } from './StatusBadge'

const WORDS: Record<Status, string> = {
  ok: 'OK',
  warning: 'Warning',
  error: 'Error',
  stale: 'Stale',
  estimated: 'Estimated',
  unreconciled: 'Unreconciled',
}

describe('StatusBadge', () => {
  it.each(Object.entries(WORDS) as [Status, string][])(
    'says %s in words and draws an icon, so colour is never the only cue',
    (status, word) => {
      const { container } = render(<StatusBadge status={status} />)
      expect(screen.getByText(word)).toBeInTheDocument()
      expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    },
  )

  it('lets a caller replace the word without losing the status', () => {
    render(<StatusBadge status="warning" label="Degraded" />)
    expect(screen.getByText('Degraded')).toHaveAttribute('data-status', 'warning')
    expect(screen.queryByText('Warning')).not.toBeInTheDocument()
  })

  it('gives each of the six statuses a different icon', () => {
    const shapes = new Set<string>()
    for (const status of Object.keys(WORDS) as Status[]) {
      const { container, unmount } = render(<StatusBadge status={status} />)
      shapes.add(container.querySelector('svg')!.getAttribute('class') ?? '')
      unmount()
    }
    expect(shapes.size).toBe(6)
  })
})
