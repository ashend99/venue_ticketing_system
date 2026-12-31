import { useEffect, useState } from 'react'

import { api, ApiError } from './api'
import { formatDateTime, SALE_STATUS_LABEL, salesOpening } from './format'
import PromoVideoButton from './PromoVideoButton'
import SeatPicker from './SeatPicker'
import type { EventInfo, OccurrenceInfo } from './types'
import { useDisplaySettings } from './useDisplaySettings'

const DAYS_PER_PAGE = 9

/** Groups dates by the day they fall on in the organisation's time zone, in time order. */
function byDay(dates: OccurrenceInfo[], zone: string): { day: string; dates: OccurrenceInfo[] }[] {
  const dayOf = new Intl.DateTimeFormat('en-GB', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: zone,
  })
  const groups = new Map<string, OccurrenceInfo[]>()
  for (const d of [...dates].sort((a, b) => a.starts_at.localeCompare(b.starts_at))) {
    const day = dayOf.format(new Date(d.starts_at))
    groups.set(day, [...(groups.get(day) ?? []), d])
  }
  return [...groups].map(([day, list]) => ({ day, dates: list }))
}

/** The time of day on its own, such as "19:30". */
function timeOnly(iso: string, zone: string): string {
  return new Intl.DateTimeFormat('en-GB', { timeStyle: 'short', timeZone: zone }).format(
    new Date(iso),
  )
}

/** The parts of a day card, such as "Fri", "1" and "Jan". */
function dayLabel(iso: string, zone: string): { weekday: string; number: string; month: string } {
  const part = (options: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat('en-GB', { ...options, timeZone: zone }).format(new Date(iso))
  return {
    weekday: part({ weekday: 'short' }),
    number: part({ day: 'numeric' }),
    month: part({ month: 'short' }),
  }
}

/** The date named in the address, which keeps the buyer on the seats after a refresh. */
function showingInAddress(): string {
  return new URLSearchParams(window.location.search).get('showing') ?? ''
}

/**
 * The page a buyer sees for one event, in two steps: a day and time, then the seats.
 * An event with a single date that is on sale opens on the seats.
 */
export default function BuyerEventPage({ eventId }: { eventId: string }) {
  const { time_zone: zone } = useDisplaySettings()
  const [event, setEvent] = useState<EventInfo | null>(null)
  const [error, setError] = useState('')
  const [pick, setPick] = useState(showingInAddress)
  const [seating, setSeating] = useState(() => showingInAddress() !== '')
  const [pickedDay, setPickedDay] = useState('')
  const [firstDay, setFirstDay] = useState(0)

  useEffect(() => {
    api<EventInfo>('GET', `/events/${eventId}`).then(setEvent, (caught) =>
      setError(
        caught instanceof ApiError && caught.status === 404
          ? 'This event is not available.'
          : 'Could not load this event.',
      ),
    )
  }, [eventId])

  // The browser's back and forward buttons move between the two steps.
  useEffect(() => {
    const follow = () => {
      const showing = showingInAddress()
      setSeating(showing !== '')
      if (showing) setPick(showing)
    }
    window.addEventListener('popstate', follow)
    return () => window.removeEventListener('popstate', follow)
  }, [])

  if (error)
    return (
      <div className="site-page">
        <p role="alert">{error}</p>
        <p>
          <a href="/site">See all events</a>
        </p>
      </div>
    )
  if (!event) return <p>Loading…</p>

  const dates = event.occurrences
  // One date means nothing to choose, so no picker is shown.
  const chosen = dates.length === 1 ? dates[0] : dates.find((d) => d.id === pick)
  const days = byDay(dates, zone)
  // The day whose times are listed: the one tapped, else that of the chosen time, else the first.
  const day =
    days.find((d) => d.day === pickedDay) ??
    days.find((d) => d.dates.some((x) => x.id === chosen?.id)) ??
    days[0]
  const rooms = [...new Set(day?.dates.map((d) => d.room))]
  // Before booking opens there are no dates or seats to choose, even by typing the address.
  const opening = salesOpening(event)
  const onSale = !opening && chosen?.sale_status === 'on_sale'

  const goTo = (showing: string) => {
    const query = showing ? `?showing=${showing}` : ''
    window.history.pushState({}, '', `${window.location.pathname}${query}`)
    setSeating(showing !== '')
    document.documentElement.scrollTop = 0
  }

  const poster = event.image_url && <img className="event-poster" src={event.image_url} alt="" />
  const prices = event.tiers.length > 0 && (
    <ul className="price-chips" aria-label="Prices">
      {event.tiers.map((tier) => (
        <li key={tier.id}>
          {tier.name}: <strong>{tier.amount_display}</strong>
        </li>
      ))}
    </ul>
  )

  const promo = <PromoVideoButton link={event.promo_youtube_url} title={event.name} />

  if (chosen && onSale && (seating || dates.length === 1))
    return (
      <div className="site-page">
        <SeatPicker
          key={chosen.id}
          occurrenceId={chosen.id}
          layoutId={chosen.layout_id}
          videoUrl={event.promo_video_url || undefined}
          youtubeLink={event.promo_youtube_url}
          header={
            <>
              {dates.length > 1 ? (
                <button type="button" className="back-button" onClick={() => goTo('')}>
                  ← Change day or time
                </button>
              ) : (
                <a className="back-link" href="/site">
                  ← All events
                </a>
              )}
              <div className="seat-event">
                {poster}
                <div>
                  <h1>{event.name}</h1>
                  <p>{formatDateTime(chosen.starts_at, zone)}</p>
                  <p>
                    {chosen.room}
                    {chosen.location && `, ${chosen.location}`}
                  </p>
                </div>
              </div>
              {promo}
              {prices}
            </>
          }
        />
      </div>
    )

  return (
    <div className="site-page">
      <p>
        <a className="back-link" href="/site">
          ← All events
        </a>
      </p>
      <div className="event-columns">
        <aside className="event-side">
          {poster}
          {promo}
          {event.description && <p className="event-hero-text">{event.description}</p>}
        </aside>
        <div className="event-main">
          <h1>{event.name}</h1>
          {prices}

          {opening ? (
            <p role="status">
              Tickets are not on sale yet. Sales open {formatDateTime(opening, zone)}.
            </p>
          ) : (
            <section aria-label="Date and time">
              {dates.length > 1 ? (
                <>
                  <h2>Choose a day</h2>
                  <div className="day-strip" role="group" aria-label="Day">
                    {days.length > DAYS_PER_PAGE && (
                      <button
                        type="button"
                        className="day-arrow"
                        aria-label="Earlier days"
                        disabled={firstDay === 0}
                        onClick={() => setFirstDay(Math.max(0, firstDay - DAYS_PER_PAGE))}
                      >
                        ‹
                      </button>
                    )}
                    {days.slice(firstDay, firstDay + DAYS_PER_PAGE).map((d) => {
                      const label = dayLabel(d.dates[0].starts_at, zone)
                      return (
                        <button
                          key={d.day}
                          type="button"
                          className="day-chip"
                          aria-label={d.day}
                          aria-pressed={d.day === day.day}
                          onClick={() => setPickedDay(d.day)}
                        >
                          <span>{label.weekday}</span>
                          <strong>{label.number}</strong>
                          <span>{label.month}</span>
                        </button>
                      )
                    })}
                    {days.length > DAYS_PER_PAGE && (
                      <button
                        type="button"
                        className="day-arrow"
                        aria-label="Later days"
                        disabled={firstDay + DAYS_PER_PAGE >= days.length}
                        onClick={() => setFirstDay(firstDay + DAYS_PER_PAGE)}
                      >
                        ›
                      </button>
                    )}
                  </div>
                  {rooms.map((room) => (
                    <div key={room} className="day-row">
                      <h2>{room}</h2>
                      <div className="time-chips">
                        {day.dates
                          .filter((d) => d.room === room)
                          .map((d) => (
                            <button
                              key={d.id}
                              type="button"
                              className="time-chip"
                              aria-pressed={chosen?.id === d.id}
                              aria-label={formatDateTime(d.starts_at, zone)}
                              disabled={d.sale_status === 'cancelled'}
                              onClick={() => setPick(d.id)}
                            >
                              <strong>{timeOnly(d.starts_at, zone)}</strong>
                              <span>{SALE_STATUS_LABEL[d.sale_status]}</span>
                            </button>
                          ))}
                      </div>
                    </div>
                  ))}
                </>
              ) : (
                chosen && <p className="site-when">{formatDateTime(chosen.starts_at, zone)}</p>
              )}
              {chosen && (
                <p className="site-where">
                  <span className="tag">{SALE_STATUS_LABEL[chosen.sale_status]}</span>
                  {chosen.location && ` ${chosen.room}, ${chosen.location}`}
                  {dates.length > 1 && ` · ${formatDateTime(chosen.starts_at, zone)}`}
                </p>
              )}
            </section>
          )}

          {!opening && chosen?.sale_status === 'postponed' && (
            <p role="status">
              This date was postponed.{' '}
              {chosen.postponement?.new_starts_at
                ? `New date: ${formatDateTime(chosen.postponement.new_starts_at, zone)}.`
                : 'The new date is not known yet.'}{' '}
              {chosen.postponement?.message}
            </p>
          )}
          {!opening && chosen?.sale_status === 'coming_soon' && (
            <p role="status">Tickets for this date are not on sale yet. Please check back soon.</p>
          )}
          {!opening && chosen?.sale_status === 'closed' && (
            <p role="status">Sales for this date have closed.</p>
          )}
          {!opening && dates.length > 1 && (
            <button
              type="button"
              className="choose-seats"
              disabled={!onSale}
              onClick={() => goTo(chosen!.id)}
            >
              Choose seats
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
