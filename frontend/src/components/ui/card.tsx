// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/card.json.
import type { ComponentProps } from 'react'
import styles from '../Card.module.css'

export function Card({ className, ...props }: ComponentProps<'section'>) {
  return <section data-slot="card" className={`${styles.card} ${className ?? ''}`} {...props} />
}

export function CardHeader({ className, ...props }: ComponentProps<'header'>) {
  return <header data-slot="card-header" className={`${styles.header} ${className ?? ''}`} {...props} />
}

export function CardTitle({ className, ...props }: ComponentProps<'h2'>) {
  return <h2 data-slot="card-title" className={`${styles.title} ${className ?? ''}`} {...props} />
}

export function CardDescription({ className, ...props }: ComponentProps<'p'>) {
  return <p data-slot="card-description" className={`${styles.description} ${className ?? ''}`} {...props} />
}

export function CardAction({ className, ...props }: ComponentProps<'div'>) {
  return <div data-slot="card-action" className={`${styles.actions} ${className ?? ''}`} {...props} />
}
