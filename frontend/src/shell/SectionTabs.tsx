import { NavLink, Outlet } from 'react-router'
import { tabPath } from '../screens/registry'
import type { SidebarTabs } from '../screens/types'
import styles from './SectionTabs.module.css'

/** A sidebar section's tab bar over the tab it shows. */
export function SectionTabs({ section }: { section: SidebarTabs }) {
  return (
    <div className={styles.section}>
      <nav aria-label={section.label} className={styles.tabs}>
        <ul>
          {section.tabs.map((tab) => (
            <li key={tab.id}>
              <NavLink to={tabPath(section, tab)} end className={({ isActive }) => `${styles.tab} ${isActive ? styles.active : ''}`}>
                {tab.label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <Outlet />
    </div>
  )
}
