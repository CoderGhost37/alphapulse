import { Moon, Sun } from 'lucide-react'
import { Button } from '../components/Button'
import type { Theme } from '../theme/theme'

interface ThemeToggleProps {
  theme: Theme
  onToggle: () => void
}

export function ThemeToggle({ theme, onToggle }: ThemeToggleProps) {
  const next = theme === 'dark' ? 'light' : 'dark'
  const Icon = theme === 'dark' ? Sun : Moon
  return (
    <Button variant="ghost" onClick={onToggle} aria-label={`Switch to ${next} theme`}>
      <Icon size={16} aria-hidden />
      <span>{theme === 'dark' ? 'Light' : 'Dark'}</span>
    </Button>
  )
}
