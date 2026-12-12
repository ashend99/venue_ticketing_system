import { useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import { useAuth } from '../AuthContext'
import { formatDateTime } from '../format'
import type { Approval, OrderRow, StaffOrder } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

const ACTION_LABEL: Record<string, string> = {
  'order.correct_email': "Correct an order's email",
  'order.change_seat': "Change a buyer's seat",
  'order.waive_difference': 'Waive a price difference',
}

/** Orders: find one, then resend, correct the email or change a seat. */
export default function OrdersScreen() {
  const [query, setQuery] = useState('')
  const [rows, setRows] = useState<OrderRow[]>([])
  const [openId, setOpenId] = useState('')
  const { time_zone: zone } = useDisplaySettings()

  useEffect(() => {
    api<OrderRow[]>('GET', `/admin/orders?q=${encodeURIComponent(query)}`).then(setRows, () =>
      setRows([]),
    )
  }, [query])

  if (openId) return <OrderPage orderId={openId} onBack={() => setOpenId('')} />

  return (
    <section>
      <h1>Orders</h1>
      <label>
        Find by reference or email
        <input value={query} onChange={(e) => setQuery(e.target.value)} />
      </label>
      <table>
        <thead>
          <tr>
            <th>Reference</th>
            <th>Email</th>
            <th>Event</th>
            <th>Status</th>
            <th>Total</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <td>
                <button type="button" onClick={() => setOpenId(row.id)}>
                  {row.reference}
                </button>
              </td>
              <td>{row.email}</td>
              <td>
                {row.event} · {formatDateTime(row.starts_at, zone)}
              </td>
              <td>{row.status}</td>
              <td>{row.total_display}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length === 0 && <p>No orders found.</p>}
    </section>
  )
}

function OrderPage({ orderId, onBack }: { orderId: string; onBack: () => void }) {
  const { modeFor } = useAuth()
  const { time_zone: zone } = useDisplaySettings()
  const [order, setOrder] = useState<StaffOrder | null>(null)
  const [message, setMessage] = useState('')
  const [email, setEmail] = useState('')
  const [change, setChange] = useState({ old: '', next: '', settle: '', reference: '' })

  useEffect(() => {
    api<StaffOrder>('GET', `/admin/orders/${orderId}`).then(setOrder, () =>
      setMessage('Could not load this order.'),
    )
  }, [orderId])

  /** Finds an approved request for an action, or asks for one when the role needs it. */
  async function approvalFor(action: string): Promise<{ id?: string; stop?: string }> {
    if (modeFor(action) !== 'needs_approval') return {}
    const mine = await api<Approval[]>('GET', '/admin/approvals?status=approved')
    const found = mine.find((a) => a.action === action)
    if (found) return { id: found.id }
    await api('POST', '/admin/approvals', {
      action,
      summary: `${ACTION_LABEL[action]}: order ${order?.reference}`,
    })
    return {
      stop: "This needs a manager's approval. We asked for it. Try again once it is approved.",
    }
  }

  async function run(action: string, send: (approvalId?: string) => Promise<StaffOrder | null>) {
    setMessage('')
    try {
      const approval = await approvalFor(action)
      if (approval.stop) return setMessage(approval.stop)
      const updated = await send(approval.id)
      if (updated) setOrder(updated)
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : 'That did not work.')
    }
  }

  if (!order) return message ? <p role="alert">{message}</p> : <p>Loading…</p>
  const base = `/admin/orders/${order.id}`

  return (
    <section>
      <button type="button" onClick={onBack}>
        Back to orders
      </button>
      <h1>Order {order.reference}</h1>
      <p>
        {order.occurrence.event} · {formatDateTime(order.occurrence.starts_at, zone)} ·{' '}
        {order.status} · {order.total_display}
      </p>
      <p>Email: {order.email}</p>
      <h2>Tickets</h2>
      <ul>
        {order.tickets.map((t) => (
          <li key={t.id}>
            Seat {t.seat_key}: {t.status}
          </li>
        ))}
      </ul>

      {order.status === 'paid' && (
        <>
          <button
            type="button"
            onClick={() =>
              run('order.resend', async () => {
                await api('POST', `${base}/resend`, {})
                setMessage(`Sent again to ${order.email}.`)
                return null
              })
            }
          >
            Resend tickets
          </button>

          <h2>Correct the email</h2>
          <label>
            New email
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <button
            type="button"
            disabled={!email}
            onClick={() =>
              run('order.correct_email', (id) =>
                api<StaffOrder>('PATCH', `${base}/contact`, { email, approval_id: id }),
              )
            }
          >
            Correct email
          </button>

          <h2>Change a seat</h2>
          <label>
            Seat to change
            <select
              value={change.old}
              onChange={(e) => setChange({ ...change, old: e.target.value })}
            >
              <option value="">Select…</option>
              {order.items.map((i) => (
                <option key={i.seat_key} value={i.seat_key}>
                  {i.seat_key} ({i.price_display})
                </option>
              ))}
            </select>
          </label>
          <label>
            New seat
            <input
              value={change.next}
              onChange={(e) => setChange({ ...change, next: e.target.value })}
            />
          </label>
          <label>
            If the new seat costs more
            <select
              value={change.settle}
              onChange={(e) => setChange({ ...change, settle: e.target.value })}
            >
              <option value="">Use the usual way</option>
              <option value="desk">Collected at the desk</option>
              <option value="link">Send a payment link</option>
              <option value="waive">Waive the difference</option>
            </select>
          </label>
          {change.settle === 'desk' && (
            <label>
              Cash or card machine reference
              <input
                value={change.reference}
                onChange={(e) => setChange({ ...change, reference: e.target.value })}
              />
            </label>
          )}
          <button
            type="button"
            disabled={!change.old || !change.next}
            onClick={() =>
              run('order.change_seat', async (id) => {
                const waiveId =
                  change.settle === 'waive' &&
                  modeFor('order.waive_difference') === 'needs_approval'
                    ? (await approvalFor('order.waive_difference')).id
                    : undefined
                const result = await api<{ order: StaffOrder; payment?: { status: string } }>(
                  'POST',
                  `${base}/seat-changes`,
                  {
                    old_seat: change.old,
                    new_seat: change.next,
                    settle: change.settle,
                    reference: change.reference,
                    approval_id: id,
                    waive_approval_id: waiveId,
                  },
                )
                setMessage(
                  result.payment
                    ? 'A payment link was sent. The buyer keeps the old seat until it is paid.'
                    : 'Seat changed.',
                )
                return result.order
              })
            }
          >
            Change seat
          </button>

          {order.seat_changes.length > 0 && (
            <>
              <h2>Seat changes</h2>
              <ul>
                {order.seat_changes.map((c) => (
                  <li key={c.id}>
                    {c.old_seat_key} to {c.new_seat_key}: {c.status}, {c.settlement}
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  )
}
