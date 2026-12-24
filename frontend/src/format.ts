import type { EventInfo } from './types'

/** Date and time display in the tenant's time zone. */

export function formatDateTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat('en-GB', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone,
  }).format(new Date(iso))
}

/** Friendly words for a sale status. */
export const SALE_STATUS_LABEL: Record<string, string> = {
  draft: 'Draft',
  coming_soon: 'Coming soon',
  on_sale: 'On sale',
  closed: 'Sales closed',
  paused: 'Sales paused',
  cancelled: 'Cancelled',
  postponed: 'Postponed',
}

/** Turns an ISO time into the `YYYY-MM-DDTHH:mm` text a datetime-local input expects. */
export function toLocalInput(iso: string): string {
  const date = new Date(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/**
 * When booking starts, for an event with nothing on sale yet: the earliest opening of its
 * "coming soon" dates. Null when something can be booked, or nothing is waiting to open.
 */
export function salesOpening(event: EventInfo): string | null {
  if (event.occurrences.some((o) => o.sale_status === 'on_sale')) return null
  const openings = event.occurrences
    .filter((o) => o.sale_status === 'coming_soon')
    .map((o) => o.public_sales_open_at)
    .sort((a, b) => a.localeCompare(b))
  return openings[0] ?? null
}
