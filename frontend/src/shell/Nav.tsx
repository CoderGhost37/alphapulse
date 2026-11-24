import { Lock, LogOut } from 'lucide-react'
import { NavLink, useNavigate } from 'react-router'
import { useLogout, usePortfolioAccess } from '../api/auth'
import { SIDEBAR, showsOnlyPortfolio } from '../screens/registry'
import styles from './Nav.module.css'

export function Nav({ onNavigate, compact = false }: { onNavigate?: () => void; compact?: boolean }) {
  const locked = usePortfolioAccess() === 'locked'
  return (
    <nav aria-label="Main" className={styles.nav} data-compact={compact}>
      <ul className={styles.list}>
        {SIDEBAR.map((entry) => {
          const { id, path, label, icon: Icon } = entry
          const closed = locked && showsOnlyPortfolio(entry)
          return (
            <li key={id}>
              <NavLink
                to={path}
                end={path === '/'}
                onClick={onNavigate}
                title={compact ? (closed ? `${label}, locked` : label) : undefined}
                className={({ isActive }) => `${styles.link} ${isActive ? styles.active : ''}`}
              >
                <Icon size={18} aria-hidden />
                <span className={styles.label}>{label}</span>
                {closed && <Lock size={14} className={styles.lock} aria-hidden />}
                {closed && <span className="sr-only">, locked</span>}
              </NavLink>
            </li>
          )
        })}
      </ul>
      <LogoutItem onDone={onNavigate} compact={compact} />
    </nav>
  )
}

function LogoutItem({ onDone, compact }: { onDone?: () => void; compact: boolean }) {
  const logout = useLogout()
  const navigate = useNavigate()
  const label = logout.isPending ? 'Logging out' : 'Log out'
  return (
    <div className={styles.logout}>
      <button
        type="button"
        className={styles.link}
        disabled={logout.isPending}
        title={compact ? label : undefined}
        onClick={() =>
          logout.mutate(undefined, {
            onSuccess: () => {
              onDone?.()
              void navigate('/login', { replace: true })
            },
          })
        }
      >
        <LogOut size={18} aria-hidden />
        <span className={styles.label}>{label}</span>
      </button>
      {logout.isError && (
        <p className={styles.problem} role="alert">
          Not logged out: {logout.error.message}
        </p>
      )}
    </div>
  )
}
