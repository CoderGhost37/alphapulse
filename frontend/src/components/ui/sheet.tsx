// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/sheet.json.
import type { ComponentProps } from 'react'
import { Dialog as SheetPrimitive } from 'radix-ui'
import styles from '../Sheet.module.css'

export function Sheet(props: ComponentProps<typeof SheetPrimitive.Root>) {
  return <SheetPrimitive.Root {...props} />
}

export function SheetClose(props: ComponentProps<typeof SheetPrimitive.Close>) {
  return <SheetPrimitive.Close data-slot="sheet-close" {...props} />
}

type SheetContentProps = ComponentProps<typeof SheetPrimitive.Content> & {
  side?: 'left' | 'right'
}

export function SheetContent({ className, side = 'right', children, ...props }: SheetContentProps) {
  return (
    <SheetPrimitive.Portal>
      <SheetPrimitive.Overlay data-slot="sheet-overlay" className={styles.overlay} />
      <SheetPrimitive.Content
        data-slot="sheet-content"
        className={`${styles.sheet} ${styles[side]} ${className ?? ''}`}
        {...props}
      >
        {children}
      </SheetPrimitive.Content>
    </SheetPrimitive.Portal>
  )
}

export function SheetHeader({ className, ...props }: ComponentProps<'header'>) {
  return <header data-slot="sheet-header" className={`${styles.header} ${className ?? ''}`} {...props} />
}

export function SheetTitle({ className, ...props }: ComponentProps<typeof SheetPrimitive.Title>) {
  return <SheetPrimitive.Title data-slot="sheet-title" className={`${styles.title} ${className ?? ''}`} {...props} />
}
