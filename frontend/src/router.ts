import { useCallback, useEffect, useState } from 'react'

/** While set, leaving the current screen has to be agreed to first. */
let guard: { hash: string; ask: (proceed: () => void) => void } | null = null

// Registered when this file loads, so it runs before any screen hears about the change. It puts
// the address back when the browser's Back button (or a typed address) would leave unsaved work.
window.addEventListener('hashchange', (event) => {
  if (!guard || window.location.hash === guard.hash) return
  const target = window.location.hash
  event.stopImmediatePropagation()
  window.history.replaceState(null, '', guard.hash || window.location.pathname)
  guard.ask(() => {
    guard = null
    window.location.hash = target
  })
})

/**
 * Stops the user leaving this screen until `ask` lets them, while `active` is true. Closing or
 * reloading the tab shows the browser's own warning.
 */
export function useLeaveGuard(active: boolean, ask: (proceed: () => void) => void) {
  useEffect(() => {
    if (!active) return
    const mine = { hash: window.location.hash, ask }
    guard = mine
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => {
      if (guard === mine) guard = null
      window.removeEventListener('beforeunload', warn)
    }
  }, [active, ask])
}

/** Reads the path part of the address after the `#`, e.g. `#/events/abc` gives `['events', 'abc']`. */
function readHash(): string[] {
  return window.location.hash.replace(/^#\/?/, '').split('/').filter(Boolean)
}

/**
 * A tiny router that keeps the current screen in the address (`#/orders/<id>`).
 *
 * This makes the browser's Back and Forward buttons work, and a refresh keeps the user where they were.
 *
 * Returns:
 *   The path pieces and a function to go to a new path (`go('events', id)`).
 */
export function useRoute(): [string[], (...parts: string[]) => void] {
  const [parts, setParts] = useState(readHash)

  useEffect(() => {
    const onChange = () => setParts(readHash())
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])

  const go = useCallback((...next: string[]) => {
    const move = () => {
      // Update at once; the address change event only arrives a moment later.
      setParts(next)
      window.location.hash = `/${next.join('/')}`
    }
    if (guard) {
      guard.ask(() => {
        guard = null
        move()
      })
    } else move()
  }, [])

  return [parts, go]
}
