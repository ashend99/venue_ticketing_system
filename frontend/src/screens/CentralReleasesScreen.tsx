import { useCallback, useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import { useAuth } from '../AuthContext'
import type { CentralRelease } from '../types'

/** Central admin: platform releases and where each one stands on every tenant. */
export default function CentralReleasesScreen() {
  const { modeFor } = useAuth()
  const canManage = modeFor('central.manage') === 'allowed'
  const [releases, setReleases] = useState<CentralRelease[]>([])
  const [form, setForm] = useState({ version: '', notes: '' })
  const [error, setError] = useState('')

  const load = useCallback(() => {
    api<CentralRelease[]>('GET', '/admin/central/releases').then(setReleases, () =>
      setError('Could not load releases.'),
    )
  }, [])

  useEffect(load, [load])

  async function run(action: () => Promise<unknown>) {
    setError('')
    try {
      await action()
      load()
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Something went wrong.')
    }
  }

  return (
    <section>
      <h1>Releases</h1>
      {error && <p role="alert">{error}</p>}
      {releases.map((r) => (
        <article key={r.id}>
          <h2>{r.version}</h2>
          {r.notes && <p>{r.notes}</p>}
          <ul>
            {r.rollouts.map((o) => (
              <li key={o.id}>
                {o.tenant}: {o.status} <small>(running {o.tenant_version || 'unknown'})</small>
                {canManage && o.status === 'pending' && (
                  <button
                    type="button"
                    onClick={() =>
                      void run(() => api('POST', `/admin/central/rollouts/${o.id}/approve`))
                    }
                  >
                    Approve {r.version} for {o.tenant}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </article>
      ))}
      {releases.length === 0 && <p>No releases yet.</p>}
      {canManage && (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void run(async () => {
              await api('POST', '/admin/central/releases', form)
              setForm({ version: '', notes: '' })
            })
          }}
        >
          <h2>Add a release</h2>
          <label>
            Version
            <input
              value={form.version}
              onChange={(e) => setForm({ ...form, version: e.target.value })}
            />
          </label>
          <label>
            Notes
            <textarea
              value={form.notes}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
            />
          </label>
          <button type="submit">Add release</button>
        </form>
      )}
    </section>
  )
}
