import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode } from 'react'

import { api, ApiError } from './api'
import type {
  AvailabilityInfo,
  CancellationWindow,
  HoldInfo,
  OrderInfo,
  PublicLayout,
} from './types'
import { useChosenSeats } from './seatmap/chosenSeats'
import SeatMap2D from './seatmap/SeatMap2D'
import { TicketTypes, tiersToSend, usePriceOptions } from './TicketTypes'
import { useDisplaySettings } from './useDisplaySettings'

// The 3D viewer (and the 3D engine behind it) is only downloaded when a buyer asks for it.
const SeatViewer3D = lazy(() => import('./seatmap/SeatViewer3D'))

const POLL_MS = 5000

/** One plain sentence for a cancellation window, for example "Full refund until 72 hours before". */
function describeWindow(w: CancellationWindow): string {
  const refund = w.percent >= 100 ? 'Full refund' : `${w.percent}% refund`
  return `${refund} if you cancel at least ${w.hours_before} hours before the start`
}

interface Props {
  occurrenceId: string
  layoutId: string
  /** What is being booked, shown beside the seats and at checkout. */
  header: ReactNode
  /** A video file the 3D view can play on the room's screen. */
  videoUrl?: string
  /** A YouTube link for the screen, used when there is no video file. */
  youtubeLink?: string
}

/** Seat selection, holding and checkout for one date. Seats are referred to only by key. */
export default function SeatPicker({
  occurrenceId,
  layoutId,
  header,
  videoUrl,
  youtubeLink,
}: Props) {
  const [layout, setLayout] = useState<PublicLayout | null>(null)
  const [availability, setAvailability] = useState('')
  const [hold, setHold] = useState<HoldInfo | null>(null)
  const [view, setView] = useState<'2d' | '3d'>('2d')
  const options = usePriceOptions(occurrenceId)
  // The price of the seats picked so far, asked from the server so it is exactly what a hold uses.
  const [quote, setQuote] = useState<{ key: string; total: string } | null>(null)
  const [picked, setPicked] = useState<Record<string, string>>({})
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

  const { chosen, lost, toggle, setPicks } = useChosenSeats(statusByKey)

  // Re-price the picked seats whenever the picks or their ticket types change.
  const tiersKey = JSON.stringify(tiersToSend(chosen, layout?.seats ?? [], options, picked) ?? {})
  const quoteKey = `${chosen.join(',')}|${tiersKey}`
  useEffect(() => {
    if (chosen.length === 0) return
    let live = true
    api<{ total_display: string }>('POST', `/occurrences/${occurrenceId}/quote`, {
      seat_keys: chosen,
      tiers: JSON.parse(tiersKey) as Record<string, string>,
    }).then(
      (answer) => live && setQuote({ key: quoteKey, total: answer.total_display }),
      () => undefined,
    )
    return () => {
      live = false
    }
    // chosen is part of quoteKey; leaving it out avoids asking again on identical picks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [quoteKey, occurrenceId])

  const sectionOf = (seatKey: string) =>
    layout?.seats.find((s) => s.seat_key === seatKey)?.section ?? ''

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
        await api<HoldInfo>('POST', '/holds', {
          occurrence: occurrenceId,
          seat_keys: chosen,
          // Only seats whose section offers several prices need a choice sent.
          tiers: tiersToSend(chosen, layout?.seats ?? [], options, picked),
        }),
      )
    } catch (caught) {
      setError(describe(caught))
      setPicks([])
      // Held in another window: show that hold here instead of a second one.
      const body = caught instanceof ApiError ? (caught.body as { code?: string } | null) : null
      if (body?.code === 'already_holding')
        await api<HoldInfo>('GET', '/holds/current').then(setHold, () => undefined)
    }
    setBusy(false)
  }

  const release = async () => {
    if (hold) await api('DELETE', `/holds/${hold.id}`)
    setHold(null)
    setPicks([])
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
      const next = `/site/orders/${order.id}?token=${order.order_token}`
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

  if (!layout)
    return (
      <div className="seat-checkout">
        {header}
        {error ? <p role="alert">{error}</p> : <p>Loading seats…</p>}
      </div>
    )

  // The 3D view needs a model for this layout and a position for its seats.
  const has3d = !!layout.model && layout.seats.some((seat) => seat.x != null)

  if (hold)
    return (
      <section aria-label="Checkout" className="site-step seat-checkout">
        {header}
        <h2>Your seats</h2>
        <p role="status">Held for {Math.ceil(hold.seconds_left / 60)} minutes</p>
        <ul>
          {hold.items.map((item) => (
            <li key={item.seat_key}>
              {item.seat_key}: {item.price_display}
              {(options[sectionOf(item.seat_key)]?.length ?? 0) > 1 && item.tier && (
                <small> ({item.tier})</small>
              )}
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
    <section aria-label="Choose seats" className="seat-screen">
      <div className="seat-info">{header}</div>
      <div className="seat-stage site-step">
        {has3d && (
          <div className="view-toggle" role="group" aria-label="Seat view">
            <button type="button" aria-pressed={view === '2d'} onClick={() => setView('2d')}>
              2D map
            </button>
            <button type="button" aria-pressed={view === '3d'} onClick={() => setView('3d')}>
              3D view
            </button>
          </div>
        )}
        {view === '3d' && has3d ? (
          <Suspense fallback={<p>Loading the 3D view…</p>}>
            <SeatViewer3D
              model={layout.model!}
              seats={layout.seats}
              statusByKey={statusByKey}
              chosen={chosen}
              onToggle={toggle}
              videoUrl={videoUrl}
              youtubeLink={youtubeLink}
            />
          </Suspense>
        ) : (
          <SeatMap2D layout={layout} statusByKey={statusByKey} chosen={chosen} onToggle={toggle} />
        )}
        <p className="seat-legend" aria-hidden="true">
          <span className="swatch free" /> Available <span className="swatch picked" /> Yours{' '}
          <span className="swatch taken" /> Taken
        </p>
      </div>
      <div className="seat-side">
        <TicketTypes
          chosen={chosen}
          seats={layout.seats}
          options={options}
          picked={picked}
          onPick={(seatKey, tierId) => setPicked({ ...picked, [seatKey]: tierId })}
        />
      </div>
      {/* Beside the map on wide screens; stays at the bottom of the window on narrow ones. */}
      <div className="seat-bar">
        {lost.length > 0 && <p role="alert">Just taken by someone else: {lost.join(', ')}.</p>}
        {error && <p role="alert">{error}</p>}
        <div className="seat-bar-row">
          <div>
            <p className="seat-picked">
              {chosen.length > 0 ? chosen.join(', ') : 'No seats picked yet'}
            </p>
            {chosen.length > 0 && quote?.key === quoteKey && (
              <p className="seat-total" role="status">
                {chosen.length} {chosen.length === 1 ? 'seat' : 'seats'} · Total {quote.total}
              </p>
            )}
          </div>
          <button onClick={holdSeats} disabled={busy || chosen.length === 0}>
            Hold {chosen.length || ''} seat{chosen.length === 1 ? '' : 's'}
          </button>
        </div>
      </div>
    </section>
  )
}
