// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/badge.json.
import type { ComponentProps } from 'react'
import styles from '../StatusBadge.module.css'

export function Badge({ className, ...props }: ComponentProps<'span'>) {
  return <span data-slot="badge" className={`${styles.badge} ${className ?? ''}`} {...props} />
}
