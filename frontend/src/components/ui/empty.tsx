// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/empty.json.
import type { ComponentProps } from 'react'
import styles from '../EmptyState.module.css'

export function Empty({ className, ...props }: ComponentProps<'div'>) {
  return <div data-slot="empty" className={`${styles.empty} ${className ?? ''}`} {...props} />
}

export function EmptyMedia({ className, ...props }: ComponentProps<'span'>) {
  return <span data-slot="empty-icon" className={`${styles.icon} ${className ?? ''}`} {...props} />
}

export function EmptyTitle({ className, ...props }: ComponentProps<'p'>) {
  return <p data-slot="empty-title" className={`${styles.title} ${className ?? ''}`} {...props} />
}

export function EmptyDescription({ className, ...props }: ComponentProps<'div'>) {
  return <div data-slot="empty-description" className={`${styles.body} ${className ?? ''}`} {...props} />
}
