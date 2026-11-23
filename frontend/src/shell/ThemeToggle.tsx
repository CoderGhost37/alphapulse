import { Moon, Sun } from 'lucide-react'
import { Button } from '../components/Button'
import type { Theme } from '../theme/theme'

interface ThemeToggleProps {
  theme: Theme
  onToggle: () => void
  compact?: boolean
}

export function ThemeToggle({ theme, onToggle, compact = false }: ThemeToggleProps) {
  const next = theme === 'dark' ? 'light' : 'dark'
  const label = `Switch to ${next} theme`
  const Icon = theme === 'dark' ? Sun : Moon
  return (
    <Button variant="ghost" onClick={onToggle} aria-label={label} title={compact ? label : undefined}>
      <Icon size={16} aria-hidden />
      {!compact && <span>{theme === 'dark' ? 'Light' : 'Dark'}</span>}
    </Button>
  )
}
