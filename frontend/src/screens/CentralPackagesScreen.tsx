import { useCallback, useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import { useAuth } from '../AuthContext'
import type { CentralPackage } from '../types'

/** Central admin: the packages (named sets of features) a tenant can be given. */
export default function CentralPackagesScreen() {
  const { modeFor } = useAuth()
  const canManage = modeFor('central.manage') === 'allowed'
  const [packages, setPackages] = useState<CentralPackage[]>([])
  const [features, setFeatures] = useState<string[]>([])
  const [name, setName] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const [error, setError] = useState('')

  const load = useCallback(() => {
    api<{ packages: CentralPackage[]; features: string[] }>('GET', '/admin/central/packages').then(
      (data) => {
        setPackages(data.packages)
        setFeatures(data.features)
      },
      () => setError('Could not load packages.'),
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

  const toggle = (list: string[], feature: string, on: boolean) =>
    on ? [...list, feature] : list.filter((f) => f !== feature)

  return (
    <section>
      <h1>Packages</h1>
      {error && <p role="alert">{error}</p>}
      <ul>
        {packages.map((p) => (
          <li key={p.id}>
            <strong>{p.name}</strong>
            {features.map((f) => (
              <label key={f}>
                <input
                  type="checkbox"
                  disabled={!canManage}
                  checked={p.features.includes(f)}
                  aria-label={`${f} in ${p.name}`}
                  onChange={(e) =>
                    void run(() =>
                      api('PUT', `/admin/central/packages/${p.id}`, {
                        name: p.name,
                        description: p.description,
                        features: toggle(p.features, f, e.target.checked),
                      }),
                    )
                  }
                />
                {f}
              </label>
            ))}
          </li>
        ))}
      </ul>
      {packages.length === 0 && <p>No packages yet. Tenants without one have every feature.</p>}
      {canManage && (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void run(async () => {
              await api('POST', '/admin/central/packages', { name, features: chosen })
              setName('')
              setChosen([])
            })
          }}
        >
          <h2>Add a package</h2>
          <label>
            Package name
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          {features.map((f) => (
            <label key={f}>
              <input
                type="checkbox"
                checked={chosen.includes(f)}
                onChange={(e) => setChosen(toggle(chosen, f, e.target.checked))}
              />
              {f}
            </label>
          ))}
          <button type="submit">Add package</button>
        </form>
      )}
    </section>
  )
}
