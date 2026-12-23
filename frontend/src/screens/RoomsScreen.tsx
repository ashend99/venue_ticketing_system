import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'

import { api, ApiError } from '../api'
import { useLeaveGuard, useRoute } from '../router'
import SeatPreview from '../seatmap/SeatPreview'
import type { LayoutSummary, RoomNode, SeatSet, VenueTree } from '../types'
import { BackLink, Badge, ConfirmDialog, Notices, PageHeader, Panel } from '../ui'

type Models = NonNullable<VenueTree['models']>
/** Runs a change, shows what happened, then reloads. Resolves to true when it worked. */
type Attempt = (run: () => Promise<unknown>, done: string) => Promise<boolean>

/** Rooms: a table of rooms, a page per room with its layouts, and a page per layout. */
export default function RoomsScreen() {
  const [route, go] = useRoute()
  const [, roomId, layoutId] = route[0] === 'rooms' ? route : []
  const [tree, setTree] = useState<VenueTree | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const fail = useCallback(
    (caught: unknown) =>
      setError(caught instanceof ApiError ? caught.message : 'Could not load rooms.'),
    [],
  )
  const load = useCallback(() => api<VenueTree>('GET', '/admin/venues').then(setTree, fail), [fail])

  useEffect(() => {
    void load()
  }, [load])

  const attempt: Attempt = async (run, done) => {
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
    await load()
    return worked
  }

  const models = tree?.models ?? []
  const rooms = (tree?.locations ?? []).flatMap((location) => location.rooms)
  const open = (...parts: string[]) => {
    setMessage('')
    setError('')
    go('rooms', ...parts)
  }
  const notices = { message, error }

  const room = rooms.find((r) => r.id === roomId)
  const layout = room?.layouts.find((l) => l.id === layoutId)
  if (tree && ((roomId && !room) || (layoutId && !layout))) {
    return (
      <section>
        <BackLink onClick={() => open()}>Back to rooms</BackLink>
        <p role="alert">This could not be found. It may have been removed.</p>
      </section>
    )
  }
  if (room && layout) {
    return (
      <LayoutPage
        key={layout.id}
        room={room}
        layout={layout}
        attempt={attempt}
        fail={fail}
        onBack={() => open(room.id)}
        // Saving or copying may land on a new layout; keep the message while moving to it.
        onMoved={(id) => go('rooms', room.id, id)}
        {...notices}
      />
    )
  }
  if (room) {
    return (
      <RoomPage
        key={room.id}
        room={room}
        models={models}
        attempt={attempt}
        fail={fail}
        onBack={() => open()}
        onOpen={(id) => open(room.id, id)}
        {...notices}
      />
    )
  }
  return (
    <RoomList
      loaded={tree !== null}
      rooms={rooms}
      models={models}
      attempt={attempt}
      fail={fail}
      onOpen={(id) => open(id)}
      {...notices}
    />
  )
}

/** The seats of a room model, fetched when a model is chosen. */
function useModelSeats(folder: string | undefined, fail: (caught: unknown) => void) {
  const [found, setFound] = useState<{ folder: string; data: SeatSet } | null>(null)
  useEffect(() => {
    let live = true
    if (folder) {
      api<SeatSet>('GET', `/admin/models/folders/${folder}`).then((data) => {
        if (live) setFound({ folder, data })
      }, fail)
    }
    return () => {
      live = false
    }
  }, [folder, fail])
  return found && found.folder === folder ? found.data : null
}

interface Notice {
  message: string
  error: string
}

/** The table of rooms, with the form that adds one. */
function RoomList({
  loaded,
  rooms,
  models,
  attempt,
  fail,
  onOpen,
  message,
  error,
}: Notice & {
  loaded: boolean
  rooms: RoomNode[]
  models: Models
  attempt: Attempt
  fail: (caught: unknown) => void
  onOpen: (id: string) => void
}) {
  const [adding, setAdding] = useState(false)
  const [name, setName] = useState('')
  const [chosen, setChosen] = useState('')
  const [toDelete, setToDelete] = useState<RoomNode | null>(null)
  const [editing, setEditing] = useState<RoomNode | null>(null)
  const showForm = loaded && (adding || rooms.length === 0)
  const model = chosen || models[0]?.key || ''
  const preview = useModelSeats(
    showForm ? models.find((m) => m.key === model)?.folder : undefined,
    fail,
  )
  const modelName = (key?: string) => models.find((m) => m.key === key)?.name

  async function submit(event: FormEvent) {
    event.preventDefault()
    let created = ''
    const worked = await attempt(async () => {
      created = (await api<{ id: string }>('POST', '/admin/rooms', { name, model })).id
    }, 'Room added.')
    if (worked) onOpen(created)
  }

  return (
    <section>
      <PageHeader
        title="Rooms"
        subtitle="Where your events happen. Open a room to set up its layouts."
        actions={
          rooms.length > 0 && (
            <button type="button" onClick={() => setAdding(!adding)}>
              {adding ? 'Close' : 'New room'}
            </button>
          )
        }
      />
      <Notices message={message} error={error} />

      {showForm && (
        <form onSubmit={submit}>
          <h2>{rooms.length > 0 ? 'New room' : 'Add your first room'}</h2>
          {models.length === 0 && (
            <p className="hint">Register a model under Models before adding a room.</p>
          )}
          <label>
            Room name
            <input value={name} onChange={(e) => setName(e.target.value)} required />
          </label>
          <ModelSelect models={models} value={model} onChange={setChosen} />
          {preview && <SeatPreview key={model} data={preview} />}
          <div className="form-actions">
            <button type="submit" disabled={models.length === 0}>
              Add room
            </button>
          </div>
        </form>
      )}

      {editing && (
        <EditRoom
          key={editing.id}
          room={editing}
          models={models}
          attempt={attempt}
          onClose={() => setEditing(null)}
        />
      )}

      {rooms.length > 0 && (
        <div className="table-wrap">
          <table aria-label="Rooms">
            <thead>
              <tr>
                <th>Room</th>
                <th>Room model</th>
                <th>Layouts</th>
                <th aria-label="Open" />
              </tr>
            </thead>
            <tbody>
              {rooms.map((room) => (
                <tr key={room.id}>
                  <td>
                    <button type="button" className="link" onClick={() => onOpen(room.id)}>
                      {room.name}
                    </button>
                  </td>
                  <td>{modelName(room.model) ?? <small>None</small>}</td>
                  <td>
                    {room.layouts.length} {room.layouts.length === 1 ? 'layout' : 'layouts'}
                  </td>
                  <td className="end">
                    <button
                      type="button"
                      aria-label={`Open ${room.name}`}
                      onClick={() => onOpen(room.id)}
                    >
                      Open
                    </button>{' '}
                    <button
                      type="button"
                      className="secondary"
                      aria-label={`Edit ${room.name}`}
                      onClick={() => setEditing(room)}
                    >
                      Edit
                    </button>{' '}
                    <button
                      type="button"
                      className="danger"
                      aria-label={`Delete ${room.name}`}
                      onClick={() => setToDelete(room)}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {toDelete && (
        <ConfirmDialog
          title={`Delete ${toDelete.name}?`}
          onCancel={() => setToDelete(null)}
          onConfirm={() => {
            const target = toDelete
            setToDelete(null)
            void attempt(() => api('DELETE', `/admin/rooms/${target.id}`), 'Room deleted.')
          }}
        >
          <p>Only an empty room can be deleted. This cannot be undone.</p>
        </ConfirmDialog>
      )}
    </section>
  )
}

/** Changes a room's name, and its model while it has no layouts yet. */
function EditRoom({
  room,
  models,
  attempt,
  onClose,
}: {
  room: RoomNode
  models: Models
  attempt: Attempt
  onClose: () => void
}) {
  const [name, setName] = useState(room.name)
  const [model, setModel] = useState(room.model ?? '')

  async function submit(event: FormEvent) {
    event.preventDefault()
    const changes = {
      name: name.trim(),
      ...(model !== (room.model ?? '') && { model }),
    }
    const worked = await attempt(
      () => api('PATCH', `/admin/rooms/${room.id}`, changes),
      'Room saved.',
    )
    if (worked) onClose()
  }

  return (
    <form aria-label="Edit room" onSubmit={submit}>
      <h2>Edit {room.name}</h2>
      <label>
        Room name
        <input value={name} onChange={(e) => setName(e.target.value)} required />
      </label>
      {room.layouts.length === 0 && (
        <ModelSelect models={models} value={model} emptyText="Choose a model" onChange={setModel} />
      )}
      <div className="form-actions">
        <button type="submit" disabled={!name.trim()}>
          Save room
        </button>
        <button type="button" className="secondary" onClick={onClose}>
          Cancel
        </button>
      </div>
    </form>
  )
}

/** One room: its layouts, and what the room looks like. */
function RoomPage({
  room,
  models,
  attempt,
  fail,
  onBack,
  onOpen,
  message,
  error,
}: Notice & {
  room: RoomNode
  models: Models
  attempt: Attempt
  fail: (caught: unknown) => void
  onBack: () => void
  onOpen: (layoutId: string) => void
}) {
  const [layoutName, setLayoutName] = useState('')
  const [renaming, setRenaming] = useState<LayoutSummary | null>(null)
  const [toDelete, setToDelete] = useState<LayoutSummary | null>(null)
  const model = room.model ?? ''
  const chosen = models.find((m) => m.key === model)
  const preview = useModelSeats(chosen?.folder, fail)
  const modelName = chosen?.name

  async function addLayout(event: FormEvent) {
    event.preventDefault()
    let created = ''
    const worked = await attempt(async () => {
      created = (
        await api<{ id: string }>('POST', '/admin/layouts', { room: room.id, name: layoutName })
      ).id
    }, 'Layout added.')
    if (worked) onOpen(created)
  }

  return (
    <section>
      <BackLink onClick={onBack}>Back to rooms</BackLink>
      <PageHeader title={room.name} subtitle={modelName ?? 'No room model yet'} />
      <Notices message={message} error={error} />

      <Panel title="Layouts">
        {room.layouts.length === 0 ? (
          <p>No layouts yet.</p>
        ) : (
          <div className="table-wrap">
            <table aria-label="Layouts">
              <thead>
                <tr>
                  <th>Layout</th>
                  <th>Seats used</th>
                  <th>Status</th>
                  <th aria-label="Open" />
                </tr>
              </thead>
              <tbody>
                {room.layouts.map((layout) => (
                  <tr key={layout.id}>
                    <td>
                      <button type="button" className="link" onClick={() => onOpen(layout.id)}>
                        {layout.name}
                      </button>
                    </td>
                    <td>
                      {layout.used_seat_count ?? layout.seat_count} of {layout.seat_count}
                    </td>
                    <td>
                      <Badge tone={layout.accepted ? 'good' : 'warn'}>
                        {layout.accepted ? 'Confirmed' : 'Not confirmed'}
                      </Badge>
                    </td>
                    <td className="end">
                      <button
                        type="button"
                        aria-label={`Open ${layout.name}`}
                        onClick={() => onOpen(layout.id)}
                      >
                        Open
                      </button>{' '}
                      <button
                        type="button"
                        className="secondary"
                        aria-label={`Rename ${layout.name}`}
                        onClick={() => setRenaming(layout)}
                      >
                        Rename
                      </button>{' '}
                      <button
                        type="button"
                        className="secondary"
                        aria-label={`Copy ${layout.name}`}
                        onClick={() =>
                          void attempt(
                            () => api('POST', `/admin/layouts/${layout.id}/copy`),
                            'Layout copied.',
                          )
                        }
                      >
                        Copy
                      </button>{' '}
                      <button
                        type="button"
                        className="danger"
                        aria-label={`Delete ${layout.name}`}
                        onClick={() => setToDelete(layout)}
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {renaming && (
          <RenameLayout
            key={renaming.id}
            layout={renaming}
            attempt={attempt}
            onClose={() => setRenaming(null)}
          />
        )}
        {model ? (
          <form className="inline-form" aria-label="New layout" onSubmit={addLayout}>
            <label>
              New layout name
              <input value={layoutName} onChange={(e) => setLayoutName(e.target.value)} required />
            </label>
            <div className="form-actions">
              <button type="submit">Add layout</button>
            </div>
          </form>
        ) : (
          <p className="hint">
            Choose a room model (Edit, on the Rooms list) before adding a layout.
          </p>
        )}
      </Panel>

      {preview && (
        <Panel title="The room">
          <SeatPreview data={preview} />
        </Panel>
      )}

      {toDelete && (
        <ConfirmDialog
          title={`Delete ${toDelete.name}?`}
          onCancel={() => setToDelete(null)}
          onConfirm={() => {
            const target = toDelete
            setToDelete(null)
            void attempt(() => api('DELETE', `/admin/layouts/${target.id}`), 'Layout deleted.')
          }}
        >
          <p>The layout will be removed. This cannot be undone.</p>
        </ConfirmDialog>
      )}
    </section>
  )
}

/** A layout's new name, typed above the layouts table. */
function RenameLayout({
  layout,
  attempt,
  onClose,
}: {
  layout: LayoutSummary
  attempt: Attempt
  onClose: () => void
}) {
  const [name, setName] = useState(layout.name)

  async function submit(event: FormEvent) {
    event.preventDefault()
    const worked = await attempt(
      () => api('PATCH', `/admin/layouts/${layout.id}`, { name: name.trim() }),
      'Layout renamed.',
    )
    if (worked) onClose()
  }

  return (
    <form className="inline-form" aria-label="Rename layout" onSubmit={submit}>
      <label>
        {`New name for ${layout.name}`}
        <input value={name} onChange={(e) => setName(e.target.value)} required />
      </label>
      <div className="form-actions">
        <button type="submit" disabled={!name.trim()}>
          Save name
        </button>
        <button type="button" className="secondary" onClick={onClose}>
          Cancel
        </button>
      </div>
    </form>
  )
}

/** One layout's seating: leave seats out, check it in 2D and 3D, then save and confirm it. */
function LayoutPage({
  room,
  layout,
  attempt,
  fail,
  onBack,
  onMoved,
  message,
  error,
}: Notice & {
  room: RoomNode
  layout: LayoutSummary
  attempt: Attempt
  fail: (caught: unknown) => void
  onBack: () => void
  onMoved: (layoutId: string) => void
}) {
  const [data, setData] = useState<SeatSet | null>(null)
  // Seats left out on screen; null means nothing has been touched since the last save.
  const [draft, setDraft] = useState<Set<string> | null>(null)
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  // Set while the user is being asked whether to leave; calling it goes where they were heading.
  const [leave, setLeave] = useState<{ go: () => void } | null>(null)

  const load = useCallback(
    () => api<SeatSet>('GET', `/admin/layouts/${layout.id}`).then(setData, fail),
    [layout.id, fail],
  )
  useEffect(() => {
    void load()
  }, [load])

  const saved = new Set((data?.seats ?? []).filter((s) => s.used === false).map((s) => s.seat_key))
  const unused = draft ?? saved
  const total = data?.seats.length ?? layout.seat_count
  const changed = unused.size !== saved.size || [...unused].some((key) => !saved.has(key))
  // A confirmed layout stays locked until someone presses Edit; a new one is open from the start.
  const locked = layout.accepted && !editing

  const ask = useCallback((proceed: () => void) => setLeave({ go: proceed }), [])
  useLeaveGuard(changed, ask)

  /** Leaves the seats out, or puts them all back when every one is already out. */
  function toggle(keys: string[]) {
    const next = new Set(unused)
    const putBack = keys.every((key) => next.has(key))
    keys.forEach((key) => (putBack ? next.delete(key) : next.add(key)))
    setDraft(next)
  }

  /** Saves the seats and confirms the layout in one step, after the user has agreed. */
  async function save() {
    setConfirming(false)
    let target = layout.id
    const worked = await attempt(async () => {
      target = (
        await api<LayoutSummary>('PUT', `/admin/layouts/${layout.id}/unused`, {
          seat_keys: [...unused],
        })
      ).id
      await api('POST', `/admin/layouts/${target}/accept`)
    }, 'Seating saved and confirmed.')
    if (!worked) return
    if (target !== layout.id) {
      setDraft(null)
      // The old address is being replaced by the copy's, so there is nothing to warn about.
      setTimeout(() => onMoved(target))
      return
    }
    await load()
    setDraft(null)
    setEditing(false)
  }

  return (
    <section>
      <BackLink onClick={onBack}>Back to {room.name}</BackLink>
      <PageHeader title={layout.name} subtitle={`${total - unused.size} of ${total} seats used`} />
      <Notices message={message} error={error} />

      <Panel title="Seats">
        <p className="hint">
          {locked
            ? 'This layout is confirmed, so its seats are locked. Press Edit seats to change them.'
            : 'Click a seat, or a row letter, to leave it out or put it back.'}
          {layout.locked && ' Dates already use it, so saving a change makes a copy.'}
        </p>
        {data && <SeatPreview data={data} unused={unused} onToggle={locked ? undefined : toggle} />}
        <div className="form-actions end-row">
          {locked ? (
            <button type="button" onClick={() => setEditing(true)}>
              Edit seats
            </button>
          ) : (
            <>
              {layout.accepted && (
                <button
                  type="button"
                  className="secondary"
                  onClick={() => {
                    setDraft(null)
                    setEditing(false)
                  }}
                >
                  Cancel
                </button>
              )}
              <button type="button" onClick={() => setConfirming(true)}>
                Save seats
              </button>
            </>
          )}
        </div>
      </Panel>

      {confirming && (
        <ConfirmDialog
          title="Save and confirm this seating?"
          confirmLabel="Yes, save"
          cancelLabel="Not yet"
          tone="primary"
          onCancel={() => setConfirming(false)}
          onConfirm={() => void save()}
        >
          <p>
            {total - unused.size} of {total} seats will be used by {layout.name}.
          </p>
        </ConfirmDialog>
      )}

      {leave && (
        <ConfirmDialog
          title="Leave without saving?"
          confirmLabel="Discard changes"
          cancelLabel="Stay"
          onCancel={() => setLeave(null)}
          onConfirm={() => {
            const target = leave
            setLeave(null)
            target.go()
          }}
        >
          <p>Your seat changes have not been saved and confirmed.</p>
        </ConfirmDialog>
      )}
    </section>
  )
}

/** Picks which registered model this room is. */
function ModelSelect({
  models,
  value,
  emptyText,
  onChange,
}: {
  models: Models
  value: string
  emptyText?: string
  onChange: (key: string) => void
}) {
  return (
    <label>
      Room model
      <select value={value} onChange={(e) => onChange(e.target.value)} required>
        {emptyText && <option value="">{emptyText}</option>}
        {models.map((model) => (
          <option key={model.key} value={model.key}>
            {model.name}
          </option>
        ))}
      </select>
    </label>
  )
}
