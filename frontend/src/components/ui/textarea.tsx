// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/textarea.json.
import type { ComponentProps } from 'react'
import styles from './form-controls.module.css'

export function Textarea({ className, ...props }: ComponentProps<'textarea'>) {
  return <textarea data-slot="textarea" className={`${styles.textarea} ${className ?? ''}`} {...props} />
}
