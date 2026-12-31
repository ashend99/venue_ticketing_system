import { afterEach, describe, expect, it, vi } from 'vitest'

import { applyTheme, chooseTheme, startTheme, storedTheme } from './theme'

const theme = () => document.documentElement.dataset.theme

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  window.localStorage.clear()
  delete document.documentElement.dataset.theme
})

/** Pretends the device prefers dark or light, and returns a way to change its mind. */
function device(dark: boolean) {
  const state = { matches: dark, change: () => {} }
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return state.matches
    },
    addEventListener: (_: string, listener: () => void) => (state.change = listener),
  }))
  return state
}

describe('dashboard theme', () => {
  it('is light until something else is chosen, and remembers the choice', () => {
    expect(storedTheme()).toBe('light')
    chooseTheme('dark')
    expect(storedTheme()).toBe('dark')
    expect(theme()).toBe('dark')
    chooseTheme('light')
    expect(theme()).toBe('light')
  })

  it('follows the device when asked to', () => {
    const phone = device(false)
    chooseTheme('system')
    startTheme()
    expect(theme()).toBe('light')
    phone.matches = true
    phone.change()
    expect(theme()).toBe('dark')

    // A fixed choice does not move with the device.
    chooseTheme('light')
    phone.change()
    expect(theme()).toBe('light')
  })

  it('still works where storage is blocked', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(storedTheme()).toBe('light')
    chooseTheme('dark')
    expect(theme()).toBe('dark')
    applyTheme('system')
    expect(theme()).toBe('light')
  })
})
