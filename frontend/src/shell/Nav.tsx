import { Lock, LogOut, type LucideIcon } from 'lucide-react'
import { NavLink, useNavigate } from 'react-router'
import { useLockPortfolio, useLogout, usePortfolioAccess } from '../api/auth'
import { SIDEBAR, showsOnlyPortfolio } from '../screens/registry'
import styles from './Nav.module.css'

export function Nav({ onNavigate, compact = false }: { onNavigate?: () => void; compact?: boolean }) {
  const locked = usePortfolioAccess() === 'locked'
  return (
    <nav aria-label="Main" className={styles.nav} data-compact={compact}>
      <ul className={styles.list}>
        {SIDEBAR.map((entry) => {
          const { id, path, label, icon: Icon } = entry
          const closed = locked && showsOnlyPortfolio(entry)
          return (
            <li key={id}>
              <NavLink
                to={path}
                end={path === '/'}
                onClick={onNavigate}
                title={compact ? (closed ? `${label}, locked` : label) : undefined}
                className={({ isActive }) => `${styles.link} ${isActive ? styles.active : ''}`}
              >
                <Icon size={18} aria-hidden />
                <span className={styles.label}>{label}</span>
                {closed && <Lock size={14} className={styles.lock} aria-hidden />}
                {closed && <span className="sr-only">, locked</span>}
              </NavLink>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}

/**
 * Lock portfolio and Log out, at the foot of the sidebar and of the phone menu. Lock portfolio
 * shows only while this browser has the portfolio unlocked. The unlock card is the way back in.
 */
export function AccountActions({ onDone, compact = false }: { onDone?: () => void; compact?: boolean }) {
  const access = usePortfolioAccess()
  const lock = useLockPortfolio()
  const logout = useLogout()
  const navigate = useNavigate()
  return (
    <div className={styles.actions} data-compact={compact}>
      {access === 'unlocked' && (
        <Action
          icon={Lock}
          label={lock.isPending ? 'Locking' : 'Lock portfolio'}
          compact={compact}
          disabled={lock.isPending}
          onClick={() => lock.mutate(undefined, { onSuccess: () => onDone?.() })}
        />
      )}
      <Action
        icon={LogOut}
        label={logout.isPending ? 'Logging out' : 'Log out'}
        compact={compact}
        disabled={logout.isPending}
        onClick={() =>
          logout.mutate(undefined, {
            onSuccess: () => {
              onDone?.()
              void navigate('/login', { replace: true })
            },
          })
        }
      />
      {lock.isError && (
        <p className={styles.problem} role="alert">
          Not locked: {lock.error.message}
        </p>
      )}
      {logout.isError && (
        <p className={styles.problem} role="alert">
          Not logged out: {logout.error.message}
        </p>
      )}
    </div>
  )
}

interface ActionProps {
  icon: LucideIcon
  label: string
  compact: boolean
  disabled: boolean
  onClick: () => void
}

function Action({ icon: Icon, label, compact, disabled, onClick }: ActionProps) {
  return (
    <button
      type="button"
      className={styles.link}
      disabled={disabled}
      aria-label={compact ? label : undefined}
      title={compact ? label : undefined}
      onClick={onClick}
    >
      <Icon size={18} aria-hidden />
      <span className={styles.label}>{label}</span>
    </button>
  )
}
