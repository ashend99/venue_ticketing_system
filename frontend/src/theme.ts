/**
 * The look of the staff dashboard. Each person picks it for their own browser, so it is kept
 * there and not on the server. The buyer site is always dark and ignores it.
 */

export type ThemeChoice = 'light' | 'dark' | 'system'

const STORAGE_KEY = 'dashboard-theme'
const PREFERS_DARK = '(prefers-color-scheme: dark)'

/** What was chosen last in this browser. Light when nothing was, or storage is blocked. */
export function storedTheme(): ThemeChoice {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY)
    return value === 'dark' || value === 'system' ? value : 'light'
  } catch {
    return 'light'
  }
}

/** Marks the page with the theme to draw. The stylesheet reads `data-theme`. */
export function applyTheme(choice: ThemeChoice): void {
  const dark =
    choice === 'dark' || (choice === 'system' && !!window.matchMedia?.(PREFERS_DARK).matches)
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
}

/** Remembers the choice and shows it at once. */
export function chooseTheme(choice: ThemeChoice): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, choice)
  } catch {
    // Private windows may refuse storage; the theme still applies until the page is closed.
  }
  applyTheme(choice)
}

/** Applies the stored theme, and follows the device when that was the choice. */
export function startTheme(): void {
  applyTheme(storedTheme())
  window.matchMedia?.(PREFERS_DARK).addEventListener('change', () => {
    if (storedTheme() === 'system') applyTheme('system')
  })
}
