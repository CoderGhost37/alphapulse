// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/native-select.json.
import type { ComponentProps } from 'react'
import styles from './form-controls.module.css'

export function NativeSelect({ className, ...props }: ComponentProps<'select'>) {
  return <select data-slot="native-select" className={`${styles.select} ${className ?? ''}`} {...props} />
}
