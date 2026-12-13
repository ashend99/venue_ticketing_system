import { useEffect, useMemo, useState } from 'react'

import { api, ApiError } from './api'
import type {
  AvailabilityInfo,
  CancellationWindow,
  HoldInfo,
  OrderInfo,
  PublicLayout,
} from './types'
import { useDisplaySettings } from './useDisplaySettings'

const POLL_MS = 5000

/** One plain sentence for a cancellation window, for example "Full refund until 72 hours before". */
function describeWindow(w: CancellationWindow): string {
  const refund = w.percent >= 100 ? 'Full refund' : `${w.percent}% refund`
  return `${refund} if you cancel at least ${w.hours_before} hours before the start`
}

interface Props {
  occurrenceId: string
  layoutId: string
}

/** Seat selection, holding and checkout for one date. Seats are referred to only by key. */
export default function SeatPicker({ occurrenceId, layoutId }: Props) {
  const [layout, setLayout] = useState<PublicLayout | null>(null)
  const [availability, setAvailability] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const [hold, setHold] = useState<HoldInfo | null>(null)
  const [error, setError] = useState('')
  const [form, setForm] = useState({ email: '', name: '', terms: false, marketing: false })
  const [busy, setBusy] = useState(false)
  const {
    terms_text: terms,
    site_cancellation_enabled: canCancel,
    site_cancellation_rules: rules,
    support_email: support,
  } = useDisplaySettings()

  useEffect(() => {
    api<PublicLayout>('GET', `/layouts/${layoutId}`).then(setLayout, () =>
      setError('Could not load the seat map.'),
    )
  }, [layoutId])

  // Seat statuses are polled; a seat's character is at the same position as the seat in the layout.
  useEffect(() => {
    let live = true
    const load = () =>
      api<AvailabilityInfo>('GET', `/occurrences/${occurrenceId}/availability`).then(
        (info) => live && setAvailability(info.availability ?? ''),
        () => undefined,
      )
    load()
    const timer = setInterval(load, POLL_MS)
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [occurrenceId])

  // A refreshed page picks up the guest's running hold.
  useEffect(() => {
    api<HoldInfo>('GET', '/holds/current').then(
      (current) => current.occurrence_id === occurrenceId && setHold(current),
      () => undefined,
    )
  }, [occurrenceId])

  const statusByKey = useMemo(() => {
    const map = new Map<string, string>()
    layout?.seats.forEach((seat, index) => map.set(seat.seat_key, availability[index] ?? 'A'))
    return map
  }, [layout, availability])

  const toggle = (key: string) =>
    setChosen((current) =>
      current.includes(key) ? current.filter((k) => k !== key) : [...current, key],
    )

  const describe = (caught: unknown): string => {
    if (caught instanceof ApiError) {
      const body = caught.body as { code?: string; seat_keys?: string[] } | null
      if (body?.code === 'seat_unavailable')
        return `These seats are no longer available: ${body.seat_keys?.join(', ')}. Please choose others.`
      return caught.message
    }
    return 'Something went wrong. Please try again.'
  }

  const holdSeats = async () => {
    setBusy(true)
    setError('')
    try {
      setHold(
        await api<HoldInfo>('POST', '/holds', { occurrence: occurrenceId, seat_keys: chosen }),
      )
    } catch (caught) {
      setError(describe(caught))
      setChosen([])
    }
    setBusy(false)
  }

  const release = async () => {
    if (hold) await api('DELETE', `/holds/${hold.id}`)
    setHold(null)
    setChosen([])
  }

  const pay = async () => {
    if (!hold) return
    setBusy(true)
    setError('')
    try {
      const order = await api<OrderInfo>('POST', '/orders', {
        hold: hold.id,
        email: form.email,
        name: form.name,
        terms_accepted: form.terms,
        marketing_consent: form.marketing,
      })
      // The order link is kept in the address so the page still works if the cookie is lost.
      const next = `/orders/${order.id}?token=${order.order_token}`
      if (order.payment === 'ready' && order.checkout_url)
        window.location.assign(order.checkout_url)
      else window.location.assign(next)
    } catch (caught) {
      const body = caught instanceof ApiError ? (caught.body as { code?: string } | null) : null
      if (body?.code === 'hold_expired') setHold(null)
      setError(describe(caught))
    }
    setBusy(false)
  }

  if (!layout) return error ? <p role="alert">{error}</p> : <p>Loading seats…</p>

  if (hold)
    return (
      <section aria-label="Checkout">
        <h2>Your seats</h2>
        <p role="status">Held for {Math.ceil(hold.seconds_left / 60)} minutes</p>
        <ul>
          {hold.items.map((item) => (
            <li key={item.seat_key}>
              {item.seat_key}: {item.price_display}
            </li>
          ))}
        </ul>
        <p>
          <strong>Total: {hold.total_display}</strong>
        </p>
        <label>
          Email
          <input
            type="email"
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
          />
        </label>
        <label>
          Name (optional)
          <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </label>
        {(terms || canCancel) && (
          <details>
            <summary>Read the terms and refund conditions</summary>
            {terms && <p className="terms">{terms}</p>}
            {canCancel && rules && rules.length > 0 ? (
              <ul aria-label="Cancellation windows">
                {rules.map((w) => (
                  <li key={w.hours_before}>{describeWindow(w)}</li>
                ))}
              </ul>
            ) : (
              <p>
                You cannot cancel online.
                {support && ` Contact ${support} if you need help.`}
              </p>
            )}
          </details>
        )}
        <label>
          <input
            type="checkbox"
            checked={form.terms}
            onChange={(e) => setForm({ ...form, terms: e.target.checked })}
          />
          I accept the terms
        </label>
        <label>
          <input
            type="checkbox"
            checked={form.marketing}
            onChange={(e) => setForm({ ...form, marketing: e.target.checked })}
          />
          Send me news about future events
        </label>
        {error && <p role="alert">{error}</p>}
        <button onClick={pay} disabled={busy || !form.email || !form.terms}>
          Continue to payment
        </button>
        <button onClick={release} disabled={busy}>
          Choose different seats
        </button>
      </section>
    )

  return (
    <section aria-label="Choose seats">
      <h2>Choose your seats</h2>
      {layout.sections.map((section) => (
        <fieldset key={section.key}>
          <legend>{section.name}</legend>
          {layout.seats
            .filter((seat) => seat.section === section.key)
            .map((seat) => {
              const state = statusByKey.get(seat.seat_key) ?? 'A'
              const free = state === 'A'
              return (
                <button
                  key={seat.seat_key}
                  aria-pressed={chosen.includes(seat.seat_key)}
                  aria-label={`Seat ${seat.seat_key}${free ? '' : ' unavailable'}`}
                  disabled={!free}
                  onClick={() => toggle(seat.seat_key)}
                >
                  {seat.seat_key}
                </button>
              )
            })}
        </fieldset>
      ))}
      {error && <p role="alert">{error}</p>}
      <button onClick={holdSeats} disabled={busy || chosen.length === 0}>
        Hold {chosen.length || ''} seat{chosen.length === 1 ? '' : 's'}
      </button>
    </section>
  )
}
