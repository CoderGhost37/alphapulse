import { StrictMode, useState } from 'react'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { Sheet } from './Sheet'

function ControlledSheet({ onClose }: { onClose: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button onClick={() => setOpen(true)}>Open details</button>
      <button>Outside action</button>
      <Sheet open={open} onClose={() => { onClose(); setOpen(false) }} title="Details">
        <label>Note<input /></label>
        <button>Save note</button>
      </Sheet>
    </>
  )
}

describe('Sheet', () => {
  it('traps keyboard focus and restores the opener after Escape in StrictMode', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    render(<StrictMode><ControlledSheet onClose={onClose} /></StrictMode>)
    const opener = screen.getByRole('button', { name: 'Open details' })
    await user.click(opener)
    const dialog = screen.getByRole('dialog', { name: 'Details' })
    expect(within(dialog).getByRole('button', { name: 'Close' })).toHaveFocus()
    await user.tab({ shift: true })
    expect(within(dialog).getByRole('button', { name: 'Save note' })).toHaveFocus()
    await user.tab()
    expect(within(dialog).getByRole('button', { name: 'Close' })).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(opener).toHaveFocus())
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('dismisses through the close button and outside backdrop and can reopen', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    render(<StrictMode><ControlledSheet onClose={onClose} /></StrictMode>)
    const opener = screen.getByRole('button', { name: 'Open details' })
    await user.click(opener)
    await user.click(screen.getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(opener).toHaveFocus())
    await user.click(opener)
    const overlay = document.querySelector('[data-slot="sheet-overlay"]')
    expect(overlay).toBeInstanceOf(HTMLElement)
    if (!(overlay instanceof HTMLElement)) throw new Error('Sheet backdrop is missing')
    await user.click(overlay)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(opener).toHaveFocus())
    expect(onClose).toHaveBeenCalledTimes(2)
  })
})
