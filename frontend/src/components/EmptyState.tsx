import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { Empty, EmptyDescription, EmptyMedia, EmptyTitle } from './ui/empty'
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
    <Empty className={compact ? styles.compact : undefined}>
      {Icon && (
        <EmptyMedia aria-hidden>
          <Icon size={compact ? 18 : 24} />
        </EmptyMedia>
      )}
      <EmptyTitle>{title}</EmptyTitle>
      {children && <EmptyDescription>{children}</EmptyDescription>}
    </Empty>
  )
}
