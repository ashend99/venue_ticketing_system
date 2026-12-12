import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'

import { api, ApiError } from '../api'
import { formatDateTime, SALE_STATUS_LABEL } from '../format'
import type { EventInfo, OccurrenceInfo, VenueTree } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'
import ShowingActions from './ShowingActions'

/** Events, their prices and dates, and publishing. */
export default function EventsScreen() {
  const { time_zone: zone } = useDisplaySettings()
  const [events, setEvents] = useState<EventInfo[]>([])
  const [layouts, setLayouts] = useState<{ id: string; label: string }[]>([])
  const [name, setName] = useState('')
  const [layoutId, setLayoutId] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const [tierName, setTierName] = useState('')
  const [tierAmount, setTierAmount] = useState('')
  const [starts, setStarts] = useState('')
  const [ends, setEnds] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const fail = (caught: unknown) =>
    setError(caught instanceof ApiError ? caught.message : 'Something went wrong.')

  const fetchAll = useCallback(async () => {
    const [list, tree] = await Promise.all([
      api<EventInfo[]>('GET', '/admin/events'),
      api<VenueTree>('GET', '/admin/venues').catch(() => null),
    ])
    return { list, tree }
  }, [])
  const apply = useCallback(({ list, tree }: Awaited<ReturnType<typeof fetchAll>>) => {
    setEvents(list)
    if (tree) {
      setLayouts(
        tree.locations.flatMap((l) =>
          l.rooms.flatMap((r) =>
            r.layouts
              .filter((x) => x.accepted)
              .map((x) => ({ id: x.id, label: `${r.name} — ${x.name}` })),
          ),
        ),
      )
    }
  }, [])

  useEffect(() => {
    fetchAll().then(apply, fail)
  }, [fetchAll, apply])

  async function attempt(run: () => Promise<unknown>, done: string) {
    setError('')
    setMessage('')
    try {
      await run()
      setMessage(done)
    } catch (caught) {
      fail(caught)
    }
    await fetchAll().then(apply, fail)
  }

  function createEvent(event: FormEvent) {
    event.preventDefault()
    void attempt(
      () => api('POST', '/admin/events', { name, layout: layoutId || layouts[0]?.id }),
      'Event created.',
    ).then(() => setName(''))
  }

  const current = events.find((e) => e.id === selected)

  function addTier(event: FormEvent) {
    event.preventDefault()
    if (!current) return
    void attempt(
      () =>
        api('POST', `/admin/events/${current.id}/tiers`, {
          name: tierName,
          // Amounts are typed in whole currency units and stored in minor units.
          amount_minor: Math.round(Number(tierAmount) * 100),
        }),
      'Price added.',
    )
  }

  function addDate(event: FormEvent) {
    event.preventDefault()
    if (!current) return
    void attempt(
      () =>
        api('POST', `/admin/events/${current.id}/occurrences`, {
          starts_at: new Date(starts).toISOString(),
          ends_at: new Date(ends).toISOString(),
        }),
      'Date added.',
    )
  }

  const act = (o: OccurrenceInfo, verb: string, done: string) =>
    attempt(() => api('POST', `/admin/occurrences/${o.id}/${verb}`), done)

  return (
    <section>
      <h1>Events</h1>
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}

      <ul aria-label="Events">
        {events.map((item) => (
          <li key={item.id}>
            <button type="button" onClick={() => setSelected(item.id)}>
              {item.name}
            </button>{' '}
            ({item.occurrences.length} {item.occurrences.length === 1 ? 'date' : 'dates'})
          </li>
        ))}
      </ul>

      <form onSubmit={createEvent}>
        <h2>New event</h2>
        <label>
          Event name
          <input value={name} onChange={(e) => setName(e.target.value)} required />
        </label>
        {layouts.length > 1 && (
          <label>
            Layout
            <select value={layoutId} onChange={(e) => setLayoutId(e.target.value)}>
              {layouts.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.label}
                </option>
              ))}
            </select>
          </label>
        )}
        <button type="submit">Create event</button>
      </form>

      {current && (
        <div aria-label={`Event ${current.name}`}>
          <h2>{current.name}</h2>

          <h3>Prices</h3>
          <ul>
            {current.tiers.map((tier) => (
              <li key={tier.id}>
                {tier.name}: {tier.amount_display}
              </li>
            ))}
          </ul>
          <form onSubmit={addTier}>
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
            <button type="submit">Add price</button>
          </form>

          <h3>{current.schedule_mode === 'single' ? 'Date and time' : 'Dates and times'}</h3>
          <ul>
            {current.occurrences.map((o) => (
              <li key={o.id}>
                {formatDateTime(o.starts_at, zone)} — {SALE_STATUS_LABEL[o.sale_status]}
                {o.status === 'draft' && (
                  <>
                    {o.problems?.map((p) => (
                      <div key={p.code}>
                        <small>⚠ {p.message}</small>
                      </div>
                    ))}
                    {(o.clashes?.length ?? 0) > 0 && (
                      <div>
                        <small>⚠ The room is already used at this time.</small>
                      </div>
                    )}
                    <button type="button" onClick={() => void act(o, 'publish', 'Published.')}>
                      Publish
                    </button>
                  </>
                )}
                {o.status === 'published' && (
                  <>
                    <button type="button" onClick={() => void act(o, 'pause', 'Sales paused.')}>
                      Pause sales
                    </button>
                    <button
                      type="button"
                      onClick={() => void act(o, 'unpublish', 'Back to draft.')}
                    >
                      Back to draft
                    </button>
                  </>
                )}
                {o.status === 'paused' && (
                  <button type="button" onClick={() => void act(o, 'resume', 'Sales resumed.')}>
                    Resume sales
                  </button>
                )}
                {o.status && o.status !== 'draft' && (
                  <ShowingActions
                    occurrence={o}
                    onChanged={() => void fetchAll().then(apply, fail)}
                  />
                )}
              </li>
            ))}
          </ul>
          {(current.schedule_mode === 'multiple' || current.occurrences.length === 0) && (
            <form onSubmit={addDate}>
              <label>
                Starts
                <input
                  type="datetime-local"
                  value={starts}
                  onChange={(e) => setStarts(e.target.value)}
                  required
                />
              </label>
              <label>
                Ends
                <input
                  type="datetime-local"
                  value={ends}
                  onChange={(e) => setEnds(e.target.value)}
                  required
                />
              </label>
              <button type="submit">Add date</button>
            </form>
          )}
        </div>
      )}
    </section>
  )
}
