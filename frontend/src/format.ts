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
