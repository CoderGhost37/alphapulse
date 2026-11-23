import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { renderApp } from '../test/renderApp'

describe('theme toggle', () => {
  it('starts light and switches to dark, then back', async () => {
    renderApp('/')
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')

    await userEvent.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')

    await userEvent.click(screen.getByRole('button', { name: 'Switch to light theme' }))
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')
  })

  it('remembers the choice for the next visit', async () => {
    renderApp('/')
    await userEvent.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
    expect(localStorage.getItem('alphapulse.theme')).toBe('dark')
  })

  it('still switches when storage is blocked', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })
    renderApp('/')
    await userEvent.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
    setItem.mockRestore()
  })

  it('picks up a theme the page set before it loaded', () => {
    document.documentElement.setAttribute('data-theme', 'dark')
    renderApp('/')
    expect(screen.getByRole('button', { name: 'Switch to light theme' })).toBeInTheDocument()
  })
})
