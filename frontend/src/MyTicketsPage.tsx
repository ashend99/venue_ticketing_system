import { useEffect, useState } from 'react'

import { api } from './api'
import type { OrderInfo } from './types'

/** Find my tickets: ask for a link by email, or list the orders once a link was opened. */
export default function MyTicketsPage({ token }: { token: string }) {
  const [orders, setOrders] = useState<OrderInfo[] | null>(null)
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(false)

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
    await api('POST', '/my-tickets/email-link', { email })
    setSent(true)
  }

  if (orders)
    return (
      <main className="card buyer">
        <h1>Your tickets</h1>
        <ul>
          {orders.map((order) => (
            <li key={order.id}>
              <a href={`/orders/${order.id}`}>
                {order.occurrence.event} · {order.reference}
              </a>
            </li>
          ))}
        </ul>
      </main>
    )

  return (
    <main className="card buyer">
      <h1>Find my tickets</h1>
      {sent ? (
        <p role="status">
          If there are tickets for that email, we have sent a link. It works once.
        </p>
      ) : (
        <>
          <label>
            Email
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <button onClick={request} disabled={!email}>
            Email me a link
          </button>
        </>
      )}
    </main>
  )
}
