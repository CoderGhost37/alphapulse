import { Menu } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Outlet, useLocation } from 'react-router'
import { Button } from '../components/Button'
import { Sheet } from '../components/Sheet'
import { screenForPath } from '../screens/registry'
import { useTheme } from '../theme/theme'
import styles from './AppShell.module.css'
import { Disclaimer } from './Disclaimer'
import { Logo } from './Logo'
import { Nav } from './Nav'
import { ThemeToggle } from './ThemeToggle'

export function AppShell() {
  const { theme, toggleTheme } = useTheme()
  const [menuOpen, setMenuOpen] = useState(false)
  const { pathname } = useLocation()
  const screen = screenForPath(pathname)

  useEffect(() => {
    document.title = screen ? `${screen.label} · AlphaPulse` : 'AlphaPulse'
  }, [screen])

  return (
    <div className={styles.shell}>
      <a className={styles.skip} href="#content">
        Skip to content
      </a>

      <aside className={styles.sidebar}>
        <div className={styles.brand}>
          <Logo />
        </div>
        <Nav />
        <div className={styles.sidebarFoot}>
          <p className={styles.tagline}>See the signal. You decide.</p>
          <ThemeToggle theme={theme} onToggle={toggleTheme} />
        </div>
      </aside>

      <div className={styles.column}>
        <header className={styles.topbar}>
          <Logo />
          <div className={styles.topbarActions}>
            <ThemeToggle theme={theme} onToggle={toggleTheme} />
            <Button variant="ghost" onClick={() => setMenuOpen(true)} aria-label="Open menu">
              <Menu size={18} aria-hidden />
            </Button>
          </div>
        </header>

        <main id="content" className={styles.content} tabIndex={-1}>
          <Outlet />
        </main>
        <Disclaimer />
      </div>

      <Sheet open={menuOpen} onClose={() => setMenuOpen(false)} title="Menu" side="left">
        <Nav onNavigate={() => setMenuOpen(false)} />
      </Sheet>
    </div>
  )
}
