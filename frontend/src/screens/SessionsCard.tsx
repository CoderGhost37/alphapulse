import { LogOut } from 'lucide-react'
import { useNavigate } from 'react-router'
import { useLogoutEverywhere } from '../api/auth'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import styles from './SystemCards.module.css'

export function SessionsCard() {
  const logoutEverywhere = useLogoutEverywhere()
  const navigate = useNavigate()
  return (
    <Card
      title="Sessions"
      description="A login lasts 30 days from the last time that browser used the app."
    >
      <p className={styles.note}>
        Log out everywhere ends every session on every device, this one included. Use it after
        losing a device or logging in somewhere you should not stay logged in.
      </p>
      <div>
        <Button
          disabled={logoutEverywhere.isPending}
          onClick={() =>
            logoutEverywhere.mutate(undefined, {
              onSuccess: () => void navigate('/login', { replace: true }),
            })
          }
        >
          <LogOut size={16} aria-hidden />
          {logoutEverywhere.isPending ? 'Logging out everywhere' : 'Log out everywhere'}
        </Button>
      </div>
      {logoutEverywhere.isError && (
        <p className={styles.alert} role="alert">
          Sessions not ended: {logoutEverywhere.error.message}
        </p>
      )}
    </Card>
  )
}
