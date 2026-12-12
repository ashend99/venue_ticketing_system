import { useEffect, useState } from 'react'

import { api } from '../api'
import { formatDateTime } from '../format'
import type { CentralFeed, CentralTenant } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

/** Central admin: which tenants need attention, and the history of health changes. */
export default function CentralHealthScreen() {
  const { time_zone: zone } = useDisplaySettings()
  const [tenants, setTenants] = useState<CentralTenant[]>([])
  const [feed, setFeed] = useState<CentralFeed | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api<CentralTenant[]>('GET', '/admin/central/tenants').then(setTenants, () =>
      setError('Could not load health.'),
    )
    api<CentralFeed>('GET', '/admin/central/feed').then(setFeed, () => undefined)
  }, [])

  const needAttention = tenants.filter((t) => t.state !== 'healthy' && t.status === 'active')

  return (
    <section>
      <h1>Health</h1>
      {error && <p role="alert">{error}</p>}
      <p>
        {needAttention.length === 0
          ? 'Every tenant is healthy.'
          : `${needAttention.length} tenant(s) need attention.`}
      </p>
      <ul>
        {needAttention.map((t) => (
          <li key={t.id}>
            {t.name}: {t.state} <small>({t.queue_size} events waiting)</small>
          </li>
        ))}
      </ul>
      <h2>Changes</h2>
      <ul>
        {feed?.alerts.map((a) => (
          <li key={a.id}>
            {formatDateTime(a.at, zone)} · {a.tenant}: {a.previous_state} to {a.state}
          </li>
        ))}
      </ul>
    </section>
  )
}
