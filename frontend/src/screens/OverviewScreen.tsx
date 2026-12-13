import { useEffect, useState } from 'react'

import { api } from '../api'
import { formatDateTime } from '../format'
import type { OverviewInfo } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

/** Today at a glance. Income is shown only to roles that may see money. */
export default function OverviewScreen() {
  const [data, setData] = useState<OverviewInfo | null>(null)
  const [error, setError] = useState('')
  const { time_zone: zone } = useDisplaySettings()

  useEffect(() => {
    api<OverviewInfo>('GET', '/admin/reports/overview').then(setData, () =>
      setError('Could not load the overview.'),
    )
  }, [])

  if (!data) return error ? <p role="alert">{error}</p> : <p>Loading…</p>
  const today = data.today

  return (
    <section>
      <h1>Overview</h1>
      <h2>Today, {data.day}</h2>
      <ul className="stats">
        <li>Tickets sold: {today.tickets_sold}</li>
        <li>Tickets cancelled: {today.tickets_cancelled}</li>
        {today.income_display !== undefined && (
          <>
            <li>Income: {today.income_display}</li>
            <li>Refunds: {today.refunds_display}</li>
            <li>Net: {today.net_display}</li>
          </>
        )}
      </ul>

      <h2>Next showings</h2>
      <table>
        <thead>
          <tr>
            <th>Showing</th>
            <th>Sold</th>
            <th>Held</th>
            <th>Free</th>
            <th>Filled</th>
          </tr>
        </thead>
        <tbody>
          {data.seats.map((s) => (
            <tr key={s.occurrence_id}>
              <td>
                {s.event} · {formatDateTime(s.starts_at, zone)}
              </td>
              <td>{s.sold}</td>
              <td>{s.held}</td>
              <td>{s.free}</td>
              <td>{s.percent_sold}%</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.seats.length === 0 && <p>No showings are coming up.</p>}

      <h2>Needs attention</h2>
      <p>
        {data.attention.refunds} refunds need staff · {data.attention.approvals} approvals waiting
      </p>
    </section>
  )
}
