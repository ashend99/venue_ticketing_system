import { useCallback, useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import { useAuth } from '../AuthContext'
import { formatDateTime } from '../format'
import { Notices, PageHeader } from '../ui'
import { useDisplaySettings } from '../useDisplaySettings'

interface Device {
  id: string
  name: string
  paired_at: string
  last_seen_at: string | null
  revoked_at: string | null
}

interface FoundTicket {
  id: string
  seat_key: string
  status: string
  event: string
  starts_at: string
  order_reference: string
  used_at: string | null
}

/** Scanners: pair and revoke devices, and let someone in by hand with a reason. */
export default function ScannersScreen() {
  const { modeFor } = useAuth()
  const { time_zone: zone } = useDisplaySettings()
  const canManage = modeFor('scanner.manage') === 'allowed'
  const canAdmit = modeFor('ticket.admit_manual') === 'allowed'
  const [devices, setDevices] = useState<Device[]>([])
  const [name, setName] = useState('')
  const [code, setCode] = useState<{ code: string; expires_at: string } | null>(null)
  const [query, setQuery] = useState('')
  const [found, setFound] = useState<FoundTicket[]>([])
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const load = useCallback(() => {
    if (!canManage) return
    api<Device[]>('GET', '/admin/scanners').then(setDevices, () =>
      setError('Could not load the scanners.'),
    )
  }, [canManage])

  useEffect(load, [load])

  const fail = (caught: unknown) =>
    setError(caught instanceof ApiError ? caught.message : 'Something went wrong.')

  async function makeCode() {
    setError('')
    try {
      setCode(await api('POST', '/admin/scanners', { name }))
      setName('')
    } catch (caught) {
      fail(caught)
    }
  }

  async function revoke(device: Device) {
    setError('')
    try {
      await api('POST', `/admin/scanners/${device.id}/revoke`)
      load()
    } catch (caught) {
      fail(caught)
    }
  }

  async function search() {
    setError('')
    try {
      setFound(await api<FoundTicket[]>('GET', `/admin/tickets?q=${encodeURIComponent(query)}`))
    } catch (caught) {
      fail(caught)
    }
  }

  async function admit(ticket: FoundTicket) {
    setError('')
    setMessage('')
    try {
      await api('POST', `/admin/tickets/${ticket.id}/admit`, { reason: reasons[ticket.id] ?? '' })
      setMessage(`Seat ${ticket.seat_key} admitted.`)
      await search()
    } catch (caught) {
      fail(caught)
    }
  }

  return (
    <section>
      <PageHeader
        title="Scanners"
        subtitle="Pair phones for scanning at the door, or admit a ticket by hand."
      />
      <Notices message={message} error={error} />

      {canManage && (
        <>
          <h2>Pair a scanner</h2>
          <p>
            Make a code, then open <code>/scan</code> on the phone and enter it. The code works once
            and runs out in 10 minutes.
          </p>
          <div className="toolbar-row">
            <label>
              Name of the scanner
              <input value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <button type="button" onClick={() => void makeCode()} disabled={!name.trim()}>
              Make a code
            </button>
          </div>
          {code && (
            <p role="status">
              Code: <strong>{code.code}</strong> (until {formatDateTime(code.expires_at, zone)})
            </p>
          )}
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Paired</th>
                <th>Last used</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {devices.map((d) => (
                <tr key={d.id}>
                  <td>{d.name}</td>
                  <td>{formatDateTime(d.paired_at, zone)}</td>
                  <td>{d.last_seen_at ? formatDateTime(d.last_seen_at, zone) : 'never'}</td>
                  <td>
                    {d.revoked_at ? (
                      'Revoked'
                    ) : (
                      <button type="button" onClick={() => void revoke(d)}>
                        Revoke {d.name}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {devices.length === 0 && <p>No scanners are paired.</p>}
        </>
      )}

      {canAdmit && (
        <>
          <h2>Admit by hand</h2>
          <div className="toolbar-row">
            <label>
              Find a ticket by name, email or order reference
              <input value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
            <button type="button" onClick={() => void search()} disabled={!query.trim()}>
              Find
            </button>
          </div>
          <ul className="rows">
            {found.map((t) => (
              <li key={t.id}>
                <span className="row-main">
                  Seat {t.seat_key} · {t.event} · {formatDateTime(t.starts_at, zone)} · order{' '}
                  {t.order_reference} ·{' '}
                  {t.status === 'used'
                    ? `used ${formatDateTime(t.used_at ?? '', zone)}`
                    : 'not used'}
                </span>
                {t.status === 'valid' && (
                  <div className="toolbar-row">
                    <label>
                      Reason for {t.seat_key}
                      <input
                        value={reasons[t.id] ?? ''}
                        onChange={(e) => setReasons({ ...reasons, [t.id]: e.target.value })}
                      />
                    </label>
                    <button type="button" onClick={() => void admit(t)}>
                      Admit seat {t.seat_key}
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}
