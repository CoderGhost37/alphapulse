import { Menu, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, useSyncExternalStore } from 'react'
import { Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import { AUTH_STATE, dropPortfolioReads, hideIfExpired, hidePortfolio, loginPath, showsPortfolio, useAuthState, useOtherTabsLock, usePortfolioAccess } from '../api/auth'
import { setPortfolioLockedHandler, setUnauthorizedHandler } from '../api/client'
import { setBookHiddenHandler } from '../api/live'
import { Button } from '../components/Button'
import { Sheet } from '../components/Sheet'
import { destinationForPath } from '../screens/registry'
import { useTheme, type Theme } from '../theme/theme'
import styles from './AppShell.module.css'
import { Disclaimer } from './Disclaimer'
import { Logo } from './Logo'
import { AccountActions, Nav } from './Nav'
import { ThemeToggle } from './ThemeToggle'

/** Only Today, Holdings and the market prices have a live stream, which tells of a lock within a second. This tells every other screen. */
const ACCESS_POLL_MS = 60_000
const EXPIRY_CHECK_MS = 1_000

export function AppShell() {
  const { theme, toggleTheme } = useTheme()
  const mobile = useSyncExternalStore(subscribeViewport, isMobile)
  const { pathname, search } = useLocation()
  const destination = destinationForPath(pathname)
  const auth = useAuthState(ACCESS_POLL_MS)
  const access = usePortfolioAccess()
  const accessBefore = useRef(access)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const here = useRef(pathname + search)
  useOtherTabsLock()

  useEffect(() => {
    here.current = pathname + search
  }, [pathname, search])

  useEffect(() => {
    document.title = destination ? `${destination.label} · AlphaPulse` : 'AlphaPulse'
  }, [destination])

  // A session can end while the app is open: it expires, or another device logs out
  // everywhere. The api then answers 401, and the browser goes to log in and comes back here.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      queryClient.removeQueries()
      void queryClient.invalidateQueries({ queryKey: AUTH_STATE })
      void navigate(loginPath(here.current), { replace: true })
    })
    return () => setUnauthorizedHandler(null)
  }, [navigate, queryClient])

  useEffect(() => {
    const hide = () => hidePortfolio(queryClient)
    setPortfolioLockedHandler(hide)
    setBookHiddenHandler(hide)
    return () => {
      setPortfolioLockedHandler(null)
      setBookHiddenHandler(null)
    }
  }, [queryClient])

  // The end of an unlock is known, so it needs no answer from the api. The clock is read every
  // second because one long timer runs late after the device sleeps.
  const unlockedUntil = auth.data?.unlocked_until ?? null
  useEffect(() => {
    if (unlockedUntil === null) return
    const check = () => hideIfExpired(queryClient)
    check()
    const timer = setInterval(check, EXPIRY_CHECK_MS)
    document.addEventListener('visibilitychange', check)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', check)
    }
  }, [unlockedUntil, queryClient])

  // The query client reads the login state again when the page becomes visible, but not when its
  // window only gets the focus back.
  useEffect(() => {
    const recheck = () => {
      hideIfExpired(queryClient)
      void queryClient.invalidateQueries({ queryKey: AUTH_STATE })
    }
    window.addEventListener('focus', recheck)
    return () => window.removeEventListener('focus', recheck)
  }, [queryClient])

  // However the lock was learned, by then the gates have taken the portfolio's screens down.
  useEffect(() => {
    const ended = showsPortfolio(accessBefore.current) && access === 'locked'
    accessBefore.current = access
    if (ended) dropPortfolioReads(queryClient)
  }, [access, queryClient])

  if (auth.data?.authenticated === false) return <Navigate to={loginPath(pathname + search)} replace />

  return (
    <div className={mobile ? styles.mobile : styles.shell}>
      <a className={styles.skip} href="#content">
        Skip to content
      </a>

      {mobile ? (
        <MobileHeader theme={theme} onToggleTheme={toggleTheme} />
      ) : (
        <DesktopSidebar theme={theme} onToggleTheme={toggleTheme} />
      )}

      <div className={styles.column}>
        <main id="content" className={styles.content} tabIndex={-1}>
          <Outlet />
        </main>
        <Disclaimer />
      </div>
    </div>
  )
}

const COLLAPSED_KEY = 'alphapulse.sidebarCollapsed'

function isMobile() {
  return window.innerWidth <= 760
}

function subscribeViewport(listener: () => void) {
  window.addEventListener('resize', listener)
  return () => window.removeEventListener('resize', listener)
}

function readCollapsed() {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === 'true'
  } catch {
    return false
  }
}

interface NavigationChromeProps {
  theme: Theme
  onToggleTheme: () => void
}

function DesktopSidebar({ theme, onToggleTheme }: NavigationChromeProps) {
  const [collapsed, setCollapsed] = useState(readCollapsed)
  const navId = useId()
  const ToggleIcon = collapsed ? PanelLeftOpen : PanelLeftClose
  const label = collapsed ? 'Expand sidebar' : 'Collapse sidebar'

  function toggleSidebar() {
    const next = !collapsed
    setCollapsed(next)
    try {
      localStorage.setItem(COLLAPSED_KEY, String(next))
    } catch {
      // The choice still applies in this tab when browser storage is blocked.
    }
  }

  return (
    <aside className={styles.sidebar} data-collapsed={collapsed}>
      <div className={styles.sidebarTop}>
        <Logo compact={collapsed} />
        <Button
          variant="ghost"
          className={styles.sidebarToggle}
          onClick={toggleSidebar}
          aria-label={label}
          aria-controls={navId}
          aria-expanded={!collapsed}
          title={label}
        >
          <ToggleIcon size={18} aria-hidden />
        </Button>
      </div>
      <div className={styles.sidebarLinks} id={navId}>
        <Nav compact={collapsed} />
      </div>
      <div className={styles.sidebarFoot}>
        <AccountActions compact={collapsed} />
        <div className={styles.sidebarTheme}>
          <ThemeToggle theme={theme} onToggle={onToggleTheme} rail={collapsed} />
        </div>
      </div>
    </aside>
  )
}

function MobileHeader({ theme, onToggleTheme }: NavigationChromeProps) {
  const [open, setOpen] = useState(false)

  return (
    <header className={styles.mobileHeader}>
      <Logo />
      <div className={styles.utilities}>
        <ThemeToggle theme={theme} onToggle={onToggleTheme} compact />
        <Button variant="secondary" onClick={() => setOpen(true)} aria-haspopup="dialog" aria-expanded={open}>
          <Menu size={16} aria-hidden />
          Menu
        </Button>
      </div>
      <Sheet open={open} onClose={() => setOpen(false)} title="Browse AlphaPulse" side="left">
        <div className={styles.menu}>
          <Nav onNavigate={() => setOpen(false)} />
          <AccountActions onDone={() => setOpen(false)} />
        </div>
      </Sheet>
    </header>
  )
}
