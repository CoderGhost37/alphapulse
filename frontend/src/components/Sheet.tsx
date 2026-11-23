import { X } from 'lucide-react'
import { useRef, type ReactNode } from 'react'
import { Sheet as SheetPrimitive, SheetClose, SheetContent, SheetHeader, SheetTitle } from './ui/sheet'
import styles from './Sheet.module.css'

interface SheetProps {
  open: boolean
  onClose: () => void
  title: string
  side?: 'left' | 'right'
  children: ReactNode
}

export function Sheet({ open, onClose, title, side = 'right', children }: SheetProps) {
  const opener = useRef<HTMLElement | null>(null)
  return (
    <SheetPrimitive open={open} onOpenChange={(nextOpen) => { if (!nextOpen) onClose() }}>
      <SheetContent
        side={side}
        aria-describedby={undefined}
        onOpenAutoFocus={(event) => {
          const focused = document.activeElement
          // The controlled public API has no Dialog.Trigger to restore focus to.
          if (focused instanceof HTMLElement && event.target instanceof HTMLElement && !event.target.contains(focused)) {
            opener.current = focused
          }
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          if (opener.current?.isConnected) opener.current.focus()
        }}
      >
        <SheetHeader>
          <SheetTitle>{title}</SheetTitle>
          <SheetClose className={styles.close} aria-label="Close">
            <X size={18} aria-hidden />
          </SheetClose>
        </SheetHeader>
        <div className={styles.body}>{children}</div>
      </SheetContent>
    </SheetPrimitive>
  )
}
