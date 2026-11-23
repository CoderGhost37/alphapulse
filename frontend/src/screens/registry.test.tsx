import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { renderApp } from '../test/renderApp'
import { NAV_GROUPS, SCREENS } from './registry'

describe('screen registry', () => {
  it('lists every v1 screen from the plan exactly once', () => {
    expect(SCREENS.map((s) => s.label).sort()).toEqual(
      [
        'Today',
        'Holdings',
        'Watchlist',
        'Suggestions',
        'Rules',
        'Tax lot desk',
        'Dossier',
        'Funds',
        'Import',
        'Market',
        'Sectors',
        'Screen',
        'Candidates',
        'Journal',
        'Sources',
        'Themes',
        'Review',
        'News',
        'System',
        'Settings',
      ].sort(),
    )
    expect(new Set(SCREENS.map((s) => s.path)).size).toBe(SCREENS.length)
    expect(new Set(SCREENS.map((s) => s.id)).size).toBe(SCREENS.length)
  })

  it('puts every screen in a known nav group', () => {
    const groups = new Set(NAV_GROUPS.map((g) => g.id))
    for (const s of SCREENS) expect(groups.has(s.group)).toBe(true)
  })
})

describe('navigation', () => {
  it('links to every registered screen and to nothing else', () => {
    renderApp('/')
    const nav = screen.getByRole('navigation', { name: 'Main' })
    const links = within(nav).getAllByRole('link')
    expect(links.map((a) => a.getAttribute('href')).sort()).toEqual(
      SCREENS.map((s) => s.path).sort(),
    )
    for (const s of SCREENS) {
      expect(within(nav).getByRole('link', { name: s.label })).toHaveAttribute('href', s.path)
    }
  })

  it('groups links under their group labels', () => {
    renderApp('/')
    const nav = screen.getByRole('navigation', { name: 'Main' })
    for (const group of NAV_GROUPS) {
      expect(within(nav).getByRole('group', { name: group.label })).toBeInTheDocument()
    }
  })

  it('marks the current screen', () => {
    renderApp('/holdings')
    const nav = screen.getByRole('navigation', { name: 'Main' })
    expect(within(nav).getByRole('link', { name: 'Holdings' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(nav).getByRole('link', { name: 'Today' })).not.toHaveAttribute('aria-current')
  })

  it('moves between screens when a link is followed', async () => {
    renderApp('/')
    const nav = screen.getByRole('navigation', { name: 'Main' })
    await userEvent.click(within(nav).getByRole('link', { name: 'Tax lot desk' }))
    expect(screen.getByRole('heading', { level: 1, name: 'Tax lot desk' })).toBeInTheDocument()
    expect(document.title).toBe('Tax lot desk · AlphaPulse')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps the desktop sidebar collapsed after remount and preserves named links', async () => {
    const user = userEvent.setup()
    const { unmount } = renderApp('/holdings')
    await user.click(screen.getByRole('button', { name: 'Collapse sidebar' }))

    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByRole('link', { name: 'Holdings' })).toHaveAttribute('aria-current', 'page')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    unmount()

    renderApp('/holdings')
    await user.click(screen.getByRole('button', { name: 'Expand sidebar' }))
    expect(screen.getByRole('button', { name: 'Collapse sidebar' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('opens a phone menu, closes after navigation, and never mounts it on desktop', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('innerWidth', 390)
    renderApp('/')
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Menu' }))
    const dialog = screen.getByRole('dialog', { name: 'Browse AlphaPulse' })
    await user.click(within(dialog).getByRole('link', { name: 'Tax lot desk' }))
    expect(screen.getByRole('heading', { level: 1, name: 'Tax lot desk' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Menu' }))
    act(() => {
      vi.stubGlobal('innerWidth', 1280)
      window.dispatchEvent(new Event('resize'))
    })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeInTheDocument()

    act(() => {
      vi.stubGlobal('innerWidth', 390)
      window.dispatchEvent(new Event('resize'))
    })
    expect(screen.getByRole('button', { name: 'Menu' })).toHaveAttribute('aria-expanded', 'false')
  })
})

describe('routes', () => {
  it.each(SCREENS.map((s) => [s.label, s.path] as const))('renders %s at %s', (label, path) => {
    renderApp(path)
    expect(screen.getByRole('heading', { level: 1, name: label })).toBeInTheDocument()
  })

  it('shows a not-found page for an unknown address', () => {
    renderApp('/nowhere')
    expect(screen.getByRole('heading', { level: 1, name: 'Page not found' })).toBeInTheDocument()
  })

  it('keeps the advice disclaimer on screen on every route', () => {
    for (const s of SCREENS) {
      const { unmount } = renderApp(s.path)
      expect(screen.getByRole('contentinfo')).toHaveTextContent(/not investment advice/i)
      unmount()
    }
  })
})
