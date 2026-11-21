import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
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

  it('has built Today, Holdings, Watchlist, Tax lot desk, Import, Rules, Dossier, Funds, Market, Sectors, Screen, Candidates, Journal, Sources, Themes, Review, News, System and Settings, and every other screen names the build items that bring it', () => {
    const live = SCREENS.filter((s) => s.status === 'live').map((s) => s.label)
    expect(live).toEqual(['Today', 'Holdings', 'Watchlist', 'Tax lot desk', 'Import', 'Rules', 'Dossier', 'Funds', 'Market', 'Sectors', 'Screen', 'Candidates', 'Journal', 'Sources', 'Themes', 'Review', 'News', 'System', 'Settings'])
    for (const s of SCREENS) {
      if (s.status === 'planned') expect(s.plan.arrives.length).toBeGreaterThan(0)
    }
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
  })
})

describe('routes', () => {
  it.each(SCREENS.map((s) => [s.label, s.path] as const))('renders %s at %s', (label, path) => {
    renderApp(path)
    expect(screen.getByRole('heading', { level: 1, name: label })).toBeInTheDocument()
  })

  it.each(SCREENS.filter((s) => s.status === 'planned').map((s) => [s.label, s] as const))(
    '%s says it is empty and names its build items',
    (_label, entry) => {
      renderApp(entry.path)
      expect(screen.getByText('Nothing to show yet')).toBeInTheDocument()
      if (entry.status !== 'planned') throw new Error('unreachable')
      for (const { item } of entry.plan.arrives) {
        expect(screen.getAllByText(`Item ${item}`).length).toBeGreaterThan(0)
      }
    },
  )

  it('shows no figures on an unbuilt screen', () => {
    renderApp('/holdings')
    const main = screen.getByRole('main')
    expect(main.textContent).not.toMatch(/[₹%]|\d{2,}\.\d{2}/)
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
