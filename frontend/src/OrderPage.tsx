import { useEffect, useState } from 'react'

import { api, ApiError } from './api'
import CodeConfirm from './CodeConfirm'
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

  /** After a cancellation or refund: show the new state and say what happened. */
  const reloadWith = async (done: string) => {
    setOrder(await api<OrderInfo>('GET', `/orders/${orderId}${query}`))
    setNote(done)
  }

  const resend = async () => {
    await api('POST', `/orders/${orderId}/resend${query}`)
    setNote(`Sent again to ${order?.email}.`)
  }

  if (error)
    return (
      <div className="site-page narrow">
        <p role="alert">{error}</p>
      </div>
    )
  if (!order) return <p>Loading…</p>

  return (
    <div className="site-page narrow">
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
      {order.status === 'cancelled' && (
        <p role="status">This order was cancelled. Its tickets no longer work.</p>
      )}
      {order.refunded.returned_display && (
        <p role="status">
          {order.refunded.returned_display} was refunded to you. Card refunds can take a few days to
          show on your statement.
        </p>
      )}
      {order.refunded.pending_display && (
        <p role="status">Your refund of {order.refunded.pending_display} is being processed.</p>
      )}
      {order.postponement && (
        <section aria-label="Postponement">
          <h2>This date was postponed</h2>
          <p>
            {order.postponement.new_starts_at
              ? `The new date and time: ${formatDateTime(order.postponement.new_starts_at, zone)}.`
              : 'The new date is not known yet. We will email you when it is.'}
          </p>
          {order.postponement.option !== 'start_over' && order.status === 'paid' && (
            <p>Your tickets and seats stay valid for the new date.</p>
          )}
          {order.postponement.message && <p>{order.postponement.message}</p>}
        </section>
      )}
      {order.postponement?.refund_offer && (
        <CodeConfirm
          heading="Ask for your money back"
          intro={`You can have ${order.postponement.refund_offer.refund_display} back (${order.postponement.refund_offer.percent}%) until ${formatDateTime(order.postponement.refund_offer.until, zone)}. Your tickets will be cancelled.`}
          sendPath={`/orders/${orderId}/postponement-refund-code${query}`}
          confirmPath={`/orders/${orderId}/postponement-refund${query}`}
          confirmLabel="Take the refund"
          onDone={() => void reloadWith('Your refund is on its way.')}
        />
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
      {order.status === 'paid' && order.cancellation.available && (
        <div className="order-cancel">
          <CodeConfirm
            heading="Cancel my order"
            intro={`Cancelling gives you ${order.cancellation.refund_display} back (${order.cancellation.percent}%). ${
              order.cancellation.cutoff_at
                ? `You can cancel until ${formatDateTime(order.cancellation.cutoff_at, zone)}.`
                : ''
            }`}
            sendPath={`/orders/${orderId}/cancel-code${query}`}
            confirmPath={`/orders/${orderId}/cancel${query}`}
            confirmLabel="Cancel my order"
            onDone={() => void reloadWith('Your order was cancelled.')}
          />
        </div>
      )}
      {note && <p role="status">{note}</p>}
    </div>
  )
}
