import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Bell } from 'lucide-react'
import { describe, expect, it, vi } from 'vitest'
import { renderApp } from '../test/renderApp'
import { DESTINATIONS } from './registry'
import type { Entry } from './types'

const SIDEBAR = [
  ['Today', '/'],
  ['Trend 20 Today', '/trend-20-today'],
  ['Overview', '/overview'],
  ['Strategies', '/strategies'],
  ['Backtesting', '/backtesting'],
  ['Mutual funds', '/mutual-funds'],
  ['Portfolio', '/portfolio'],
  ['Market', '/market'],
  ['Alerts', '/alerts'],
  ['Settings', '/settings'],
] as const

const SECTIONS = [
  {
    label: 'Strategies',
    path: '/strategies',
    tabs: [
      ['Trend 20', '/strategies'],
      ['Midcap Trend 20', '/strategies/midcap-trend-20'],
      ['Fund picks', '/strategies/fund-picks'],
      ['Bought more', '/strategies/bought-more'],
      ['Daily calls', '/strategies/daily-calls'],
      ['Sector model', '/strategies/sector-model'],
    ],
  },
  { label: 'Portfolio', path: '/portfolio', tabs: [['Holdings', '/portfolio'], ['Positions', '/portfolio/positions'], ['Tax', '/portfolio/tax']] },
  { label: 'Market', path: '/market', tabs: [['Market', '/market'], ['News', '/market/news']] },
  {
    label: 'Settings',
    path: '/settings',
    tabs: [['Settings', '/settings'], ['System', '/settings/system'], ['Advanced', '/settings/advanced']],
  },
] as const

const OFF_SIDEBAR = [
  ['Fund picks', '/picks'],
  ['Trend 20', '/trend-20'],
  ['Midcap Trend 20', '/midcap-trend-20'],
  ['Dossier', '/dossier'],
  ['Funds', '/funds'],
  ['Watchlist', '/watchlist'],
  ['Rules', '/rules'],
  ['Sectors', '/sectors'],
  ['Screen', '/screen'],
  ['Candidates', '/candidates'],
  ['Journal', '/journal'],
] as const

/** Every address with a screen, and the heading and title label it shows. */
const PAGES: readonly (readonly [string, string])[] = [
  ['Today', '/'],
  ['Trend 20 Today', '/trend-20-today'],
  ['Overview', '/overview'],
  ['Backtesting', '/backtesting'],
  ['Mutual funds', '/mutual-funds'],
  ['Alerts', '/alerts'],
  ...SECTIONS.flatMap((section): (readonly [string, string])[] => [...section.tabs]),
  ...OFF_SIDEBAR,
]

const REMOVED = ['/import', '/sources', '/themes', '/review']
const OLD_PATHS = ['/holdings', '/tax-lots', '/suggestions', '/news', '/system']

function mainNav() {
  return within(screen.getByRole('navigation', { name: 'Main' }))
}

describe('registry', () => {
  it('serves exactly the pages this test lists', () => {
    expect(DESTINATIONS.map((page) => page.path).sort()).toEqual(PAGES.map(([, path]) => path).sort())
  })

  it('refuses an entry that breaks the tab and sidebar rules', () => {
    const screen = () => null
    const broken: Entry[] = [
      // @ts-expect-error The first tab shows at the section's own path, so it has no segment.
      { kind: 'tabs', id: 'a', path: '/a', label: 'A', icon: Bell, tabs: [{ id: 'x', segment: 'x', label: 'X', component: screen }] },
      // @ts-expect-error A later tab needs a segment for its own address.
      { kind: 'tabs', id: 'b', path: '/b', label: 'B', icon: Bell, tabs: [{ id: 'x', label: 'X', component: screen }, { id: 'y', label: 'Y', component: screen }] },
      // @ts-expect-error A section needs at least one tab.
      { kind: 'tabs', id: 'c', path: '/c', label: 'C', icon: Bell, tabs: [] },
      // @ts-expect-error A screen off the sidebar says what it is for on Settings, Advanced.
      { kind: 'advanced', id: 'd', path: '/d', label: 'D', component: screen },
    ]
    expect(broken).toHaveLength(4)
  })
})

describe('sidebar', () => {
  it('shows ten entries in order and nothing else', () => {
    renderApp('/')
    const links = mainNav().getAllByRole('link')
    expect(links.map((link) => [link.textContent, link.getAttribute('href')])).toEqual(SIDEBAR)
    expect(mainNav().queryAllByRole('group')).toHaveLength(0)
    expect(mainNav().queryAllByRole('button')).toHaveLength(0)
  })

  it('keeps Log out at the foot of the sidebar, named in the icon rail too', async () => {
    renderApp('/picks')
    const sidebar = within(screen.getByRole('complementary'))
    expect(sidebar.getByRole('button', { name: 'Log out' })).not.toHaveAttribute('title')
    expect(sidebar.queryByRole('button', { name: 'Lock portfolio' })).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }))

    const logout = sidebar.getByRole('button', { name: 'Log out' })
    expect(logout).toHaveAttribute('aria-label', 'Log out')
    expect(logout).toHaveAttribute('title', 'Log out')
  })

  it('marks the current entry', () => {
    renderApp('/alerts')
    expect(mainNav().getByRole('link', { name: 'Alerts' })).toHaveAttribute('aria-current', 'page')
    expect(mainNav().getByRole('link', { name: 'Today' })).not.toHaveAttribute('aria-current')
  })

  it('marks the parent on every tab address', () => {
    for (const section of SECTIONS) {
      for (const [, path] of section.tabs) {
        const { unmount } = renderApp(path)
        expect(mainNav().getByRole('link', { name: section.label })).toHaveAttribute('aria-current', 'page')
        expect(mainNav().getAllByRole('link').filter((link) => link.hasAttribute('aria-current'))).toHaveLength(1)
        unmount()
      }
    }
  })

  it('moves between screens when a link is followed', async () => {
    renderApp('/')
    await userEvent.click(mainNav().getByRole('link', { name: 'Portfolio' }))
    expect(screen.getByRole('heading', { level: 1, name: 'Holdings' })).toBeInTheDocument()
    expect(document.title).toBe('Holdings · AlphaPulse')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps the desktop sidebar collapsed after remount and preserves named links', async () => {
    const user = userEvent.setup()
    const { unmount } = renderApp('/portfolio/tax')
    await user.click(screen.getByRole('button', { name: 'Collapse sidebar' }))

    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false')
    expect(mainNav().getByRole('link', { name: 'Portfolio' })).toHaveAttribute('aria-current', 'page')
    expect(within(screen.getByRole('navigation', { name: 'Portfolio' })).getByRole('link', { name: 'Tax' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    unmount()

    renderApp('/portfolio')
    await user.click(screen.getByRole('button', { name: 'Expand sidebar' }))
    expect(screen.getByRole('button', { name: 'Collapse sidebar' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('keeps the logo word and every label in the collapsed rail, where they are faded, not removed', async () => {
    renderApp('/picks')
    const sidebar = screen.getByRole('complementary')
    await userEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }))

    expect(sidebar).toHaveTextContent('AlphaPulse')
    expect(mainNav().getAllByRole('link').map((link) => link.textContent)).toEqual(SIDEBAR.map(([label]) => label))
    const theme = within(sidebar).getByRole('button', { name: 'Switch to dark theme' })
    expect(theme).toHaveTextContent('Dark')
    expect(theme).toHaveAttribute('title', 'Switch to dark theme')
  })

  it('opens a phone menu, closes after navigation, and never mounts it on desktop', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('innerWidth', 390)
    renderApp('/')
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Menu' }))
    const dialog = screen.getByRole('dialog', { name: 'Browse AlphaPulse' })
    expect(within(dialog).getAllByRole('link').map((link) => link.textContent)).toEqual(SIDEBAR.map(([label]) => label))
    expect(within(dialog).getByRole('button', { name: 'Log out' })).toBeInTheDocument()
    await user.click(within(dialog).getByRole('link', { name: 'Portfolio' }))
    expect(screen.getByRole('heading', { level: 1, name: 'Holdings' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await user.click(within(screen.getByRole('navigation', { name: 'Portfolio' })).getByRole('link', { name: 'Tax' }))
    expect(screen.getByRole('heading', { level: 1, name: 'Tax' })).toBeInTheDocument()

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

describe('tabs', () => {
  it.each(SECTIONS.map((section) => [section.label, section] as const))('reaches every %s tab from its parent', async (_, section) => {
    const user = userEvent.setup()
    renderApp(section.path)
    const tabs = () => within(screen.getByRole('navigation', { name: section.label }))
    expect(tabs().getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')])).toEqual(section.tabs)
    expect(tabs().getByRole('link', { name: section.tabs[0][0] })).toHaveAttribute('aria-current', 'page')

    for (const [label, path] of section.tabs) {
      await user.click(tabs().getByRole('link', { name: label }))
      expect(screen.getByRole('heading', { level: 1, name: label })).toBeInTheDocument()
      expect(document.title).toBe(`${label} · AlphaPulse`)
      expect(tabs().getByRole('link', { name: label })).toHaveAttribute('aria-current', 'page')
      expect(tabs().getAllByRole('link').filter((link) => link.hasAttribute('aria-current'))).toHaveLength(1)
      expect(tabs().getByRole('link', { name: label })).toHaveAttribute('href', path)
    }
  })

  it('shows no tab bar on a screen without tabs', () => {
    renderApp('/alerts')
    expect(screen.getAllByRole('navigation').map((nav) => nav.getAttribute('aria-label'))).toEqual(['Main'])
  })
})

describe('Settings, Advanced', () => {
  it('links to every screen kept out of the sidebar, each with what it is for', () => {
    renderApp('/settings/advanced')
    const list = within(screen.getByRole('list', { name: 'Advanced screens' }))
    expect(list.getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')])).toEqual(OFF_SIDEBAR)
    for (const item of list.getAllByRole('listitem')) expect(item.querySelector('p')?.textContent).toMatch(/\w+ \w+/)
    for (const [label] of OFF_SIDEBAR) expect(mainNav().queryByRole('link', { name: label })).not.toBeInTheDocument()
  })

  it('opens a screen from the list', async () => {
    renderApp('/settings/advanced')
    await userEvent.click(within(screen.getByRole('list', { name: 'Advanced screens' })).getByRole('link', { name: 'Journal' }))
    expect(screen.getByRole('heading', { level: 1, name: 'Journal' })).toBeInTheDocument()
    expect(document.title).toBe('Journal · AlphaPulse')
  })
})

describe('routes', () => {
  // A screen that shows the portfolio waits for the login state, so its heading is awaited.
  it.each(PAGES)('renders %s at %s with its title', async (label, path) => {
    renderApp(path, { readAuth: true })
    expect(await screen.findByRole('heading', { level: 1, name: label })).toBeInTheDocument()
    expect(document.title).toBe(`${label} · AlphaPulse`)
  })

  it.each([...REMOVED, ...OLD_PATHS, '/portfolio/nowhere', '/nowhere'])('shows a not-found page at %s', (path) => {
    renderApp(path)
    expect(screen.getByRole('heading', { level: 1, name: 'Page not found' })).toBeInTheDocument()
  })

  it('keeps the advice disclaimer on screen on every route', () => {
    for (const [, path] of PAGES) {
      const { unmount } = renderApp(path)
      expect(screen.getByRole('contentinfo')).toHaveTextContent(/not investment advice/i)
      unmount()
    }
  })
})
