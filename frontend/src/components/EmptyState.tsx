import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import styles from './EmptyState.module.css'

interface EmptyStateProps {
  icon?: LucideIcon
  title: string
  children?: ReactNode
  /** Smaller padding and type, for an empty section inside a card. */
  compact?: boolean
}

export function EmptyState({ icon: Icon, title, children, compact = false }: EmptyStateProps) {
  return (
    <div className={`${styles.empty} ${compact ? styles.compact : ''}`}>
      {Icon && (
        <span className={styles.icon} aria-hidden>
          <Icon size={compact ? 18 : 24} />
        </span>
      )}
      <p className={styles.title}>{title}</p>
      {children && <div className={styles.body}>{children}</div>}
    </div>
  )
}
