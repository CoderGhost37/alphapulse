import { LogIn } from 'lucide-react'
import { useEffect, useId, useState, type FormEvent } from 'react'
import { Navigate, useNavigate, useSearchParams } from 'react-router'
import { safeNext, useAuthState, useLogin } from '../api/auth'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { Button } from '../components/Button'
import { Logo } from '../shell/Logo'
import { ThemeToggle } from '../shell/ThemeToggle'
import { useTheme } from '../theme/theme'
import styles from './LoginScreen.module.css'

const COOKIE_NOT_KEPT =
  'The password was right, but the browser did not keep the session cookie. If you reach AlphaPulse over plain HTTP, serve it over HTTPS with tailscale serve, or set AUTH_COOKIE_SECURE=false for the api.'

/** The one password field. Sessions last 30 days from last use, so there is no "remember me". */
export function LoginScreen() {
  const { theme, toggleTheme } = useTheme()
  const [params] = useSearchParams()
  const next = safeNext(params.get('next'))
  const navigate = useNavigate()
  const state = useAuthState()
  const login = useLogin()
  const [password, setPassword] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const fieldId = useId()
  const problemId = useId()

  useEffect(() => {
    document.title = 'Log in · AlphaPulse'
  }, [])

  if (state.data?.authenticated && !login.isPending) return <Navigate to={next} replace />

  const noPassword = state.data?.password_set === false

  function submit(event: FormEvent) {
    event.preventDefault()
    setProblem(null)
    login.mutate(password, {
      onSuccess: (after) => {
        setPassword('')
        if (after.authenticated) void navigate(next, { replace: true })
        else setProblem(COOKIE_NOT_KEPT)
      },
      onError: (error) => setProblem(error.message),
    })
  }

  return (
    <div className={styles.page}>
      <div className={styles.theme}>
        <ThemeToggle theme={theme} onToggle={toggleTheme} />
      </div>
      <main className={styles.panel}>
        <Logo />
        <h1 className={styles.title}>Log in</h1>
        {state.isPending ? (
          <LoadingSkeleton shapes={['form']}>Checking the login session.</LoadingSkeleton>
        ) : noPassword ? (
          <div className={styles.notice} role="alert">
            <p>No password is set yet, so the app stays locked.</p>
            <p>
              On the server, run <code>uv run alphapulse auth set-password</code> in <code>backend/</code>, then
              reload this page.
            </p>
          </div>
        ) : (
          <form className={styles.form} onSubmit={submit} noValidate>
            <label className={styles.field} htmlFor={fieldId}>
              Password
            </label>
            <Input
              id={fieldId}
              className={styles.input}
              type="password"
              name="password"
              autoComplete="current-password"
              autoFocus
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              aria-invalid={problem ? true : undefined}
              aria-describedby={problem ? problemId : undefined}
            />
            {problem && (
              <p id={problemId} className={styles.problem} role="alert">
                {problem}
              </p>
            )}
            <Button type="submit" variant="primary" disabled={login.isPending || password === ''}>
              <LogIn size={16} aria-hidden />
              {login.isPending ? 'Logging in' : 'Log in'}
            </Button>
          </form>
        )}
        {state.isError && !noPassword && (
          <p className={styles.hint}>The API did not say whether a password is set. You can still try to log in.</p>
        )}
      </main>
    </div>
  )
}
