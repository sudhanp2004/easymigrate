// Light or dark for the hosted site. The choice is kept in this browser; until it is made,
// the device's own setting decides. The CSS reads it from `data-theme` on <html>.
import { useCallback, useState } from 'react'

export type Theme = 'light' | 'dark'
export const THEME_KEY = 'easymigrate.theme'

function stored(): Theme | null {
  try {
    const value = localStorage.getItem(THEME_KEY)
    return value === 'light' || value === 'dark' ? value : null
  } catch {
    return null
  }
}

export function preferredTheme(): Theme {
  return (
    stored() ?? (window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
  )
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme
}

export function useTheme(): { theme: Theme; toggle: () => void } {
  const [theme, setTheme] = useState<Theme>(
    () => (document.documentElement.dataset.theme as Theme | undefined) ?? preferredTheme(),
  )
  const toggle = useCallback(() => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark'
    applyTheme(next)
    try {
      localStorage.setItem(THEME_KEY, next)
    } catch {
      // private mode: the choice lasts until the page closes
    }
    setTheme(next)
  }, [theme])
  return { theme, toggle }
}
