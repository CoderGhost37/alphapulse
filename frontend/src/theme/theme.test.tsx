import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RouterProvider } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { createTestRouter } from '../router'

function renderApp() {
  render(<RouterProvider router={createTestRouter(['/'])} />)
}

describe('theme toggle', () => {
  it('starts dark and switches to light, then back', async () => {
    renderApp()
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')

    await userEvent.click(screen.getAllByRole('button', { name: 'Switch to light theme' })[0]!)
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')

    await userEvent.click(screen.getAllByRole('button', { name: 'Switch to dark theme' })[0]!)
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
  })

  it('remembers the choice for the next visit', async () => {
    renderApp()
    await userEvent.click(screen.getAllByRole('button', { name: 'Switch to light theme' })[0]!)
    expect(localStorage.getItem('alphapulse.theme')).toBe('light')
  })

  it('still switches when storage is blocked', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })
    renderApp()
    await userEvent.click(screen.getAllByRole('button', { name: 'Switch to light theme' })[0]!)
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')
    setItem.mockRestore()
  })

  it('picks up a theme the page set before it loaded', () => {
    document.documentElement.setAttribute('data-theme', 'light')
    renderApp()
    expect(screen.getAllByRole('button', { name: 'Switch to dark theme' }).length).toBeGreaterThan(0)
  })
})
