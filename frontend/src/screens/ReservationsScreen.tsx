import { useCallback, useEffect, useState } from 'react'

import { Notices } from '../ui'
import { api, ApiError } from '../api'
import { approvalFor } from '../approvals'
import { useAuth } from '../AuthContext'
import { formatDateTime } from '../format'
import type { BoxShowing, ReservationRow, SaleResult } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'
import { PrintView } from './PrintedTicketsScreen'

/** Reservations: keep seats for a named person, then release them or turn them into tickets. */
export default function ReservationsScreen() {
  const { modeFor } = useAuth()
  const { time_zone: zone } = useDisplaySettings()
  const [rows, setRows] = useState<ReservationRow[]>([])
  const [showings, setShowings] = useState<BoxShowing[]>([])
  const [form, setForm] = useState({
    occurrence: '',
    first: '',
    last: '',
    holder_name: '',
    note: '',
    ends_at: '',
  })
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [printId, setPrintId] = useState('')

  const load = useCallback(
    () =>
      api<ReservationRow[]>('GET', '/admin/reservations').then(setRows, () =>
        setError('Could not load the reservations.'),
      ),
    [],
  )

  useEffect(() => {
    void load()
    api<BoxShowing[]>('GET', '/admin/box-office/showings').then(
      (list) => {
        setShowings(list)
        if (list.length > 0) setForm((f) => ({ ...f, occurrence: list[0].id }))
      },
      () => undefined,
    )
  }, [load])

  /** Run an action, asking for the manager approval the role needs first. */
  async function act(action: string, summary: string, run: (approvalId?: string) => Promise<void>) {
    setError('')
    setMessage('')
    try {
      const found = await approvalFor(modeFor(action), action, summary)
      if (found.stop) {
        setError(found.stop)
        return
      }
      await run(found.id)
      await load()
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Something went wrong.')
    }
  }

  const reserve = () =>
    act('reservation.create', form.holder_name, async (approvalId) => {
      const found = await api<{ seat_keys: string[] }>(
        'GET',
        `/admin/occurrences/${form.occurrence}/seat-range?first=${encodeURIComponent(form.first)}&last=${encodeURIComponent(form.last)}`,
      )
      await api('POST', '/admin/reservations', {
        occurrence: form.occurrence,
        seat_keys: found.seat_keys,
        holder_name: form.holder_name,
        note: form.note,
        ends_at: new Date(form.ends_at).toISOString(),
        approval_id: approvalId,
      })
      setMessage(`Reserved ${found.seat_keys.length} seat(s).`)
    })

  const release = (row: ReservationRow) =>
    act('reservation.release', row.holder_name, async (approvalId) => {
      await api('POST', `/admin/reservations/${row.id}/release`, { approval_id: approvalId })
      setMessage('Released.')
    })

  const convert = (row: ReservationRow, method: 'cash' | 'free') =>
    act('reservation.convert', row.holder_name, async (approvalId) => {
      let extraId: string | undefined
      if (method === 'free') {
        const extra = await approvalFor(
          modeFor('order.complimentary'),
          'order.complimentary',
          row.holder_name,
        )
        if (extra.stop) throw new ApiError(403, extra.stop)
        extraId = extra.id
      }
      const sale = await api<SaleResult>('POST', `/admin/reservations/${row.id}/convert`, {
        method,
        reason: method === 'free' ? 'Reserved seats' : '',
        approval_id: approvalId,
        extra_approval_id: extraId,
      })
      setMessage(`Order ${sale.order.reference} made.`)
      setPrintId(sale.order.id)
    })

  if (printId) return <PrintView orderId={printId} onBack={() => setPrintId('')} />

  return (
    <section>
      <h1>Reservations</h1>
      <Notices message={message} />
      {error && <p role="alert">{error}</p>}
      <table>
        <thead>
          <tr>
            <th>For</th>
            <th>Showing</th>
            <th>Seats</th>
            <th>Ends</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <td>
                {row.holder_name}
                {row.note && <small> ({row.note})</small>}
              </td>
              <td>
                {row.event} · {formatDateTime(row.starts_at, zone)}
              </td>
              <td>{row.seat_keys.join(', ')}</td>
              <td>{formatDateTime(row.ends_at, zone)}</td>
              <td>
                <button type="button" onClick={() => void convert(row, 'cash')}>
                  Sell {row.holder_name}
                </button>
                <button type="button" onClick={() => void convert(row, 'free')}>
                  Give free {row.holder_name}
                </button>
                <button type="button" onClick={() => void release(row)}>
                  Release {row.holder_name}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length === 0 && <p>No active reservations.</p>}

      <h2>Reserve seats</h2>
      <label>
        Showing
        <select
          value={form.occurrence}
          onChange={(e) => setForm({ ...form, occurrence: e.target.value })}
        >
          {showings.map((s) => (
            <option key={s.id} value={s.id}>
              {s.event} · {formatDateTime(s.starts_at, zone)}
            </option>
          ))}
        </select>
      </label>
      <label>
        From seat
        <input value={form.first} onChange={(e) => setForm({ ...form, first: e.target.value })} />
      </label>
      <label>
        To seat
        <input value={form.last} onChange={(e) => setForm({ ...form, last: e.target.value })} />
      </label>
      <label>
        Who is it for
        <input
          value={form.holder_name}
          onChange={(e) => setForm({ ...form, holder_name: e.target.value })}
        />
      </label>
      <label>
        Note
        <input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
      </label>
      <label>
        Keep until
        <input
          type="datetime-local"
          value={form.ends_at}
          onChange={(e) => setForm({ ...form, ends_at: e.target.value })}
        />
      </label>
      <button
        type="button"
        onClick={() => void reserve()}
        disabled={!form.first || !form.holder_name || !form.ends_at}
      >
        Reserve
      </button>
    </section>
  )
}
