import { LogOut } from 'lucide-react'
import { NavLink, useNavigate } from 'react-router'
import { useLogout } from '../api/auth'
import { NAV_GROUPS, screensInGroup } from '../screens/registry'
import styles from './Nav.module.css'

export function Nav({ onNavigate, compact = false }: { onNavigate?: () => void; compact?: boolean }) {
  return (
    <nav aria-label="Main" className={styles.nav} data-compact={compact}>
      {NAV_GROUPS.map((group) => (
        <div key={group.id} className={styles.group} role="group" aria-labelledby={`nav-${group.id}`}>
          <p id={`nav-${group.id}`} className={styles.groupLabel}>
            {group.label}
          </p>
          <ul>
            {screensInGroup(group.id).map(({ id, path, label, icon: Icon, param }) => (
              <li key={id}>
                <NavLink
                  to={path}
                  end={!param}
                  onClick={onNavigate}
                  title={compact ? label : undefined}
                  className={({ isActive }) => `${styles.link} ${isActive ? styles.active : ''}`}
                >
                  <Icon size={18} aria-hidden />
                  <span className={styles.label}>{label}</span>
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <LogoutItem onDone={onNavigate} compact={compact} />
    </nav>
  )
}

function LogoutItem({ onDone, compact }: { onDone?: () => void; compact: boolean }) {
  const logout = useLogout()
  const navigate = useNavigate()
  const label = logout.isPending ? 'Logging out' : 'Log out'
  return (
    <div className={styles.group}>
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
