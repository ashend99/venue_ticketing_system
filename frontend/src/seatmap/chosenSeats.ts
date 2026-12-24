import { useState } from 'react'

/**
 * The seats picked but not yet held. A seat that somebody else takes in the meantime is dropped
 * from the pick at once, so it is never offered to the hold button.
 */
export function useChosenSeats(statusByKey: Map<string, string>) {
  const [picks, setPicks] = useState<string[]>([])
  const free = (key: string) => (statusByKey.get(key) ?? 'A') === 'A'
  const chosen = picks.filter(free)
  const lost = picks.filter((key) => !free(key))

  const toggle = (key: string) =>
    setPicks((current) => {
      if (current.includes(key)) return current.filter((k) => k !== key)
      return free(key) ? [...current, key] : current
    })

  return { chosen, lost, toggle, setPicks }
}
