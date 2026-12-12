import { useEffect, useState } from 'react'

import { api, ApiError } from './api'
import { formatDateTime } from './format'
import type { OrderInfo } from './types'
import { useDisplaySettings } from './useDisplaySettings'

const POLL_MS = 3000

/** The confirmation page. Payment is confirmed by the provider's notice, so this page polls. */
export default function OrderPage({ orderId, token }: { orderId: string; token: string }) {
  const { time_zone: zone } = useDisplaySettings()
  const [order, setOrder] = useState<OrderInfo | null>(null)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const query = token ? `?token=${encodeURIComponent(token)}` : ''

  useEffect(() => {
    let live = true
    const load = () =>
      api<OrderInfo>('GET', `/orders/${orderId}${query}`).then(
        (data) => live && setOrder(data),
        (caught) =>
          live &&
          setError(
            caught instanceof ApiError && caught.status === 404
              ? 'We could not find this order. Use the link from your email.'
              : 'Could not load this order.',
          ),
      )
    load()
    const timer = setInterval(() => order?.status === 'pending' && load(), POLL_MS)
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [orderId, query, order?.status])

  const retry = async () => {
    const result = await api<{ payment: string; checkout_url?: string }>(
      'POST',
      `/orders/${orderId}/checkout${query}`,
    ).catch(() => null)
    if (result?.checkout_url) window.location.assign(result.checkout_url)
    else setNote('Payment is unavailable right now. Please try again in a moment.')
  }

  const resend = async () => {
    await api('POST', `/orders/${orderId}/resend${query}`)
    setNote(`Sent again to ${order?.email}.`)
  }

  if (error)
    return (
      <main className="card">
        <p role="alert">{error}</p>
      </main>
    )
  if (!order) return <p>Loading…</p>

  return (
    <main className="card">
      <h1>{order.occurrence.event}</h1>
      <p>
        {formatDateTime(order.occurrence.starts_at, zone)} · {order.occurrence.room},{' '}
        {order.occurrence.location}
      </p>
      <p>
        Order reference: <strong>{order.reference}</strong>
      </p>
      {order.status === 'pending' && (
        <>
          <p role="status">Waiting for your payment to be confirmed…</p>
          {order.payment_attempts_left > 0 && <button onClick={retry}>Pay now</button>}
        </>
      )}
      {order.status === 'expired' && (
        <p role="alert">This order expired. Please choose seats again.</p>
      )}
      {order.status === 'refunded' && (
        <p role="alert">The seats were no longer available, so your payment has been returned.</p>
      )}
      {order.status === 'paid' && (
        <>
          <p role="status">
            Thank you. Your tickets are below and have been emailed to {order.email}.
          </p>
          <ul>
            {order.tickets.map((ticket) => (
              <li key={ticket.id}>
                Seat {ticket.seat_key}
                <br />
                <img
                  alt={`QR code for seat ${ticket.seat_key}`}
                  width={160}
                  src={`/api/v1/orders/${order.id}/tickets/${ticket.id}/qr.svg${query}`}
                />
              </li>
            ))}
          </ul>
          <a href={`/api/v1/orders/${order.id}/tickets.pdf${query}`}>Download tickets (PDF)</a>{' '}
          <button onClick={resend}>Send again</button>
        </>
      )}
      <p>Total: {order.total_display}</p>
      {note && <p role="status">{note}</p>}
    </main>
  )
}
