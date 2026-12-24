import { useEffect, useMemo, useState } from 'react'

import { api, ApiError } from '../api'
import { approvalFor } from '../approvals'
import { useChosenSeats } from '../seatmap/chosenSeats'
import { useAuth } from '../AuthContext'
import { formatDateTime, SALE_STATUS_LABEL } from '../format'
import { TicketTypes, tiersToSend, usePriceOptions } from '../TicketTypes'
import type { BoxShowing, HoldInfo, PublicLayout, SaleResult, StaffSeats } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'
import { PrintView } from './PrintedTicketsScreen'

const POLL_MS = 5000
type Method = 'cash' | 'card_machine' | 'link' | 'free'

const METHOD_LABEL: Record<Method, string> = {
  cash: 'Cash',
  card_machine: 'Card machine',
  link: 'Payment link',
  free: 'Free tickets',
}

/** Box office: pick a showing, pick seats (one by one or a range), take payment, print. */
export default function BoxOfficeScreen() {
  const { modeFor } = useAuth()
  const { time_zone: zone } = useDisplaySettings()
  const [showings, setShowings] = useState<BoxShowing[]>([])
  const [showingId, setShowingId] = useState('')
  const [layout, setLayout] = useState<PublicLayout | null>(null)
  const [availability, setAvailability] = useState('')
  const options = usePriceOptions(showingId)
  const [picked, setPicked] = useState<Record<string, string>>({})
  const [range, setRange] = useState({ first: '', last: '' })
  const [hold, setHold] = useState<HoldInfo | null>(null)
  const [method, setMethod] = useState<Method>('cash')
  const [form, setForm] = useState({
    email: '',
    name: '',
    reference: '',
    reason: '',
    channel: 'desk',
  })
  const [prices, setPrices] = useState<Record<string, string>>({})
  const [result, setResult] = useState<SaleResult | null>(null)
  const [printId, setPrintId] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const showing = showings.find((s) => s.id === showingId)

  useEffect(() => {
    api<BoxShowing[]>('GET', '/admin/box-office/showings').then(
      (rows) => {
        setShowings(rows)
        // The next showing is already chosen, so the usual sale starts straight away.
        if (rows.length > 0) setShowingId(rows[0].id)
      },
      () => setError('Could not load the showings.'),
    )
  }, [])

  // A running staff hold is picked up again after a page refresh.
  useEffect(() => {
    api<HoldInfo>('GET', '/admin/holds/current').then(
      (current) => {
        setHold(current)
        setShowingId(current.occurrence_id)
      },
      () => undefined,
    )
  }, [])

  useEffect(() => {
    if (!showing) return
    api<PublicLayout>('GET', `/layouts/${showing.layout_id}`).then(setLayout, () =>
      setError('Could not load the seat map.'),
    )
  }, [showing])

  useEffect(() => {
    if (!showingId) return
    let live = true
    const load = () =>
      api<StaffSeats>('GET', `/admin/occurrences/${showingId}/seats`).then(
        (info) => live && setAvailability(info.availability),
        () => undefined,
      )
    void load()
    const timer = setInterval(load, POLL_MS)
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [showingId])

  const statusByKey = useMemo(() => {
    const map = new Map<string, string>()
    layout?.seats.forEach((seat, index) => map.set(seat.seat_key, availability[index] ?? 'A'))
    return map
  }, [layout, availability])

  const { chosen, lost, toggle, setPicks } = useChosenSeats(statusByKey)

  const describe = (caught: unknown): string => {
    if (caught instanceof ApiError) {
      const body = caught.body as { code?: string; seat_keys?: string[] } | null
      if (body?.code === 'seat_unavailable')
        return `These seats are not available: ${body.seat_keys?.join(', ')}.`
      return caught.message
    }
    return 'Something went wrong. Please try again.'
  }

  async function addRange() {
    setError('')
    try {
      const found = await api<{ seat_keys: string[] }>(
        'GET',
        `/admin/occurrences/${showingId}/seat-range?first=${encodeURIComponent(range.first)}&last=${encodeURIComponent(range.last)}`,
      )
      setPicks((current) => [...new Set([...current, ...found.seat_keys])])
    } catch (caught) {
      setError(describe(caught))
    }
  }

  async function holdSeats() {
    setBusy(true)
    setError('')
    try {
      setHold(
        await api<HoldInfo>('POST', '/admin/holds', {
          occurrence: showingId,
          seat_keys: chosen,
          tiers: tiersToSend(chosen, layout?.seats ?? [], options, picked),
        }),
      )
    } catch (caught) {
      setError(describe(caught))
      setPicks([])
      // Held in another window: show that hold here instead of a second one.
      const body = caught instanceof ApiError ? (caught.body as { code?: string } | null) : null
      if (body?.code === 'already_holding')
        await api<HoldInfo>('GET', '/admin/holds/current').then(setHold, () => undefined)
    }
    setBusy(false)
  }

  async function giveBack() {
    if (hold) await api('DELETE', `/admin/holds/${hold.id}`)
    setHold(null)
    setPicks([])
    setPrices({})
  }

  async function sell() {
    if (!hold) return
    setBusy(true)
    setError('')
    const changed = Object.fromEntries(
      Object.entries(prices)
        .filter(([, value]) => value !== '')
        .map(([key, value]) => [key, Math.round(Number(value) * 100)]),
    )
    try {
      // Free tickets and a changed price may need a manager's approval first.
      let approvalId: string | undefined
      const extra =
        method === 'free'
          ? ({ action: 'order.complimentary', summary: 'free tickets' } as const)
          : Object.keys(changed).length > 0
            ? ({ action: 'order.discount', summary: form.reason } as const)
            : null
      if (extra) {
        const found = await approvalFor(modeFor(extra.action), extra.action, extra.summary)
        if (found.stop) {
          setError(found.stop)
          setBusy(false)
          return
        }
        approvalId = found.id
      }
      const sale = await api<SaleResult>('POST', '/admin/sales', {
        hold: hold.id,
        method,
        channel: form.channel,
        email: form.email,
        name: form.name,
        reference: form.reference,
        reason: form.reason,
        prices: changed,
        approval_id: approvalId,
      })
      setResult(sale)
      setHold(null)
      setPicks([])
      setPrices({})
    } catch (caught) {
      setError(describe(caught))
    }
    setBusy(false)
  }

  if (printId) return <PrintView orderId={printId} onBack={() => setPrintId('')} />

  if (result)
    return (
      <section aria-label="Sale done">
        <h1>Sale done</h1>
        <p role="status">
          Order {result.order.reference}: {result.order.total_display}
        </p>
        {result.checkout_url && (
          <p>
            Payment link: <a href={result.checkout_url}>{result.checkout_url}</a>
          </p>
        )}
        {result.payment === 'paid' && (
          <button type="button" onClick={() => setPrintId(result.order.id)}>
            Print tickets
          </button>
        )}
        <button type="button" onClick={() => setResult(null)}>
          New sale
        </button>
      </section>
    )

  return (
    <section>
      <h1>Box office</h1>
      <label>
        Showing
        <select value={showingId} onChange={(e) => setShowingId(e.target.value)} disabled={!!hold}>
          {showings.map((s) => (
            <option key={s.id} value={s.id}>
              {s.event} · {formatDateTime(s.starts_at, zone)} ·{' '}
              {SALE_STATUS_LABEL[s.sale_status] ?? s.sale_status}
            </option>
          ))}
        </select>
      </label>
      {showings.length === 0 && <p>No showings are on sale.</p>}
      {error && <p role="alert">{error}</p>}

      {hold ? (
        <div aria-label="Sale">
          <h2>Seats on hold</h2>
          <p role="status">Held for {Math.ceil(hold.seconds_left / 60)} minutes</p>
          <ul>
            {hold.items.map((item) => (
              <li key={item.seat_key}>
                {item.seat_key}: {item.price_display}{' '}
                <label>
                  New price for {item.seat_key}
                  <input
                    inputMode="decimal"
                    value={prices[item.seat_key] ?? ''}
                    onChange={(e) => setPrices({ ...prices, [item.seat_key]: e.target.value })}
                  />
                </label>
              </li>
            ))}
          </ul>
          <p>
            <strong>Total: {hold.total_display}</strong>
          </p>
          <fieldset>
            <legend>Payment</legend>
            {(Object.keys(METHOD_LABEL) as Method[]).map((m) => (
              <label key={m}>
                <input
                  type="radio"
                  name="method"
                  checked={method === m}
                  onChange={() => setMethod(m)}
                />
                {METHOD_LABEL[m]}
              </label>
            ))}
          </fieldset>
          <label>
            Sold by
            <select
              value={form.channel}
              onChange={(e) => setForm({ ...form, channel: e.target.value })}
            >
              <option value="desk">At the desk</option>
              <option value="phone">By phone</option>
            </select>
          </label>
          {method === 'card_machine' && (
            <label>
              Card machine reference
              <input
                value={form.reference}
                onChange={(e) => setForm({ ...form, reference: e.target.value })}
              />
            </label>
          )}
          <label>
            Email (optional)
            <input
              type="email"
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
            />
          </label>
          <label>
            Name {method === 'free' ? '' : '(optional)'}
            <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </label>
          {(method === 'free' || Object.values(prices).some((v) => v !== '')) && (
            <label>
              Reason
              <input
                value={form.reason}
                onChange={(e) => setForm({ ...form, reason: e.target.value })}
              />
            </label>
          )}
          <button type="button" onClick={sell} disabled={busy}>
            Complete sale
          </button>
          <button type="button" onClick={giveBack} disabled={busy}>
            Give the seats back
          </button>
        </div>
      ) : (
        layout && (
          <div aria-label="Choose seats">
            <h2>Choose seats</h2>
            <label>
              From seat
              <input
                value={range.first}
                onChange={(e) => setRange({ ...range, first: e.target.value })}
              />
            </label>
            <label>
              To seat
              <input
                value={range.last}
                onChange={(e) => setRange({ ...range, last: e.target.value })}
              />
            </label>
            <button type="button" onClick={addRange} disabled={!range.first}>
              Add range
            </button>
            {layout.sections.map((section) => (
              <fieldset key={section.key}>
                <legend>{section.name}</legend>
                {layout.seats
                  .filter((seat) => seat.section === section.key)
                  .map((seat) => {
                    const state = statusByKey.get(seat.seat_key) ?? 'A'
                    return (
                      <button
                        key={seat.seat_key}
                        type="button"
                        aria-pressed={chosen.includes(seat.seat_key)}
                        aria-label={`Seat ${seat.seat_key}${state === 'A' ? '' : state === 'R' ? ' reserved' : ' unavailable'}`}
                        disabled={state !== 'A'}
                        onClick={() => toggle(seat.seat_key)}
                      >
                        {seat.seat_key}
                      </button>
                    )
                  })}
              </fieldset>
            ))}
            <p>Chosen: {chosen.join(', ') || 'none'}</p>
            {lost.length > 0 && <p role="alert">Not available: {lost.join(', ')}.</p>}
            {layout && (
              <TicketTypes
                chosen={chosen}
                seats={layout.seats}
                options={options}
                picked={picked}
                onPick={(seatKey, tierId) => setPicked({ ...picked, [seatKey]: tierId })}
              />
            )}
            <button type="button" onClick={holdSeats} disabled={busy || chosen.length === 0}>
              Hold these seats
            </button>
          </div>
        )
      )}
    </section>
  )
}
