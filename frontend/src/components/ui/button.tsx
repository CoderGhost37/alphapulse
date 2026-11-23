// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/button.json.
import type { ComponentProps } from 'react'
import { Slot } from 'radix-ui'
import styles from '../Button.module.css'

type ButtonProps = ComponentProps<'button'> & {
  variant?: 'default' | 'outline' | 'ghost'
  asChild?: boolean
}

const variants = {
  default: styles.primary,
  outline: styles.secondary,
  ghost: styles.ghost,
}

export function Button({ className, variant = 'outline', asChild = false, ...props }: ButtonProps) {
  const Comp = asChild ? Slot.Root : 'button'
  return (
    <Comp
      data-slot="button"
      data-variant={variant}
      className={`${styles.button} ${variants[variant]} ${className ?? ''}`}
      {...props}
    />
  )
}
