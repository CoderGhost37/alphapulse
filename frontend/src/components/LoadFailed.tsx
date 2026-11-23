import { RotateCw } from 'lucide-react'
import { Button } from './Button'
import styles from './LoadFailed.module.css'

/** A read that failed: what failed, and a way to ask again. The page around it stays. */
export function LoadFailed({ message, onRetry, retrying }: { message: string; onRetry: () => void; retrying: boolean }) {
  return (
    <div className={styles.failed} role="alert">
      <p>{message}</p>
      <Button onClick={onRetry} disabled={retrying}>
        <RotateCw size={16} aria-hidden />
        {retrying ? 'Trying again' : 'Try again'}
      </Button>
    </div>
  )
}
