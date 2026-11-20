import { createBrowserRouter, createMemoryRouter, type RouteObject } from 'react-router'
import { NotFoundScreen } from './screens/NotFoundScreen'
import { PlannedScreen } from './screens/PlannedScreen'
import { SCREENS } from './screens/registry'
import type { Screen } from './screens/types'
import { AppShell } from './shell/AppShell'

function screenElement(screen: Screen) {
  return screen.status === 'live' ? <screen.component /> : <PlannedScreen screen={screen} />
}

export const routes: RouteObject[] = [
  {
    path: '/',
    element: <AppShell />,
    children: [
      ...SCREENS.flatMap((screen): RouteObject[] => {
        if (screen.path === '/') return [{ index: true, element: screenElement(screen) }]
        const routes: RouteObject[] = [{ path: screen.path.slice(1), element: screenElement(screen) }]
        if ('param' in screen) routes.push({ path: `${screen.path.slice(1)}/:${screen.param}`, element: screenElement(screen) })
        return routes
      }),
      { path: '*', element: <NotFoundScreen /> },
    ],
  },
]

export const createAppRouter = () => createBrowserRouter(routes)
export const createTestRouter = (initialEntries: string[]) =>
  createMemoryRouter(routes, { initialEntries })
