import { useEffect, useState } from 'react'

import { api, ApiError } from './api'
import { formatDateTime, SALE_STATUS_LABEL } from './format'
import SeatPicker from './SeatPicker'
import type { EventInfo } from './types'
import { useDisplaySettings } from './useDisplaySettings'

/** The page a buyer sees for one event. No sign-in. Seat selection arrives with booking. */
export default function BuyerEventPage({ eventId }: { eventId: string }) {
  const { time_zone: zone, tenant_name: tenant } = useDisplaySettings()
  const [event, setEvent] = useState<EventInfo | null>(null)
  const [error, setError] = useState('')
  const [pick, setPick] = useState('')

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
      <main className="card buyer">
        <p role="alert">{error}</p>
      </main>
    )
  if (!event) return <p>Loading…</p>

  const dates = event.occurrences
  // One date means nothing to choose, so no picker is shown.
  const chosen = dates.length === 1 ? dates[0] : dates.find((d) => d.id === pick)

  return (
    <main className="card buyer">
      {tenant && (
        <p>
          <small>{tenant}</small>
        </p>
      )}
      <h1>{event.name}</h1>
      {event.image_url && <img src={event.image_url} alt="" width={320} />}
      <p>{event.description}</p>

      {dates.length > 1 ? (
        <label>
          Choose a date and time
          <select value={pick} onChange={(e) => setPick(e.target.value)}>
            <option value="">Select…</option>
            {dates.map((d) => (
              <option key={d.id} value={d.id}>
                {formatDateTime(d.starts_at, zone)}
              </option>
            ))}
          </select>
        </label>
      ) : (
        chosen && <p>{formatDateTime(chosen.starts_at, zone)}</p>
      )}

      {chosen && (
        <p>
          {SALE_STATUS_LABEL[chosen.sale_status]}
          {(dates.length > 1 || event.occurrences.length > 0) &&
            chosen.location &&
            ` · ${chosen.room}, ${chosen.location}`}
        </p>
      )}

      {chosen?.sale_status === 'postponed' && (
        <p role="status">
          This date was postponed.{' '}
          {chosen.postponement?.new_starts_at
            ? `New date: ${formatDateTime(chosen.postponement.new_starts_at, zone)}.`
            : 'The new date is not known yet.'}{' '}
          {chosen.postponement?.message}
        </p>
      )}

      {chosen?.sale_status === 'on_sale' && (
        <SeatPicker key={chosen.id} occurrenceId={chosen.id} layoutId={chosen.layout_id} />
      )}

      <h2>Prices</h2>
      <ul>
        {event.tiers.map((tier) => (
          <li key={tier.id}>
            {tier.name}: {tier.amount_display}
          </li>
        ))}
      </ul>
    </main>
  )
}
