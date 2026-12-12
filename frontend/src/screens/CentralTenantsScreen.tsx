import { useCallback, useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import { useAuth } from '../AuthContext'
import { formatDateTime } from '../format'
import type { CentralPackage, CentralTenant } from '../types'
import { useDisplaySettings } from '../useDisplaySettings'

const STATE_LABEL: Record<CentralTenant['state'], string> = {
  waiting: 'Waiting for first heartbeat',
  healthy: 'Healthy',
  degraded: 'Unwell',
  late: 'Late',
  silent: 'Silent',
}

/** Central admin: every tenant with live health, feature switches and a form to add one. */
export default function CentralTenantsScreen() {
  const { modeFor } = useAuth()
  const { time_zone: zone } = useDisplaySettings()
  const canManage = modeFor('central.manage') === 'allowed'
  const [tenants, setTenants] = useState<CentralTenant[]>([])
  const [packages, setPackages] = useState<CentralPackage[]>([])
  const [features, setFeatures] = useState<string[]>([])
  const [form, setForm] = useState({ name: '', slug: '', domain: '', region: '', package_id: '' })
  const [secret, setSecret] = useState('')
  const [error, setError] = useState('')

  const load = useCallback(() => {
    api<CentralTenant[]>('GET', '/admin/central/tenants').then(setTenants, () =>
      setError('Could not load tenants.'),
    )
    api<{ packages: CentralPackage[]; features: string[] }>('GET', '/admin/central/packages').then(
      (data) => {
        setPackages(data.packages)
        setFeatures(data.features)
      },
      () => undefined,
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

  async function addTenant() {
    setError('')
    try {
      const made = await api<CentralTenant & { secret: string }>('POST', '/admin/central/tenants', {
        ...form,
        package_id: form.package_id || null,
      })
      setSecret(made.secret)
      setForm({ name: '', slug: '', domain: '', region: '', package_id: '' })
      load()
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Something went wrong.')
    }
  }

  return (
    <section>
      <h1>Tenants</h1>
      {error && <p role="alert">{error}</p>}
      {secret && (
        <p role="status">
          Shared secret for the new tenant (shown once; put it in its settings):{' '}
          <code>{secret}</code>
        </p>
      )}
      <table>
        <thead>
          <tr>
            <th>Tenant</th>
            <th>Health</th>
            <th>Version</th>
            <th>Last heartbeat</th>
            <th>Orders paid</th>
            <th>Tickets scanned</th>
            <th>Package</th>
            <th>Features</th>
          </tr>
        </thead>
        <tbody>
          {tenants.map((t) => (
            <tr key={t.id}>
              <td>
                {t.name} <small>({t.slug})</small>
                {t.status === 'suspended' && <small> · suspended</small>}
              </td>
              <td>{STATE_LABEL[t.state]}</td>
              <td>{t.version || '–'}</td>
              <td>{t.last_heartbeat_at ? formatDateTime(t.last_heartbeat_at, zone) : '–'}</td>
              <td>{t.orders_paid}</td>
              <td>{t.tickets_scanned}</td>
              <td>
                {canManage ? (
                  <select
                    aria-label={`Package for ${t.name}`}
                    value={t.package_id ?? ''}
                    onChange={(e) =>
                      void run(() =>
                        api('PATCH', `/admin/central/tenants/${t.id}`, {
                          package_id: e.target.value || null,
                        }),
                      )
                    }
                  >
                    <option value="">Everything</option>
                    {packages.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                ) : (
                  (t.package ?? 'Everything')
                )}
              </td>
              <td>
                {features.map((f) => (
                  <label key={f}>
                    <input
                      type="checkbox"
                      disabled={!canManage}
                      checked={t.features.includes(f)}
                      aria-label={`${f} for ${t.name}`}
                      onChange={(e) =>
                        void run(() =>
                          api('PATCH', `/admin/central/tenants/${t.id}`, {
                            feature: f,
                            enabled: e.target.checked,
                          }),
                        )
                      }
                    />
                    {f}
                  </label>
                ))}
                {canManage && (
                  <button
                    type="button"
                    onClick={() =>
                      void run(() =>
                        api('PATCH', `/admin/central/tenants/${t.id}`, {
                          status: t.status === 'active' ? 'suspended' : 'active',
                        }),
                      )
                    }
                  >
                    {t.status === 'active' ? `Suspend ${t.name}` : `Resume ${t.name}`}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {tenants.length === 0 && <p>No tenants yet.</p>}

      {canManage && (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void addTenant()
          }}
        >
          <h2>Add a tenant</h2>
          <label>
            Name
            <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </label>
          <label>
            Tenant ID
            <input value={form.slug} onChange={(e) => setForm({ ...form, slug: e.target.value })} />
          </label>
          <label>
            Domain
            <input
              value={form.domain}
              onChange={(e) => setForm({ ...form, domain: e.target.value })}
            />
          </label>
          <label>
            Region
            <input
              value={form.region}
              onChange={(e) => setForm({ ...form, region: e.target.value })}
            />
          </label>
          <label>
            Starting package
            <select
              value={form.package_id}
              onChange={(e) => setForm({ ...form, package_id: e.target.value })}
            >
              <option value="">Everything</option>
              {packages.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <button type="submit">Add tenant</button>
        </form>
      )}
    </section>
  )
}
