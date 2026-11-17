import { NavLink } from 'react-router'
import { NAV_GROUPS, screensInGroup } from '../screens/registry'
import styles from './Nav.module.css'

/** Reads the screen registry, so every routed screen is in the nav and nothing else is. */
export function Nav({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className={styles.nav}>
      {NAV_GROUPS.map((group) => (
        <div key={group.id} className={styles.group} role="group" aria-labelledby={`nav-${group.id}`}>
          <p id={`nav-${group.id}`} className={styles.groupLabel}>
            {group.label}
          </p>
          <ul>
            {screensInGroup(group.id).map(({ id, path, label, icon: Icon }) => (
              <li key={id}>
                <NavLink
                  to={path}
                  end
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
    </nav>
  )
}
