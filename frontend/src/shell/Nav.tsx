import { LogOut } from 'lucide-react'
import { NavLink, useNavigate } from 'react-router'
import { useLogout } from '../api/auth'
import { NAV_GROUPS, SCREENS, screensInGroup, type ScreenId } from '../screens/registry'
import styles from './Nav.module.css'

const PRIMARY_SCREENS = new Set<ScreenId>(['today', 'holdings', 'sectors', 'sources'])

export function PrimaryNav() {
  return (
    <nav aria-label="Quick links" className={styles.primary}>
      {SCREENS.filter((screen) => PRIMARY_SCREENS.has(screen.id)).map(({ id, path, label }) => (
        <NavLink
          key={id}
          to={path}
          end
          className={styles.primaryLink}
        >
          {label}
        </NavLink>
      ))}
    </nav>
  )
}

export function Nav({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className={styles.nav}>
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
                  className={({ isActive }) => `${styles.link} ${isActive ? styles.active : ''}`}
                >
                  <Icon size={18} aria-hidden />
                  {label}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <LogoutItem onDone={onNavigate} />
    </nav>
  )
}

function LogoutItem({ onDone }: { onDone?: () => void }) {
  const logout = useLogout()
  const navigate = useNavigate()
  return (
    <div className={styles.group}>
      <button
        type="button"
        className={styles.link}
        disabled={logout.isPending}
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
        {logout.isPending ? 'Logging out' : 'Log out'}
      </button>
      {logout.isError && (
        <p className={styles.problem} role="alert">
          Not logged out: {logout.error.message}
        </p>
      )}
    </div>
  )
}
