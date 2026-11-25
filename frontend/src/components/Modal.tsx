import { X } from 'lucide-react'
import { Dialog } from 'radix-ui'
import { useRef, type ReactNode } from 'react'
import styles from './Modal.module.css'

interface ModalProps {
  open: boolean
  onClose: () => void
  title: string
  /** A wider dialog, for content that lays itself out in two columns. */
  wide?: boolean
  children: ReactNode
}

/** A centered dialog. Its body adds no padding, so the content sets its own. */
export function Modal({ open, onClose, title, wide = false, children }: ModalProps) {
  const opener = useRef<HTMLElement | null>(null)
  return (
    <Dialog.Root open={open} onOpenChange={(nextOpen) => { if (!nextOpen) onClose() }}>
      <Dialog.Portal>
        <Dialog.Overlay data-slot="modal-overlay" className={styles.overlay} />
        <Dialog.Content
          className={styles.modal}
          data-wide={wide || undefined}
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
          <header className={styles.header}>
            <Dialog.Title className={styles.title}>{title}</Dialog.Title>
            <Dialog.Close className={styles.close} aria-label="Close">
              <X size={18} aria-hidden />
            </Dialog.Close>
          </header>
          <div className={styles.body}>{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
