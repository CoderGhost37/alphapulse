import type { ComponentType } from 'react'
import { createBrowserRouter, createMemoryRouter, type RouteObject } from 'react-router'
import { LoginScreen } from './screens/LoginScreen'
import { NotFoundScreen } from './screens/NotFoundScreen'
import { ENTRIES } from './screens/registry'
import type { Entry } from './screens/types'
import { AppShell } from './shell/AppShell'
import { PortfolioGate } from './shell/PortfolioGate'
import { SectionTabs } from './shell/SectionTabs'

function screenOf({ label, locked, component: Screen }: { label: string; locked?: true; component: ComponentType }) {
  return locked ? (
    <PortfolioGate label={label}>
      <Screen />
    </PortfolioGate>
  ) : (
    <Screen />
  )
}

function routesOf(entry: Entry): RouteObject[] {
  switch (entry.kind) {
    case 'screen':
      return [entry.path === '/' ? { index: true, element: screenOf(entry) } : { path: entry.path.slice(1), element: screenOf(entry) }]
    case 'tabs':
      return [
        {
          path: entry.path.slice(1),
          element: <SectionTabs section={entry} />,
          children: entry.tabs.map((tab) =>
            'segment' in tab ? { path: tab.segment, element: screenOf(tab) } : { index: true, element: screenOf(tab) },
          ),
        },
      ]
    case 'advanced': {
      const routes: RouteObject[] = [{ path: entry.path.slice(1), element: screenOf(entry) }]
      if (entry.param) routes.push({ path: `${entry.path.slice(1)}/:${entry.param}`, element: screenOf(entry) })
      return routes
    }
  }
}

export const routes: RouteObject[] = [
  // Outside the shell and the registry: it is not a screen of the app, but the door to it.
  { path: '/login', element: <LoginScreen /> },
  {
    path: '/',
    element: <AppShell />,
    children: [...ENTRIES.flatMap(routesOf), { path: '*', element: <NotFoundScreen /> }],
  },
]

export const createAppRouter = () => createBrowserRouter(routes)
export const createTestRouter = (initialEntries: string[]) =>
  createMemoryRouter(routes, { initialEntries })
