// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/alert.json.
import type { ComponentProps } from 'react'
import styles from './alert.module.css'

type AlertProps = ComponentProps<'div'> & {
  variant?: 'default' | 'destructive'
}

export function Alert({ className, variant = 'default', ...props }: AlertProps) {
  return <div data-slot="alert" data-variant={variant} role="alert" className={`${styles.alert} ${className ?? ''}`} {...props} />
}

export function AlertTitle({ className, ...props }: ComponentProps<'div'>) {
  return <div data-slot="alert-title" className={`${styles.title} ${className ?? ''}`} {...props} />
}

export function AlertDescription({ className, ...props }: ComponentProps<'div'>) {
  return <div data-slot="alert-description" className={`${styles.description} ${className ?? ''}`} {...props} />
}
