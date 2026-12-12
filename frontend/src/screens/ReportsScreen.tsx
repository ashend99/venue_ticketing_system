import { useCallback, useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import { useAuth } from '../AuthContext'
import { formatDateTime } from '../format'
import type { ExportRow, SalesRow, SeatsRow } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

type Group = 'day' | 'occurrence' | 'channel' | 'tier'
const GROUP_LABEL: Record<Group, string> = {
  day: 'Day',
  occurrence: 'Showing',
  channel: 'Channel',
  tier: 'Price tier',
}

interface Takings {
  day: string
  staff: string
  method: string
  count: number
  amount_display: string
}

function isoDay(offset: number): string {
  const d = new Date()
  d.setDate(d.getDate() + offset)
  return d.toISOString().slice(0, 10)
}

/** Reports: sales, seats filled, desk takings and CSV exports. Each part follows permissions. */
export default function ReportsScreen() {
  const { modeFor } = useAuth()
  const { time_zone: zone } = useDisplaySettings()
  const money = modeFor('report.view_sales') === 'allowed'
  const canExport =
    modeFor('report.export') === 'allowed' || modeFor('report.export_contacts') !== 'not_allowed'
  const [range, setRange] = useState({ from: isoDay(-6), to: isoDay(0) })
  const [group, setGroup] = useState<Group>('day')
  const [sales, setSales] = useState<{ rows: SalesRow[]; totals: SalesRow } | null>(null)
  const [seats, setSeats] = useState<SeatsRow[]>([])
  const [takings, setTakings] = useState<Takings[]>([])
  const [jobs, setJobs] = useState<ExportRow[]>([])
  const [kind, setKind] = useState('sales')
  const [error, setError] = useState('')

  const fail = (caught: unknown) =>
    setError(caught instanceof ApiError ? caught.message : 'Something went wrong.')

  const loadJobs = useCallback(() => {
    if (canExport) api<ExportRow[]>('GET', '/admin/reports/exports').then(setJobs, () => undefined)
  }, [canExport])

  useEffect(() => {
    api<SeatsRow[]>('GET', '/admin/reports/seats').then(setSeats, () => undefined)
    loadJobs()
  }, [loadJobs])

  useEffect(() => {
    if (!money) return
    const query = `date_from=${range.from}&date_to=${range.to}`
    api<{ rows: SalesRow[]; totals: SalesRow }>(
      'GET',
      `/admin/reports/sales?group=${group}&${query}`,
    ).then(setSales, fail)
    api<{ takings: Takings[] }>('GET', `/admin/reports/desk-takings?${query}`).then(
      (data) => setTakings(data.takings),
      () => undefined,
    )
  }, [money, range, group])

  async function requestExport() {
    setError('')
    try {
      await api('POST', '/admin/reports/exports', {
        kind,
        date_from: range.from,
        date_to: range.to,
      })
      loadJobs()
    } catch (caught) {
      fail(caught)
    }
  }

  return (
    <section>
      <h1>Reports</h1>
      {error && <p role="alert">{error}</p>}
      <label>
        From
        <input
          type="date"
          value={range.from}
          onChange={(e) => setRange({ ...range, from: e.target.value })}
        />
      </label>
      <label>
        To
        <input
          type="date"
          value={range.to}
          onChange={(e) => setRange({ ...range, to: e.target.value })}
        />
      </label>

      {money && (
        <>
          <h2>Sales</h2>
          <label>
            Group by
            <select value={group} onChange={(e) => setGroup(e.target.value as Group)}>
              {(Object.keys(GROUP_LABEL) as Group[]).map((g) => (
                <option key={g} value={g}>
                  {GROUP_LABEL[g]}
                </option>
              ))}
            </select>
          </label>
          <table>
            <thead>
              <tr>
                <th>{GROUP_LABEL[group]}</th>
                <th>Sold</th>
                <th>Cancelled</th>
                <th>Income</th>
                <th>Refunds</th>
                <th>Net</th>
              </tr>
            </thead>
            <tbody>
              {sales?.rows.map((r) => (
                <tr key={r.key}>
                  <td>{r.label}</td>
                  <td>{r.tickets_sold}</td>
                  <td>{r.tickets_cancelled}</td>
                  <td>{r.income_display}</td>
                  <td>{r.refunds_display}</td>
                  <td>{r.net_display}</td>
                </tr>
              ))}
              {sales && (
                <tr>
                  <th>Total</th>
                  <th>{sales.totals.tickets_sold}</th>
                  <th>{sales.totals.tickets_cancelled}</th>
                  <th>{sales.totals.income_display}</th>
                  <th>{sales.totals.refunds_display}</th>
                  <th>{sales.totals.net_display}</th>
                </tr>
              )}
            </tbody>
          </table>

          <h2>Desk takings</h2>
          <table>
            <thead>
              <tr>
                <th>Day</th>
                <th>Staff</th>
                <th>Method</th>
                <th>Payments</th>
                <th>Amount</th>
              </tr>
            </thead>
            <tbody>
              {takings.map((t) => (
                <tr key={`${t.day}-${t.staff}-${t.method}`}>
                  <td>{t.day}</td>
                  <td>{t.staff}</td>
                  <td>{t.method === 'cash' ? 'Cash' : 'Card machine'}</td>
                  <td>{t.count}</td>
                  <td>{t.amount_display}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {takings.length === 0 && <p>No desk payments in this range.</p>}
        </>
      )}

      <h2>Seats filled</h2>
      <table>
        <thead>
          <tr>
            <th>Showing</th>
            <th>Sold</th>
            <th>Held</th>
            <th>Reserved</th>
            <th>Blocked</th>
            <th>Free</th>
            <th>Filled</th>
          </tr>
        </thead>
        <tbody>
          {seats.map((s) => (
            <tr key={s.occurrence_id}>
              <td>
                {s.event} · {formatDateTime(s.starts_at, zone)}
              </td>
              <td>{s.sold}</td>
              <td>{s.held}</td>
              <td>{s.reserved}</td>
              <td>{s.blocked}</td>
              <td>{s.free}</td>
              <td>{s.percent_sold}%</td>
            </tr>
          ))}
        </tbody>
      </table>

      {canExport && (
        <>
          <h2>Exports</h2>
          <label>
            What to export
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="sales">Sales by showing</option>
              <option value="desk_takings">Desk takings</option>
              <option value="contacts">Buyers' contact details</option>
            </select>
          </label>
          <button type="button" onClick={() => void requestExport()}>
            Export {range.from} to {range.to}
          </button>
          <ul>
            {jobs.map((j) => (
              <li key={j.id}>
                {j.kind} {j.date_from} to {j.date_to}:{' '}
                {j.status === 'ready' ? (
                  <a href={`/api/v1/admin/reports/exports/${j.id}/download`}>
                    Download {j.filename}
                  </a>
                ) : (
                  j.status
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}
