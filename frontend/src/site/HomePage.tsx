import { useEffect, useState } from 'react'

import { api } from '../api'
import { formatDateTime, SALE_STATUS_LABEL, salesOpening } from '../format'
import type { EventInfo } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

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
            // Nothing to book yet: the card only announces the event and cannot be opened.
            const opening = salesOpening(event)
            const status = opening ? SALE_STATUS_LABEL.coming_soon : cardStatus(event)
            const price = fromPrice(event)
            const content = (
              <>
                {event.image_url ? (
                  <img src={event.image_url} alt="" loading="lazy" />
                ) : (
                  <div className="event-card-art" aria-hidden="true">
                    {event.name.slice(0, 1).toUpperCase()}
                  </div>
                )}
                <div className="event-card-body">
                  <h2>{event.name}</h2>
                  {event.description && <p className="event-card-text">{event.description}</p>}
                  {opening && (
                    <p className="event-card-opens">Sales open {formatDateTime(opening, zone)}</p>
                  )}
                  <p className="event-card-foot">
                    {status && (
                      <span className={status === 'On sale' ? 'tag good' : 'tag'}>{status}</span>
                    )}
                    {price && <span className="event-card-price">From {price}</span>}
                  </p>
                </div>
              </>
            )
            return (
              <li key={event.id} className={opening ? 'event-card soon' : 'event-card'}>
                {opening ? (
                  content
                ) : (
                  <a href={`/site/events/${event.id}`} aria-label={event.name}>
                    {content}
                  </a>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
