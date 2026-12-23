import { useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import { formatDateTime } from '../format'
import type { OrderRow, PrintData } from '../types'
import { BackLink } from '../ui'
import { useDisplaySettings } from '../useDisplaySettings'

/** Page sizes the tenant can choose; the roll is a narrow till-roll strip. */
const PAGE: Record<PrintData['paper_size'], string> = {
  a4: 'A4',
  a5: 'A5',
  roll: '80mm 200mm',
}

/**
 * The tickets of one order, laid out for the browser's print dialog.
 * Each print is counted; a reprint is marked so staff know it is a second copy.
 */
export function PrintView({ orderId, onBack }: { orderId: string; onBack: () => void }) {
  const [data, setData] = useState<PrintData | null>(null)
  const [error, setError] = useState('')
  const { time_zone: zone } = useDisplaySettings()

  const load = (reissue: boolean) =>
    api<PrintData>('POST', `/admin/orders/${orderId}/print`, { reissue }).then(setData, (caught) =>
      setError(caught instanceof ApiError ? caught.message : 'Could not prepare the tickets.'),
    )

  useEffect(() => {
    void load(false)
    // The count goes up once for each time this view is opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId])

  if (!data) return error ? <p role="alert">{error}</p> : <p>Preparing tickets…</p>

  return (
    <section>
      <style>{`@media print { @page { size: ${PAGE[data.paper_size]}; margin: 6mm } }`}</style>
      <div className="no-print">
        <BackLink onClick={onBack}>Back</BackLink>
        <h1>Print tickets for order {data.reference}</h1>
        {data.reprint && <p role="status">Reprint: these tickets were printed before.</p>}
        {data.reissued && <p role="status">New codes: the old paper no longer works.</p>}
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <button type="button" onClick={() => window.print()}>
            Print
          </button>
          <button type="button" className="secondary" onClick={() => void load(true)}>
            New codes (lost or damaged paper)
          </button>
        </div>
      </div>
      <div className={`print-sheet print-${data.paper_size}`}>
        {data.tickets.map((ticket) => (
          <article
            key={ticket.id}
            className="printed-ticket"
            aria-label={`Ticket ${ticket.seat_key}`}
          >
            <h2>{data.event}</h2>
            <p>{formatDateTime(data.starts_at, zone)}</p>
            <p>
              {data.room}, {data.location}
            </p>
            <p>
              Seat <strong>{ticket.seat_key}</strong> · {ticket.tier} · {ticket.price_display}
            </p>
            <img
              alt={`Code for seat ${ticket.seat_key}`}
              src={`/api/v1/admin/orders/${data.order_id}/tickets/${ticket.id}/qr.svg`}
            />
            <p>Order {data.reference}</p>
          </article>
        ))}
      </div>
    </section>
  )
}

/** Printed tickets: find a desk or phone order and print or reprint its tickets. */
export default function PrintedTicketsScreen() {
  const [query, setQuery] = useState('')
  const [rows, setRows] = useState<OrderRow[]>([])
  const [openId, setOpenId] = useState('')
  const { time_zone: zone } = useDisplaySettings()

  useEffect(() => {
    api<OrderRow[]>('GET', `/admin/orders?q=${encodeURIComponent(query)}`).then(setRows, () =>
      setRows([]),
    )
  }, [query])

  if (openId) return <PrintView orderId={openId} onBack={() => setOpenId('')} />

  return (
    <section>
      <h1>Printed tickets</h1>
      <label>
        Find by reference or email
        <input value={query} onChange={(e) => setQuery(e.target.value)} />
      </label>
      <ul>
        {rows
          .filter((row) => row.status === 'paid')
          .map((row) => (
            <li key={row.id}>
              <button type="button" onClick={() => setOpenId(row.id)}>
                Print {row.reference}
              </button>{' '}
              {row.event} · {formatDateTime(row.starts_at, zone)}
            </li>
          ))}
      </ul>
      {rows.length === 0 && <p>No orders found.</p>}
    </section>
  )
}
