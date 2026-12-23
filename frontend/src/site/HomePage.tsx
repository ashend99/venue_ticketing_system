import { useEffect, useState } from 'react'

import { api } from '../api'
import { formatDateTime, SALE_STATUS_LABEL } from '../format'
import type { EventInfo } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

/** What the card says about when an event happens: the next date, and how many more follow. */
function whenText(event: EventInfo, zone: string): string {
  const dates = [...event.occurrences].sort((a, b) => a.starts_at.localeCompare(b.starts_at))
  if (dates.length === 0) return ''
  const more = dates.length - 1
  return `${formatDateTime(dates[0].starts_at, zone)}${more > 0 ? ` and ${more} more ${more === 1 ? 'date' : 'dates'}` : ''}`
}

/** The cheapest price, for "From Rs. 20.00". Empty when the event has no price yet. */
function fromPrice(event: EventInfo): string {
  if (event.tiers.length === 0) return ''
  const cheapest = event.tiers.reduce((a, b) => (b.amount_minor < a.amount_minor ? b : a))
  return cheapest.amount_display
}

/** The status shown on a card: On sale when any date can be booked, else the first date's. */
function cardStatus(event: EventInfo): string {
  if (event.occurrences.some((o) => o.sale_status === 'on_sale')) return 'On sale'
  const first = event.occurrences[0]
  return first ? (SALE_STATUS_LABEL[first.sale_status] ?? '') : ''
}

/** The buyer home page: every event with a published date, as cards. */
export default function HomePage() {
  const { time_zone: zone, tenant_name: tenant } = useDisplaySettings()
  const [events, setEvents] = useState<EventInfo[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api<EventInfo[]>('GET', '/events').then(setEvents, () =>
      setError('Could not load the events. Please try again.'),
    )
  }, [])

  return (
    <section className="site-home" aria-label="Events">
      <h1>{tenant ? `What's on at ${tenant}` : "What's on"}</h1>
      {error && <p role="alert">{error}</p>}
      {!events && !error && <p>Loading events…</p>}
      {events && events.length === 0 && (
        <p className="site-empty">There are no events on sale right now. Please check back soon.</p>
      )}
      {events && events.length > 0 && (
        <ul className="event-cards">
          {events.map((event) => {
            const status = cardStatus(event)
            const price = fromPrice(event)
            return (
              <li key={event.id} className="event-card">
                <a href={`/site/events/${event.id}`} aria-label={event.name}>
                  {event.image_url ? (
                    <img src={event.image_url} alt="" loading="lazy" />
                  ) : (
                    <div className="event-card-art" aria-hidden="true">
                      {event.name.slice(0, 1).toUpperCase()}
                    </div>
                  )}
                  <div className="event-card-body">
                    <h2>{event.name}</h2>
                    <p className="event-card-when">{whenText(event, zone)}</p>
                    {event.description && <p className="event-card-text">{event.description}</p>}
                    <p className="event-card-foot">
                      {status && (
                        <span className={status === 'On sale' ? 'tag good' : 'tag'}>{status}</span>
                      )}
                      {price && <span className="event-card-price">From {price}</span>}
                    </p>
                  </div>
                </a>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
