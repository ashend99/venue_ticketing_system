import { useEffect, useState } from 'react'

import { api } from '../api'
import { formatDateTime } from '../format'
import type { CentralFeed } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

/** Central admin: the latest events received from tenants. */
export default function CentralEventsScreen() {
  const { time_zone: zone } = useDisplaySettings()
  const [feed, setFeed] = useState<CentralFeed | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api<CentralFeed>('GET', '/admin/central/feed').then(setFeed, () =>
      setError('Could not load events.'),
    )
  }, [])

  return (
    <section>
      <h1>Events</h1>
      {error && <p role="alert">{error}</p>}
      <table>
        <thead>
          <tr>
            <th>When</th>
            <th>Tenant</th>
            <th>Event</th>
          </tr>
        </thead>
        <tbody>
          {feed?.events.map((e) => (
            <tr key={e.id}>
              <td>{formatDateTime(e.occurred_at, zone)}</td>
              <td>{e.tenant}</td>
              <td>{e.type}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {feed && feed.events.length === 0 && <p>No events received yet.</p>}
    </section>
  )
}
