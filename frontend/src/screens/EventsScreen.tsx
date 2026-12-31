import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'

import { useAuth } from '../AuthContext'
import { useDisplaySettings } from '../useDisplaySettings'
import RemoveEvent from './RemoveEvent'
import { api } from '../api'
import { SALE_STATUS_LABEL, toLocalInput, formatDateTime } from '../format'
import { useRoute } from '../router'
import type { EventInfo, VenueTree } from '../types'
import { Badge, BackLink, ConfirmDialog, Notices, PageHeader, Panel } from '../ui'
import DatesPanel from './DatesPanel'
import PriceTemplates from './PriceTemplates'
import SectionPrices from './SectionPrices'

/** A confirmed layout an event can use, and the room it belongs to. */
interface LayoutChoice {
  id: string
  name: string
  roomId: string
}

const SALE_TONE: Record<string, 'neutral' | 'good' | 'warn' | 'bad'> = {
  on_sale: 'good',
  coming_soon: 'neutral',
  draft: 'neutral',
  closed: 'warn',
  paused: 'warn',
  postponed: 'warn',
  cancelled: 'bad',
}

/** Events: a list, and one page per event for its details, prices and dates. */
export default function EventsScreen() {
  const [route, go] = useRoute()
  const eventId = route[0] === 'events' ? route[1] : undefined
  const [events, setEvents] = useState<EventInfo[]>([])
  const [layouts, setLayouts] = useState<LayoutChoice[]>([])
  const [allRooms, setAllRooms] = useState<{ id: string; name: string }[]>([])
  const [loaded, setLoaded] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const fail = (caught: unknown) =>
    setError(caught instanceof Error ? caught.message : 'Something went wrong.')

  const fetchAll = useCallback(async () => {
    const [list, tree] = await Promise.all([
      api<EventInfo[]>('GET', '/admin/events'),
      api<VenueTree>('GET', '/admin/venues').catch(() => null),
    ])
    return { list, tree }
  }, [])
  const apply = useCallback(({ list, tree }: Awaited<ReturnType<typeof fetchAll>>) => {
    setEvents(list)
    setLoaded(true)
    if (tree) {
      setAllRooms(tree.locations.flatMap((l) => l.rooms.map((r) => ({ id: r.id, name: r.name }))))
      setLayouts(
        tree.locations.flatMap((l) =>
          l.rooms.flatMap((r) =>
            r.layouts
              .filter((x) => x.accepted)
              .map((x) => ({ id: x.id, name: x.name, roomId: r.id })),
          ),
        ),
      )
    }
  }, [])

  useEffect(() => {
    fetchAll().then(apply, fail)
  }, [fetchAll, apply])

  /** Runs a change, shows what happened, then reloads the list. Returns true when it worked. */
  async function attempt(run: () => Promise<unknown>, done: string): Promise<boolean> {
    setError('')
    setMessage('')
    let worked = false
    try {
      await run()
      setMessage(done)
      worked = true
    } catch (caught) {
      fail(caught)
    }
    await fetchAll().then(apply, fail)
    return worked
  }

  const current = events.find((e) => e.id === eventId)

  if (eventId && !current && loaded) {
    return (
      <section>
        <BackLink onClick={() => go('events')}>Back to events</BackLink>
        <p role="alert">This event could not be found. It may have been removed.</p>
      </section>
    )
  }
  if (current) {
    return (
      <EventPage
        event={current}
        onBack={() => go('events')}
        attempt={attempt}
        reload={() => void fetchAll().then(apply, fail)}
        message={message}
        error={error}
      />
    )
  }

  return (
    <EventList
      events={events}
      layouts={layouts}
      rooms={allRooms}
      message={message}
      error={error}
      onOpen={(id) => {
        setMessage('')
        setError('')
        go('events', id)
      }}
      attempt={attempt}
      onDelete={async (item) => {
        await attempt(() => api('DELETE', `/admin/events/${item.id}`), `Deleted ${item.name}.`)
      }}
      onCreate={async (name, layout) => {
        const created = await api<{ id: string }>('POST', '/admin/events', { name, layout }).catch(
          (caught: unknown) => {
            fail(caught)
            return null
          },
        )
        await fetchAll().then(apply, fail)
        if (created) go('events', created.id)
      }}
    />
  )
}

function EventList({
  events,
  layouts,
  rooms,
  message,
  error,
  onOpen,
  onCreate,
  onDelete,
  attempt,
}: {
  attempt: (run: () => Promise<unknown>, done: string) => Promise<boolean>
  events: EventInfo[]
  layouts: LayoutChoice[]
  rooms: { id: string; name: string }[]
  message: string
  error: string
  onOpen: (id: string) => void
  onCreate: (name: string, layout: string | undefined) => Promise<void>
  onDelete: (event: EventInfo) => Promise<void>
}) {
  const [toDelete, setToDelete] = useState<EventInfo | null>(null)
  const [toRemove, setToRemove] = useState<EventInfo | null>(null)
  const { modeFor } = useAuth()
  const [removed, setRemoved] = useState<EventInfo[] | null>(null)
  const published = (item: EventInfo) => item.occurrences.some((o) => o.status !== 'draft')
  const [name, setName] = useState('')
  const [layoutId, setLayoutId] = useState('')
  const [roomId, setRoomId] = useState('')
  // A room is chosen first; only its confirmed layouts are offered. It starts on a room that
  // has one, so the form is ready to use.
  const usable = rooms.find((r) => layouts.some((l) => l.roomId === r.id))
  const room = rooms.some((r) => r.id === roomId) ? roomId : ((usable ?? rooms[0])?.id ?? '')
  const inRoom = layouts.filter((l) => l.roomId === room)
  const layout = inRoom.some((l) => l.id === layoutId) ? layoutId : inRoom[0]?.id
  const [adding, setAdding] = useState(false)

  function submit(event: FormEvent) {
    event.preventDefault()
    void onCreate(name, layout).then(() => setName(''))
  }

  return (
    <section>
      <PageHeader
        title="Events"
        subtitle="Create an event, set its prices and dates, then publish a date to start selling."
        actions={
          events.length > 0 && (
            <button type="button" onClick={() => setAdding(!adding)}>
              {adding ? 'Close' : 'New event'}
            </button>
          )
        }
      />
      <Notices message={message} error={error} />

      {(adding || events.length === 0) && (
        <form onSubmit={submit}>
          <h2>New event</h2>
          <label>
            Event name
            <input value={name} onChange={(e) => setName(e.target.value)} required />
          </label>
          <label>
            Room
            <select value={room} onChange={(e) => setRoomId(e.target.value)} required>
              {rooms.length === 0 && <option value="">No rooms yet</option>}
              {rooms.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Layout
            <select value={layout ?? ''} onChange={(e) => setLayoutId(e.target.value)} required>
              {inRoom.length === 0 && <option value="">No confirmed layout</option>}
              {inRoom.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name}
                </option>
              ))}
            </select>
          </label>
          {inRoom.length === 0 && (
            <p className="hint">
              {rooms.length === 0
                ? 'Add a room and confirm its layout under Rooms first.'
                : 'Open this room under Rooms, then confirm one of its layouts.'}
            </p>
          )}
          <div className="form-actions">
            <button type="submit">Create event</button>
          </div>
        </form>
      )}

      {events.length > 0 && (
        <div className="table-wrap">
          <table aria-label="Events">
            <thead>
              <tr>
                <th>Event</th>
                <th>Dates</th>
                <th>Next</th>
                <th aria-label="Open" />
              </tr>
            </thead>
            <tbody>
              {events.map((item) => {
                const next = [...item.occurrences].sort((a, b) =>
                  a.starts_at.localeCompare(b.starts_at),
                )[0]
                return (
                  <tr key={item.id}>
                    <td>
                      <button type="button" className="link" onClick={() => onOpen(item.id)}>
                        {item.name}
                      </button>
                    </td>
                    <td>
                      {item.occurrences.length} {item.occurrences.length === 1 ? 'date' : 'dates'}
                    </td>
                    <td>
                      {next ? (
                        <Badge tone={SALE_TONE[next.sale_status]}>
                          {SALE_STATUS_LABEL[next.sale_status]}
                        </Badge>
                      ) : (
                        <small>No dates yet</small>
                      )}
                    </td>
                    <td className="end">
                      <button
                        type="button"
                        aria-label={`Open ${item.name}`}
                        onClick={() => onOpen(item.id)}
                      >
                        Open
                      </button>{' '}
                      {(!published(item) || modeFor('event.delete') !== 'not_allowed') && (
                        <button
                          type="button"
                          className="danger"
                          aria-label={`Delete ${item.name}`}
                          onClick={() => (published(item) ? setToRemove : setToDelete)(item)}
                        >
                          Delete
                        </button>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      <div className="form-actions">
        <button
          type="button"
          className="secondary"
          onClick={() => {
            if (removed) setRemoved(null)
            else void api<EventInfo[]>('GET', '/admin/events?removed=1').then(setRemoved)
          }}
        >
          {removed ? 'Hide removed events' : 'Show removed events'}
        </button>
      </div>
      {removed && <RemovedEvents events={removed} />}
      <PriceTemplates />
      {toRemove && (
        <RemoveEvent
          event={toRemove}
          attempt={async (run, done) => {
            const worked = await attempt(run, done)
            setRemoved(null)
            return worked
          }}
          onClose={() => setToRemove(null)}
        />
      )}
      {toDelete && (
        <ConfirmDialog
          title={`Delete ${toDelete.name}?`}
          onCancel={() => setToDelete(null)}
          onConfirm={() => {
            const target = toDelete
            setToDelete(null)
            void onDelete(target)
          }}
        >
          <p>
            The event, its prices and its {toDelete.occurrences.length === 1 ? 'date' : 'dates'}{' '}
            will be removed. This cannot be undone.
          </p>
        </ConfirmDialog>
      )}
    </section>
  )
}

/** Deleted events that had been published, kept so staff can still see their showings. */
function RemovedEvents({ events }: { events: EventInfo[] }) {
  const { time_zone: zone } = useDisplaySettings()
  if (events.length === 0) return <p className="empty">No removed events.</p>
  return (
    <div className="table-wrap">
      <table aria-label="Removed events">
        <thead>
          <tr>
            <th>Event</th>
            <th>Removed</th>
            <th>Showings</th>
          </tr>
        </thead>
        <tbody>
          {events.map((item) => (
            <tr key={item.id}>
              <td>{item.name}</td>
              <td>{item.removed_at && formatDateTime(item.removed_at, zone)}</td>
              <td>
                {item.occurrences.map((o) => (
                  <div key={o.id}>
                    {formatDateTime(o.starts_at, zone)}{' '}
                    <Badge tone={SALE_TONE[o.sale_status]}>
                      {SALE_STATUS_LABEL[o.sale_status]}
                    </Badge>
                  </div>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function EventPage({
  event,
  onBack,
  attempt,
  reload,
  message,
  error,
}: {
  event: EventInfo
  onBack: () => void
  attempt: (run: () => Promise<unknown>, done: string) => Promise<boolean>
  reload: () => void
  message: string
  error: string
}) {
  const [details, setDetails] = useState({
    description: event.description,
    image: event.image_url,
    youtube: event.promo_youtube_url ?? '',
    video: event.promo_video_url ?? '',
    opens: event.sales_open_at ? toLocalInput(event.sales_open_at) : '',
  })
  const [tierName, setTierName] = useState('')
  const [tierAmount, setTierAmount] = useState('')
  const [editTier, setEditTier] = useState<{ id: string; amount: string } | null>(null)
  const [tierToDelete, setTierToDelete] = useState<{ id: string; name: string } | null>(null)

  // Amounts are typed in whole currency units and stored in minor units.
  const minor = (text: string) => Math.round(Number(text) * 100)

  function saveDetails(e: FormEvent) {
    e.preventDefault()
    void attempt(
      () =>
        api('PATCH', `/admin/events/${event.id}`, {
          description: details.description,
          image_url: details.image,
          promo_youtube_url: details.youtube,
          promo_video_url: details.video,
          // Sent only when changed, so saving other details never moves sales times.
          ...(details.opens &&
            details.opens !== (event.sales_open_at ? toLocalInput(event.sales_open_at) : '') && {
              sales_open_at: new Date(details.opens).toISOString(),
            }),
        }),
      'Details saved.',
    )
  }

  function addTier(e: FormEvent) {
    e.preventDefault()
    void attempt(
      () =>
        api('POST', `/admin/events/${event.id}/tiers`, {
          name: tierName,
          amount_minor: minor(tierAmount),
        }),
      'Price added.',
    ).then((ok) => {
      if (ok) {
        setTierName('')
        setTierAmount('')
      }
    })
  }

  return (
    <section aria-label={`Event ${event.name}`}>
      <BackLink onClick={onBack}>Back to events</BackLink>
      <PageHeader
        title={event.name}
        subtitle={`${event.occurrences.length} ${event.occurrences.length === 1 ? 'date' : 'dates'}`}
      />
      <Notices message={message} error={error} />

      <Panel title="Prices" hint="New orders use the new price. Tickets already sold keep theirs.">
        {event.tiers.length === 0 ? (
          <p className="empty">No prices yet. Add one below.</p>
        ) : (
          <ul className="rows">
            {event.tiers.map((tier) => (
              <li key={tier.id}>
                <div className="row-main">
                  <strong>{tier.name}</strong>
                  {editTier?.id !== tier.id && (
                    <span className="amount">{tier.amount_display}</span>
                  )}
                </div>
                {editTier?.id === tier.id ? (
                  <div className="actions">
                    <input
                      aria-label={`New amount for ${tier.name}`}
                      type="number"
                      step="0.01"
                      min="0"
                      value={editTier.amount}
                      onChange={(e) => setEditTier({ ...editTier, amount: e.target.value })}
                    />
                    <button
                      type="button"
                      disabled={editTier.amount === ''}
                      onClick={() =>
                        void attempt(
                          () =>
                            api('PATCH', `/admin/tiers/${tier.id}`, {
                              amount_minor: minor(editTier.amount),
                            }),
                          'Price changed.',
                        ).then((ok) => ok && setEditTier(null))
                      }
                    >
                      Save price
                    </button>
                    <button type="button" className="secondary" onClick={() => setEditTier(null)}>
                      Cancel
                    </button>
                  </div>
                ) : (
                  <div className="actions">
                    <button
                      type="button"
                      className="secondary"
                      aria-label={`Change price of ${tier.name}`}
                      onClick={() =>
                        setEditTier({ id: tier.id, amount: String(tier.amount_minor / 100) })
                      }
                    >
                      Change
                    </button>
                    <button
                      type="button"
                      className="danger"
                      aria-label={`Delete price ${tier.name}`}
                      onClick={() => setTierToDelete(tier)}
                    >
                      Delete
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
        <form onSubmit={addTier} className="inline-form">
          <h3>Add a price</h3>
          <label>
            Price name
            <input value={tierName} onChange={(e) => setTierName(e.target.value)} required />
          </label>
          <label>
            Amount
            <input
              type="number"
              step="0.01"
              min="0"
              value={tierAmount}
              onChange={(e) => setTierAmount(e.target.value)}
              required
            />
          </label>
          <div className="form-actions">
            <button type="submit">Add price</button>
          </div>
        </form>
        {tierToDelete && (
          <ConfirmDialog
            title={`Delete the price ${tierToDelete.name}?`}
            onCancel={() => setTierToDelete(null)}
            onConfirm={() => {
              const target = tierToDelete
              setTierToDelete(null)
              void attempt(() => api('DELETE', `/admin/tiers/${target.id}`), 'Price deleted.')
            }}
          >
            <p>A price that a section or a published date uses cannot be deleted.</p>
          </ConfirmDialog>
        )}
      </Panel>

      {/* The key restarts the panel with what the server saved after each change. */}
      <SectionPrices key={JSON.stringify(event.section_prices)} event={event} attempt={attempt} />

      <DatesPanel event={event} attempt={attempt} reload={reload} />

      <form onSubmit={saveDetails}>
        <h2>Details</h2>
        <label className="wide">
          Description
          <textarea
            value={details.description}
            onChange={(e) => setDetails({ ...details, description: e.target.value })}
          />
        </label>
        <label>
          Picture address
          <input
            type="url"
            placeholder="https://…"
            value={details.image}
            onChange={(e) => setDetails({ ...details, image: e.target.value })}
          />
        </label>
        <label>
          Promo video: YouTube link
          <input
            type="url"
            placeholder="https://youtu.be/…"
            value={details.youtube}
            onChange={(e) => setDetails({ ...details, youtube: e.target.value })}
          />
        </label>
        <label>
          Promo video: file link for the 3D screen
          <input
            type="url"
            placeholder="https://….mp4"
            value={details.video}
            onChange={(e) => setDetails({ ...details, video: e.target.value })}
          />
        </label>
        <p className="hint">
          Both are optional. Only add videos you have permission to use. The file must be on a host
          that lets other sites load it.
        </p>
        <label>
          Sales open on
          <input
            type="datetime-local"
            value={details.opens}
            onChange={(e) => setDetails({ ...details, opens: e.target.value })}
          />
        </label>
        <p className="hint">
          Applies to every upcoming date, published ones too. Left empty, a date sells as soon as it
          is published.
        </p>
        <div className="form-actions">
          <button type="submit">Save details</button>
        </div>
      </form>
    </section>
  )
}
