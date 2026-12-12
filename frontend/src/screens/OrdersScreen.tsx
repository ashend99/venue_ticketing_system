import { useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import { approvalFor as askApproval } from '../approvals'
import { useAuth } from '../AuthContext'
import { formatDateTime } from '../format'
import type { OrderRow, StaffOrder } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

/** Orders: find one, then resend, correct the email, change a seat, cancel or refund. */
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
  const [cancel, setCancel] = useState({
    keys: [] as string[],
    reason: '',
    refund: false,
    amount: '',
  })
  const [refund, setRefund] = useState({ amount: '', reason: '' })

  useEffect(() => {
    api<StaffOrder>('GET', `/admin/orders/${orderId}`).then(setOrder, () =>
      setMessage('Could not load this order.'),
    )
  }, [orderId])

  const approvalFor = (action: string) =>
    askApproval(modeFor(action), action, `order ${order?.reference}`)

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
      <p>Email: {order.email || 'none (printed tickets)'}</p>
      {order.channel && order.channel !== 'website' && (
        <p>
          Sold at the {order.channel} by {order.sold_by}
          {order.reason ? `: ${order.reason}` : ''}
        </p>
      )}
      <h2>Tickets</h2>
      <ul>
        {order.tickets.map((t) => (
          <li key={t.id}>
            Seat {t.seat_key}: {t.status}
          </li>
        ))}
      </ul>

      {order.refunds.length > 0 && (
        <>
          <h2>Refunds</h2>
          <ul>
            {order.refunds.map((r) => (
              <li key={r.id}>
                Refund of {r.amount_display}: {r.status} ({r.route.replace('_', ' ')})
              </li>
            ))}
          </ul>
        </>
      )}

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
          <h2>Cancel tickets</h2>
          <p>Cancelling frees the seats. Giving money back is a separate step.</p>
          {order.items
            .filter((i) => !i.cancelled)
            .map((i) => (
              <label key={i.seat_key}>
                <input
                  type="checkbox"
                  checked={cancel.keys.includes(i.seat_key)}
                  onChange={(e) =>
                    setCancel({
                      ...cancel,
                      keys: e.target.checked
                        ? [...cancel.keys, i.seat_key]
                        : cancel.keys.filter((k) => k !== i.seat_key),
                    })
                  }
                />
                Cancel seat {i.seat_key}
              </label>
            ))}
          <label>
            Reason
            <input
              value={cancel.reason}
              onChange={(e) => setCancel({ ...cancel, reason: e.target.value })}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={cancel.refund}
              onChange={(e) => setCancel({ ...cancel, refund: e.target.checked })}
            />
            Also refund
          </label>
          {cancel.refund && (
            <label>
              Refund amount (leave empty for what is owed for these seats)
              <input
                type="number"
                step="0.01"
                min="0"
                value={cancel.amount}
                onChange={(e) => setCancel({ ...cancel, amount: e.target.value })}
              />
            </label>
          )}
          <button
            type="button"
            onClick={() =>
              run('order.cancel', async (id) => {
                const second = cancel.refund ? await approvalFor('refund.create') : {}
                if (second.stop) {
                  setMessage(second.stop)
                  return null
                }
                const updated = await api<StaffOrder>('POST', `${base}/cancel`, {
                  seat_keys: cancel.keys,
                  reason: cancel.reason,
                  refund: cancel.refund,
                  refund_minor: cancel.amount ? Math.round(Number(cancel.amount) * 100) : undefined,
                  approval_id: id,
                  refund_approval_id: second.id,
                })
                setCancel({ keys: [], reason: '', refund: false, amount: '' })
                setMessage('Tickets cancelled.')
                return updated
              })
            }
          >
            {cancel.refund ? 'Cancel and refund' : 'Cancel tickets'}
          </button>

          <h2>Refund</h2>
          <p>
            Still refundable: {(order.refundable_minor / 100).toFixed(2)}. A refund on its own does
            not cancel any ticket.
          </p>
          <label>
            Amount to refund
            <input
              type="number"
              step="0.01"
              min="0"
              value={refund.amount}
              onChange={(e) => setRefund({ ...refund, amount: e.target.value })}
            />
          </label>
          <label>
            Reason for the refund
            <input
              value={refund.reason}
              onChange={(e) => setRefund({ ...refund, reason: e.target.value })}
            />
          </label>
          <button
            type="button"
            disabled={!refund.amount}
            onClick={() =>
              run('refund.create', async (id) => {
                const updated = await api<StaffOrder>('POST', `${base}/refunds`, {
                  amount_minor: Math.round(Number(refund.amount) * 100),
                  reason: refund.reason,
                  approval_id: id,
                })
                setRefund({ amount: '', reason: '' })
                setMessage('Refund sent.')
                return updated
              })
            }
          >
            Refund
          </button>
        </>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  )
}
