// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/input.json.
import type { ComponentProps } from 'react'
import styles from './form-controls.module.css'

export function Input({ className, type, ...props }: ComponentProps<'input'>) {
  return <input type={type} data-slot="input" className={`${styles.input} ${className ?? ''}`} {...props} />
}
