import { useEffect, useState } from 'react'

import { api } from './api'
import type { OrderInfo } from './types'

/** Find my tickets: ask for a link by email, or list the orders once a link was opened. */
export default function MyTicketsPage({ token }: { token: string }) {
  const [orders, setOrders] = useState<OrderInfo[] | null>(null)
  const [email, setEmail] = useState('')
  // What the server said about this email: found and sent, not found, or a limit.
  const [answer, setAnswer] = useState<{ status: string; detail: string } | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api<{ orders: OrderInfo[] }>(
      'GET',
      `/my-tickets${token ? `?token=${encodeURIComponent(token)}` : ''}`,
    ).then(
      (data) => setOrders(data.orders),
      () => setOrders(null),
    )
  }, [token])

  const request = async () => {
    setError('')
    try {
      setAnswer(await api('POST', '/my-tickets/email-link', { email }))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Something went wrong.')
    }
  }

  if (orders)
    return (
      <div className="site-page narrow">
        <h1>Your tickets</h1>
        <ul>
          {orders.map((order) => (
            <li key={order.id}>
              <a href={`/site/orders/${order.id}`}>
                {order.occurrence.event} · {order.reference}
              </a>
            </li>
          ))}
        </ul>
      </div>
    )

  return (
    <div className="site-page narrow">
      <h1>Find my tickets</h1>
      {answer?.status === 'sent' ? (
        <p role="status">{answer.detail}</p>
      ) : (
        <>
          <label>
            Email
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <button onClick={request} disabled={!email}>
            Email me a link
          </button>
          {answer && <p role="alert">{answer.detail}</p>}
          {error && <p role="alert">{error}</p>}
        </>
      )}
    </div>
  )
}
