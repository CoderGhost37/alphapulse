import { Menu } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import { AUTH_STATE, loginPath, useAuthState } from '../api/auth'
import { setUnauthorizedHandler } from '../api/client'
import { Button } from '../components/Button'
import { Sheet } from '../components/Sheet'
import { screenForPath } from '../screens/registry'
import { useTheme } from '../theme/theme'
import styles from './AppShell.module.css'
import { Disclaimer } from './Disclaimer'
import { Logo } from './Logo'
import { Nav, PrimaryNav } from './Nav'
import { ThemeToggle } from './ThemeToggle'

export function AppShell() {
  const { theme, toggleTheme } = useTheme()
  const [menuOpen, setMenuOpen] = useState(false)
  const { pathname, search } = useLocation()
  const screen = screenForPath(pathname)
  const auth = useAuthState()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const here = useRef(pathname + search)

  useEffect(() => {
    here.current = pathname + search
  }, [pathname, search])

  useEffect(() => {
    document.title = screen ? `${screen.label} · AlphaPulse` : 'AlphaPulse'
  }, [screen])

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

  if (auth.data?.authenticated === false) return <Navigate to={loginPath(pathname + search)} replace />

  return (
    <div className={styles.shell}>
      <a className={styles.skip} href="#content">
        Skip to content
      </a>

      <header className={styles.masthead}>
        <div className={styles.mastheadInner}>
          <Logo />
          <PrimaryNav />
          <div className={styles.utilities}>
            <ThemeToggle theme={theme} onToggle={toggleTheme} />
            <Button
              variant="secondary"
              onClick={() => setMenuOpen(true)}
              className={styles.browse}
              aria-haspopup="dialog"
              aria-expanded={menuOpen}
            >
              <Menu size={16} aria-hidden />
              <span>Browse</span>
            </Button>
          </div>
        </div>
      </header>

      <main id="content" className={styles.content} tabIndex={-1}>
        <Outlet />
      </main>
      <Disclaimer />

      <Sheet open={menuOpen} onClose={() => setMenuOpen(false)} title="Browse AlphaPulse" side="left">
        <Nav onNavigate={() => setMenuOpen(false)} />
      </Sheet>
    </div>
  )
}
