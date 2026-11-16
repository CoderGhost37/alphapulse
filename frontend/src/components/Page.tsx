import type { ReactNode } from 'react'
import styles from './Page.module.css'

/** The vertical rhythm every screen shares: header, then sections 24px apart. */
export function Page({ children }: { children: ReactNode }) {
  return <div className={styles.page}>{children}</div>
}
