import { useEffect, useState } from 'react'

import { api } from './api'

/** One price a section offers, such as Adult or Child. */
export interface PriceOption {
  tier_id: string
  name: string
  price_minor: number
  price_display: string
}

/** The options of every section of a showing, by section key. The first is the default. */
export type SectionOptions = Record<string, PriceOption[]>

/** Loads the price options of a showing. Stays empty if they cannot be loaded. */
export function usePriceOptions(occurrenceId: string): SectionOptions {
  const [options, setOptions] = useState<SectionOptions>({})
  useEffect(() => {
    let live = true
    if (!occurrenceId) return
    api<SectionOptions>('GET', `/occurrences/${occurrenceId}/prices`).then(
      (loaded) => live && setOptions(loaded),
      () => live && setOptions({}),
    )
    return () => {
      live = false
    }
  }, [occurrenceId])
  return options
}

interface SeatRef {
  seat_key: string
  section: string
}

/**
 * Works out which seats need a ticket type chosen, and what each one currently is.
 *
 * Args:
 *   chosen: Keys of the picked seats.
 *   seats: Every seat of the layout, with its section.
 *   options: The showing's options by section.
 *   picked: What the person has chosen so far, by seat key.
 *
 * Returns:
 *   Seat key to price option ID for each picked seat whose section offers more than one option.
 *   A seat the person has not changed gets the section's default (its first option).
 */
export function ticketTypesFor(
  chosen: string[],
  seats: SeatRef[],
  options: SectionOptions,
  picked: Record<string, string>,
): Record<string, string> {
  const result: Record<string, string> = {}
  for (const key of chosen) {
    const section = seats.find((s) => s.seat_key === key)?.section
    const list = section ? options[section] : undefined
    if (list && list.length > 1) result[key] = picked[key] ?? list[0].tier_id
  }
  return result
}

/** The choices to send with a hold, or undefined when no seat has a choice to make. */
export function tiersToSend(
  chosen: string[],
  seats: SeatRef[],
  options: SectionOptions,
  picked: Record<string, string>,
): Record<string, string> | undefined {
  const types = ticketTypesFor(chosen, seats, options, picked)
  return Object.keys(types).length > 0 ? types : undefined
}

/**
 * A "Ticket type" choice for each picked seat whose section offers several prices.
 *
 * Shows nothing when every picked seat has only one price, so simple events look unchanged.
 */
export function TicketTypes({
  chosen,
  seats,
  options,
  picked,
  onPick,
}: {
  chosen: string[]
  seats: SeatRef[]
  options: SectionOptions
  picked: Record<string, string>
  onPick: (seatKey: string, tierId: string) => void
}) {
  const current = ticketTypesFor(chosen, seats, options, picked)
  const keys = Object.keys(current)
  if (keys.length === 0) return null

  return (
    <fieldset className="ticket-types">
      <legend>Ticket type for each seat</legend>
      {keys.map((key) => {
        const section = seats.find((s) => s.seat_key === key)?.section ?? ''
        return (
          <label key={key}>
            Seat {key}
            <select value={current[key]} onChange={(e) => onPick(key, e.target.value)}>
              {options[section].map((o) => (
                <option key={o.tier_id} value={o.tier_id}>
                  {o.name} ({o.price_display})
                </option>
              ))}
            </select>
          </label>
        )
      })}
      <small>The total is shown when you hold the seats.</small>
    </fieldset>
  )
}
