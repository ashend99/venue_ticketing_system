import { useState } from 'react'
import type { FormEvent } from 'react'

import { api } from '../api'
import { formatDateTime, SALE_STATUS_LABEL, toLocalInput } from '../format'
import type { EventInfo, OccurrenceInfo } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'
import { Badge, ConfirmDialog, Panel } from '../ui'
import ShowingActions from './ShowingActions'

const SALE_TONE: Record<string, 'neutral' | 'good' | 'warn' | 'bad'> = {
  on_sale: 'good',
  coming_soon: 'neutral',
  draft: 'neutral',
  closed: 'warn',
  paused: 'warn',
  postponed: 'warn',
  cancelled: 'bad',
}

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const TIME_PATTERN = /^([01]?\d|2[0-3]):([0-5]\d)$/

/** The calendar day (YYYY-MM-DD) of a moment in the tenant's time zone. */
function dayKey(iso: string, zone: string): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: zone }).format(new Date(iso))
}

/** The clock time (HH:mm) of a moment in the tenant's time zone. */
function clock(iso: string, zone: string): string {
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: zone,
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(iso))
}

/**
 * Lists the days from `from` to `to` (inclusive) that fall on the ticked weekdays.
 *
 * Args:
 *   from: First day, `YYYY-MM-DD`.
 *   to: Last day, `YYYY-MM-DD`.
 *   weekdays: Seven flags, Monday first.
 *
 * Returns:
 *   The matching days as `YYYY-MM-DD` text. Empty when the range is empty or backwards.
 */
export function daysInRange(from: string, to: string, weekdays: boolean[]): string[] {
  if (!from || !to) return []
  const days: string[] = []
  // UTC arithmetic keeps whole days exact, whatever the browser's time zone.
  const end = Date.parse(`${to}T00:00:00Z`)
  for (let t = Date.parse(`${from}T00:00:00Z`); t <= end && days.length < 400; t += 86_400_000) {
    const date = new Date(t)
    const mondayFirst = (date.getUTCDay() + 6) % 7
    if (weekdays[mondayFirst]) days.push(date.toISOString().slice(0, 10))
  }
  return days
}

/** Splits "10:00, 14:30" into valid times; anything else is reported as bad. */
function parseTimes(text: string): { times: string[]; bad: string[] } {
  const parts = text
    .split(/[,\s]+/)
    .map((part) => part.trim())
    .filter(Boolean)
  return {
    times: parts.filter((part) => TIME_PATTERN.test(part)),
    bad: parts.filter((part) => !TIME_PATTERN.test(part)),
  }
}

/**
 * The dates of one event: the list (grouped by day), and two ways to add dates.
 *
 * "One date" suits a concert or a match. "Repeat" suits a film or a run of shows: pick a range of
 * days, the weekdays and the showtimes, and every combination is created as a draft.
 */
export default function DatesPanel({
  event,
  attempt,
  reload,
}: {
  event: EventInfo
  attempt: (run: () => Promise<unknown>, done: string) => Promise<boolean>
  reload: () => void
}) {
  const { time_zone: zone } = useDisplaySettings()
  const [how, setHow] = useState<'one' | 'repeat'>('one')
  const [starts, setStarts] = useState('')
  const [ends, setEnds] = useState('')
  // A long list starts closed, so the rest of the page stays close by.
  const [listOpen, setListOpen] = useState(() => event.occurrences.length <= 5)
  const [move, setMove] = useState<{ id: string; starts: string; ends: string } | null>(null)
  const [toDelete, setToDelete] = useState<OccurrenceInfo | null>(null)
  const [clearing, setClearing] = useState(false)
  // With no dates yet the add form is the point of the panel; afterwards it waits to be asked for.
  const [adding, setAdding] = useState(() => event.occurrences.length === 0)
  const [run, setRun] = useState({
    from: '',
    to: '',
    weekdays: [true, true, true, true, true, true, true],
    times: '10:00, 14:00, 19:00',
    duration: '120',
  })

  const today = dayKey(new Date().toISOString(), zone)
  const days = daysInRange(run.from, run.to, run.weekdays)
  const { times, bad } = parseTimes(run.times)
  const count = days.length * times.length
  const duration = Math.floor(Number(run.duration))
  const repeatReady =
    count > 0 && count <= 500 && bad.length === 0 && days.length <= 366 && duration >= 1

  const drafts = event.occurrences.filter((o) => o.status === 'draft')
  const sorted = [...event.occurrences].sort((a, b) => a.starts_at.localeCompare(b.starts_at))
  const groups = sorted.reduce<{ day: string; items: OccurrenceInfo[] }[]>((acc, o) => {
    const day = dayKey(o.starts_at, zone)
    const last = acc[acc.length - 1]
    if (last?.day === day) last.items.push(o)
    else acc.push({ day, items: [o] })
    return acc
  }, [])

  const dayLabel = (iso: string) =>
    new Intl.DateTimeFormat('en-GB', {
      timeZone: zone,
      day: 'numeric',
      month: 'short',
      year: 'numeric',
    }).format(new Date(iso))

  const act = (o: OccurrenceInfo, verb: string, done: string) =>
    attempt(() => api('POST', `/admin/occurrences/${o.id}/${verb}`), done)

  function addOne(e: FormEvent) {
    e.preventDefault()
    void attempt(
      () =>
        api('POST', `/admin/events/${event.id}/occurrences`, {
          starts_at: new Date(starts).toISOString(),
          ends_at: new Date(ends).toISOString(),
        }),
      'Date added.',
    ).then((ok) => {
      if (ok) {
        setStarts('')
        setEnds('')
      }
    })
  }

  function addRun(e: FormEvent) {
    e.preventDefault()
    void attempt(
      () =>
        api('POST', `/admin/events/${event.id}/bulk-schedule`, {
          days,
          start_times: times,
          duration_minutes: duration,
        }),
      `${count} showings added as drafts. Publish them when you are ready.`,
    )
  }

  function publishAll() {
    void attempt(async () => {
      const result = await api<{ published: number; failed: Record<string, string> }>(
        'POST',
        `/admin/events/${event.id}/publish-all`,
      )
      const reasons = [...new Set(Object.values(result.failed))]
      if (reasons.length > 0) {
        throw new Error(`${result.published} published. Not published: ${reasons.join(' ')}`)
      }
    }, 'All drafts published.')
  }

  return (
    <Panel title="Dates">
      {sorted.length > 0 && (
        <p className="date-summary">
          <strong>
            {dayLabel(sorted[0].starts_at)}
            {dayKey(sorted[0].starts_at, zone) !==
              dayKey(sorted[sorted.length - 1].starts_at, zone) &&
              ` to ${dayLabel(sorted[sorted.length - 1].starts_at)}`}
          </strong>{' '}
          · {sorted.length} {sorted.length === 1 ? 'showing' : 'showings'} (
          {sorted.length - drafts.length} published, {drafts.length}{' '}
          {drafts.length === 1 ? 'draft' : 'drafts'})
        </p>
      )}
      {sorted.length > 0 && (
        <div className="form-actions">
          <button type="button" onClick={() => setAdding(!adding)}>
            {adding ? 'Close' : 'Add more dates'}
          </button>
        </div>
      )}
      {adding && (
        <>
          <div className="inline-form">
            <h3>Add dates</h3>
            <div className="choice" role="radiogroup" aria-label="How to add dates">
              <label>
                <input
                  type="radio"
                  name="how"
                  checked={how === 'one'}
                  onChange={() => setHow('one')}
                />
                One date
              </label>
              <label>
                <input
                  type="radio"
                  name="how"
                  checked={how === 'repeat'}
                  onChange={() => setHow('repeat')}
                />
                Repeat over several days
              </label>
            </div>
          </div>

          {how === 'one' ? (
            <form onSubmit={addOne} className="inline-form" aria-label="Add one date">
              <label>
                Starts
                <input
                  type="datetime-local"
                  min={toLocalInput(new Date().toISOString())}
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
              <div className="form-actions">
                <button type="submit">Add date</button>
              </div>
            </form>
          ) : (
            <form onSubmit={addRun} className="inline-form" aria-label="Repeat over several days">
              <label>
                First day
                <input
                  type="date"
                  min={today}
                  value={run.from}
                  onChange={(e) => setRun({ ...run, from: e.target.value })}
                  required
                />
              </label>
              <label>
                Last day
                <input
                  type="date"
                  min={run.from || today}
                  value={run.to}
                  onChange={(e) => setRun({ ...run, to: e.target.value })}
                  required
                />
              </label>
              <div className="weekdays" role="group" aria-label="Days of the week">
                {WEEKDAYS.map((name, index) => (
                  <label key={name}>
                    <input
                      type="checkbox"
                      checked={run.weekdays[index]}
                      onChange={(e) =>
                        setRun({
                          ...run,
                          weekdays: run.weekdays.map((on, i) =>
                            i === index ? e.target.checked : on,
                          ),
                        })
                      }
                    />
                    {name}
                  </label>
                ))}
              </div>
              <label>
                Show times each day (24-hour, separated by commas)
                <input
                  value={run.times}
                  onChange={(e) => setRun({ ...run, times: e.target.value })}
                  required
                />
              </label>
              <label>
                Length of each show (minutes)
                <input
                  type="number"
                  min="1"
                  max="1440"
                  value={run.duration}
                  onChange={(e) => setRun({ ...run, duration: e.target.value })}
                  required
                />
              </label>
              <div className="form-actions">
                <button type="submit" disabled={!repeatReady}>
                  {count > 0 ? `Add ${count} showings` : 'Add showings'}
                </button>
                <small>
                  {bad.length > 0
                    ? `Not a time: ${bad.join(', ')}. Use 10:00 or 14:30.`
                    : count > 500
                      ? 'That is too many at once. Use a shorter range.'
                      : count > 0
                        ? `${days.length} ${days.length === 1 ? 'day' : 'days'} × ${times.length} show ${times.length === 1 ? 'time' : 'times'}. They are added as drafts; nothing goes on sale until you publish.`
                        : 'Choose the first and last day.'}
                </small>
              </div>
            </form>
          )}
        </>
      )}

      {event.occurrences.length === 0 ? (
        <p className="empty">No dates yet. Add one above.</p>
      ) : (
        <>
          <div className="toolbar-line">
            <h3>Added dates</h3>
            <small>
              {event.occurrences.length} {event.occurrences.length === 1 ? 'date' : 'dates'}
              {drafts.length > 0 && `, ${drafts.length} still in draft`}
            </small>
            <button
              type="button"
              className="secondary"
              aria-expanded={listOpen}
              onClick={() => setListOpen(!listOpen)}
            >
              {listOpen ? 'Hide dates' : 'Show dates'}
            </button>
            {drafts.length > 1 && (
              <button type="button" onClick={publishAll}>
                Publish all {drafts.length} drafts
              </button>
            )}
            {drafts.length > 0 && (
              <button type="button" className="danger" onClick={() => setClearing(true)}>
                Clear drafts ({drafts.length})
              </button>
            )}
          </div>
          {listOpen &&
            groups.map((group) => (
              <div key={group.day} className="day-group">
                <h3>
                  {new Intl.DateTimeFormat('en-GB', {
                    timeZone: zone,
                    weekday: 'long',
                    day: 'numeric',
                    month: 'long',
                    year: 'numeric',
                  }).format(new Date(group.items[0].starts_at))}
                </h3>
                <ul className="rows">
                  {group.items.map((o) => (
                    <li key={o.id}>
                      <div className="row-main">
                        <strong>
                          {clock(o.starts_at, zone)} to {clock(o.ends_at, zone)}
                        </strong>{' '}
                        <Badge tone={SALE_TONE[o.sale_status]}>
                          {SALE_STATUS_LABEL[o.sale_status]}
                        </Badge>
                        <div>
                          <small>Sales open {formatDateTime(o.public_sales_open_at, zone)}</small>
                        </div>
                        {o.status === 'draft' &&
                          o.problems?.map((p) => (
                            <div key={p.code}>
                              <small>⚠ {p.message}</small>
                            </div>
                          ))}
                        {o.status === 'draft' && (o.clashes?.length ?? 0) > 0 && (
                          <div>
                            <small>⚠ The room is already used at this time.</small>
                          </div>
                        )}
                      </div>
                      <div className="actions">
                        {o.status === 'draft' && (
                          <button
                            type="button"
                            onClick={() => void act(o, 'publish', 'Published.')}
                          >
                            Publish
                          </button>
                        )}
                        {o.status === 'published' && (
                          <>
                            <button
                              type="button"
                              className="secondary"
                              onClick={() => void act(o, 'pause', 'Sales paused.')}
                            >
                              Pause sales
                            </button>
                            <button
                              type="button"
                              className="secondary"
                              onClick={() => void act(o, 'unpublish', 'Back to draft.')}
                            >
                              Back to draft
                            </button>
                          </>
                        )}
                        {o.status === 'paused' && (
                          <button
                            type="button"
                            onClick={() => void act(o, 'resume', 'Sales resumed.')}
                          >
                            Resume sales
                          </button>
                        )}
                        {(o.status === 'draft' ||
                          o.status === 'published' ||
                          o.status === 'paused') && (
                          <button
                            type="button"
                            className="secondary"
                            onClick={() =>
                              setMove(
                                move?.id === o.id
                                  ? null
                                  : {
                                      id: o.id,
                                      starts: toLocalInput(o.starts_at),
                                      ends: toLocalInput(o.ends_at),
                                    },
                              )
                            }
                          >
                            Change time
                          </button>
                        )}
                        {o.status === 'draft' && (
                          <button type="button" className="danger" onClick={() => setToDelete(o)}>
                            Delete
                          </button>
                        )}
                      </div>
                      {move?.id === o.id && (
                        <div className="row-extra fields">
                          <label>
                            New start
                            <input
                              type="datetime-local"
                              value={move.starts}
                              onChange={(e) => setMove({ ...move, starts: e.target.value })}
                            />
                          </label>
                          <label>
                            New end
                            <input
                              type="datetime-local"
                              value={move.ends}
                              onChange={(e) => setMove({ ...move, ends: e.target.value })}
                            />
                          </label>
                          <div className="form-actions">
                            <button
                              type="button"
                              disabled={!move.starts || !move.ends}
                              onClick={() =>
                                void attempt(
                                  () =>
                                    api('PATCH', `/admin/occurrences/${o.id}`, {
                                      starts_at: new Date(move.starts).toISOString(),
                                      ends_at: new Date(move.ends).toISOString(),
                                    }),
                                  'Time changed.',
                                ).then((ok) => ok && setMove(null))
                              }
                            >
                              Save time
                            </button>
                            <button
                              type="button"
                              className="secondary"
                              onClick={() => setMove(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      )}
                      {o.status && o.status !== 'draft' && (
                        <div className="row-extra">
                          <ShowingActions occurrence={o} onChanged={reload} />
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
        </>
      )}

      {clearing && (
        <ConfirmDialog
          title={
            drafts.length === 1 ? 'Clear 1 draft date?' : `Clear ${drafts.length} draft dates?`
          }
          confirmLabel="Yes, clear"
          onCancel={() => setClearing(false)}
          onConfirm={() => {
            setClearing(false)
            void attempt(async () => {
              const result = await api<{ kept: number }>(
                'DELETE',
                `/admin/events/${event.id}/drafts`,
              )
              if (result.kept > 0) {
                throw new Error(
                  `${result.kept} could not be removed because they were on sale before.`,
                )
              }
            }, 'Drafts cleared.')
          }}
        >
          <p>
            Every draft date of this event will be removed. Published dates stay. This cannot be
            undone.
          </p>
        </ConfirmDialog>
      )}

      {toDelete && (
        <ConfirmDialog
          title="Delete this date?"
          onCancel={() => setToDelete(null)}
          onConfirm={() => {
            const target = toDelete
            setToDelete(null)
            void attempt(() => api('DELETE', `/admin/occurrences/${target.id}`), 'Date deleted.')
          }}
        >
          <p>
            {clock(toDelete.starts_at, zone)} on {dayKey(toDelete.starts_at, zone)} is a draft and
            will be removed. This cannot be undone.
          </p>
        </ConfirmDialog>
      )}
    </Panel>
  )
}
