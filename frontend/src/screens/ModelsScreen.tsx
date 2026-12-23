import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'

import { api, ApiError } from '../api'
import SeatPreview from '../seatmap/SeatPreview'
import type { RegisteredModel, SeatSet } from '../types'
import { ConfirmDialog, Notices, PageHeader, Panel } from '../ui'

interface ModelList {
  registered: RegisteredModel[]
  /** Folders in the model directory that are not registered yet. */
  unregistered: string[]
}

/** The 3D room models: register a folder under a name so rooms can use it. */
export default function ModelsScreen() {
  const [list, setList] = useState<ModelList | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [chosen, setChosen] = useState('')
  const [name, setName] = useState('')
  const [found, setFound] = useState<{ folder: string; data: SeatSet } | null>(null)
  const [renaming, setRenaming] = useState<RegisteredModel | null>(null)
  const [newName, setNewName] = useState('')
  const [toRemove, setToRemove] = useState<RegisteredModel | null>(null)

  const fail = useCallback(
    (caught: unknown) =>
      setError(caught instanceof ApiError ? caught.message : 'Could not load models.'),
    [],
  )
  const load = useCallback(() => api<ModelList>('GET', '/admin/models').then(setList, fail), [fail])
  useEffect(() => {
    void load()
  }, [load])

  const waiting = list?.unregistered ?? []
  const folder = waiting.includes(chosen) ? chosen : (waiting[0] ?? '')
  const preview = found?.folder === folder ? found.data : null

  useEffect(() => {
    let live = true
    if (folder) {
      api<SeatSet>('GET', `/admin/models/folders/${folder}`).then(
        (data) => {
          if (live) setFound({ folder, data })
        },
        (caught) => {
          if (live) fail(caught)
        },
      )
    }
    return () => {
      live = false
    }
  }, [folder, fail])

  /** Runs a change, shows what happened, then reloads. Resolves to true when it worked. */
  async function attempt(run: () => Promise<unknown>, done: string) {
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

  async function register(event: FormEvent) {
    event.preventDefault()
    const worked = await attempt(
      () => api('POST', '/admin/models', { name: name.trim(), folder }),
      'Model registered.',
    )
    if (worked) setName('')
  }

  async function rename(event: FormEvent) {
    event.preventDefault()
    const worked = await attempt(
      () => api('PATCH', `/admin/models/${renaming?.id}`, { name: newName.trim() }),
      'Model renamed.',
    )
    if (worked) setRenaming(null)
  }

  return (
    <section>
      <PageHeader title="Models" subtitle="Register a model before you create a room with it." />
      <Notices message={message} error={error} />

      <Panel title="Register a model">
        {list && waiting.length === 0 && (
          <p className="hint">
            There is nothing new to register. Add a folder with model.glb and seats.json to the
            model folder on the server, then open this page again.
          </p>
        )}
        {folder && (
          <form aria-label="Register a model" onSubmit={register}>
            <label>
              Model folder
              <select value={folder} onChange={(e) => setChosen(e.target.value)}>
                {waiting.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Model name
              <input value={name} onChange={(e) => setName(e.target.value)} required />
            </label>
            {preview && (
              <>
                <p>{preview.seats.length} seats found.</p>
                <SeatPreview key={folder} data={preview} />
              </>
            )}
            <div className="form-actions">
              <button type="submit" disabled={!name.trim()}>
                Register model
              </button>
            </div>
          </form>
        )}
      </Panel>

      {renaming && (
        <form className="inline-form" aria-label="Rename model" onSubmit={rename}>
          <label>
            {`New name for ${renaming.name}`}
            <input value={newName} onChange={(e) => setNewName(e.target.value)} required />
          </label>
          <div className="form-actions">
            <button type="submit" disabled={!newName.trim()}>
              Save name
            </button>
            <button type="button" className="secondary" onClick={() => setRenaming(null)}>
              Cancel
            </button>
          </div>
        </form>
      )}

      {list && list.registered.length > 0 && (
        <div className="table-wrap">
          <table aria-label="Models">
            <thead>
              <tr>
                <th>Model name</th>
                <th>Folder</th>
                <th>Seats</th>
                <th>Rooms</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {list.registered.map((model) => (
                <tr key={model.id}>
                  <td>{model.name}</td>
                  <td>{model.folder}</td>
                  <td>{model.seat_count ?? <small>Files cannot be read</small>}</td>
                  <td>{model.room_count}</td>
                  <td className="end">
                    <button
                      type="button"
                      className="secondary"
                      aria-label={`Rename ${model.name}`}
                      onClick={() => {
                        setRenaming(model)
                        setNewName(model.name)
                      }}
                    >
                      Rename
                    </button>{' '}
                    <button
                      type="button"
                      className="danger"
                      aria-label={`Remove ${model.name}`}
                      onClick={() => setToRemove(model)}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {toRemove && (
        <ConfirmDialog
          title={`Remove ${toRemove.name}?`}
          confirmLabel="Yes, remove"
          onCancel={() => setToRemove(null)}
          onConfirm={() => {
            const target = toRemove
            setToRemove(null)
            void attempt(() => api('DELETE', `/admin/models/${target.id}`), 'Model removed.')
          }}
        >
          <p>The files stay on the server. A model that a room uses cannot be removed.</p>
        </ConfirmDialog>
      )}
    </section>
  )
}
