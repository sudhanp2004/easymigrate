import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { THEME_KEY, applyTheme, preferredTheme } from './theme'
import { ThemeToggle } from './ThemeToggle'

describe('dark mode', () => {
  beforeEach(() => {
    localStorage.clear()
    delete document.documentElement.dataset.theme
  })
  afterEach(cleanup)

  it('follows the device until a choice is made, then the choice', () => {
    expect(preferredTheme()).toBe('light') // jsdom has no dark preference
    localStorage.setItem(THEME_KEY, 'dark')
    expect(preferredTheme()).toBe('dark')
  })

  it('the toggle switches the page and remembers it', () => {
    applyTheme('light')
    render(<ThemeToggle />)
    const button = screen.getByRole('button', { name: /dark mode/i })
    expect(button).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(button)
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem(THEME_KEY)).toBe('dark')
    expect(button).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(button)
    expect(document.documentElement.dataset.theme).toBe('light')
  })
})
