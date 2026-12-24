import { useEffect, useState } from 'react'

import { api, ApiError } from './api'
import { formatDateTime, SALE_STATUS_LABEL, salesOpening } from './format'
import SeatPicker from './SeatPicker'
import type { EventInfo, OccurrenceInfo } from './types'
import { useDisplaySettings } from './useDisplaySettings'

const DAYS_SHOWN = 14

/** Groups dates by the day they fall on in the organisation's time zone, in time order. */
function byDay(dates: OccurrenceInfo[], zone: string): { day: string; dates: OccurrenceInfo[] }[] {
  const dayOf = new Intl.DateTimeFormat('en-GB', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: zone,
  })
  const groups = new Map<string, OccurrenceInfo[]>()
  for (const d of [...dates].sort((a, b) => a.starts_at.localeCompare(b.starts_at))) {
    const day = dayOf.format(new Date(d.starts_at))
    groups.set(day, [...(groups.get(day) ?? []), d])
  }
  return [...groups].map(([day, list]) => ({ day, dates: list }))
}

/** The time of day on its own, such as "19:30". */
function timeOnly(iso: string, zone: string): string {
  return new Intl.DateTimeFormat('en-GB', { timeStyle: 'short', timeZone: zone }).format(
    new Date(iso),
  )
}

/** The page a buyer sees for one event: details, a date and time to choose, then the seats. */
export default function BuyerEventPage({ eventId }: { eventId: string }) {
  const { time_zone: zone } = useDisplaySettings()
  const [event, setEvent] = useState<EventInfo | null>(null)
  const [error, setError] = useState('')
  const [pick, setPick] = useState('')
  const [daysShown, setDaysShown] = useState(DAYS_SHOWN)

  useEffect(() => {
    api<EventInfo>('GET', `/events/${eventId}`).then(setEvent, (caught) =>
      setError(
        caught instanceof ApiError && caught.status === 404
          ? 'This event is not available.'
          : 'Could not load this event.',
      ),
    )
  }, [eventId])

  if (error)
    return (
      <div className="site-page">
        <p role="alert">{error}</p>
        <p>
          <a href="/site">See all events</a>
        </p>
      </div>
    )
  if (!event) return <p>Loading…</p>

  const dates = event.occurrences
  // One date means nothing to choose, so no picker is shown.
  const chosen = dates.length === 1 ? dates[0] : dates.find((d) => d.id === pick)
  const days = byDay(dates, zone)
  // Before booking opens there are no dates or seats to choose, even by typing the address.
  const opening = salesOpening(event)

  return (
    <div className="site-page">
      <p>
        <a className="back-link" href="/site">
          ← All events
        </a>
      </p>
      <div className="event-hero">
        {event.image_url && <img src={event.image_url} alt="" />}
        <div>
          <h1>{event.name}</h1>
          {event.description && <p className="event-hero-text">{event.description}</p>}
          {event.tiers.length > 0 && (
            <ul className="price-chips" aria-label="Prices">
              {event.tiers.map((tier) => (
                <li key={tier.id}>
                  {tier.name}: <strong>{tier.amount_display}</strong>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {opening ? (
        <p role="status">
          Tickets are not on sale yet. Sales open {formatDateTime(opening, zone)}.
        </p>
      ) : (
        <>
          <section className="site-step" aria-label="Date and time">
            <h2>
              <span className="step-no">1</span>{' '}
              {dates.length > 1 ? 'Choose a date and time' : 'Date'}
            </h2>
            {dates.length > 1 ? (
              <>
                {days.slice(0, daysShown).map(({ day, dates: list }) => (
                  <div key={day} className="day-row">
                    <strong>{day}</strong>
                    <span className="time-chips">
                      {list.map((d) => (
                        <button
                          key={d.id}
                          type="button"
                          className="time-chip"
                          aria-pressed={chosen?.id === d.id}
                          aria-label={formatDateTime(d.starts_at, zone)}
                          disabled={d.sale_status === 'cancelled'}
                          onClick={() => setPick(d.id)}
                        >
                          {timeOnly(d.starts_at, zone)}
                        </button>
                      ))}
                    </span>
                  </div>
                ))}
                {days.length > daysShown && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => setDaysShown(daysShown + DAYS_SHOWN)}
                  >
                    Show more days
                  </button>
                )}
              </>
            ) : (
              chosen && <p className="site-when">{formatDateTime(chosen.starts_at, zone)}</p>
            )}
            {chosen && (
              <p className="site-where">
                <span className="tag">{SALE_STATUS_LABEL[chosen.sale_status]}</span>
                {chosen.location && ` ${chosen.room}, ${chosen.location}`}
                {dates.length > 1 && ` · ${formatDateTime(chosen.starts_at, zone)}`}
              </p>
            )}
          </section>

          {chosen?.sale_status === 'postponed' && (
            <p role="status">
              This date was postponed.{' '}
              {chosen.postponement?.new_starts_at
                ? `New date: ${formatDateTime(chosen.postponement.new_starts_at, zone)}.`
                : 'The new date is not known yet.'}{' '}
              {chosen.postponement?.message}
            </p>
          )}
          {chosen && chosen.sale_status === 'coming_soon' && (
            <p role="status">Tickets for this date are not on sale yet. Please check back soon.</p>
          )}
          {chosen?.sale_status === 'closed' && (
            <p role="status">Sales for this date have closed.</p>
          )}

          {chosen?.sale_status === 'on_sale' && (
            <SeatPicker key={chosen.id} occurrenceId={chosen.id} layoutId={chosen.layout_id} />
          )}
        </>
      )}
    </div>
  )
}
