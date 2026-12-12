import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'

import { api, ApiError } from '../api'
import type { SetupState } from '../types'

/** The setup checklist, the organisation form and the go-live button. */
export default function SetupScreen() {
  const [state, setState] = useState<SetupState | null>(null)
  const [form, setForm] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const apply = useCallback((next: SetupState) => {
    setState(next)
    setForm({
      tenant_name: String(next.settings.tenant_name ?? ''),
      support_email: String(next.settings.support_email ?? ''),
      terms_text: String(next.settings.terms_text ?? ''),
      time_zone: String(next.settings.time_zone ?? ''),
      staff_hold_minutes: String(next.settings.staff_hold_minutes ?? '15'),
      staff_hold_max_seats: String(next.settings.staff_hold_max_seats ?? '50'),
      entry_opens_minutes: String(next.settings.entry_opens_minutes ?? '120'),
      daily_report_enabled: String(next.settings.daily_report_enabled ?? false),
      daily_report_hour: String(next.settings.daily_report_hour ?? '8'),
      daily_report_recipients: String(next.settings.daily_report_recipients ?? ''),
      ticket_paper_size: String(next.settings.ticket_paper_size ?? 'a4'),
    })
  }, [])
  const fail = (caught: unknown) =>
    setError(caught instanceof ApiError ? caught.message : 'Could not load setup.')

  useEffect(() => {
    api<SetupState>('GET', '/admin/setup').then(apply, fail)
  }, [apply])

  async function send(run: () => Promise<SetupState>, done: string) {
    setError('')
    setMessage('')
    try {
      apply(await run())
      setMessage(done)
    } catch (caught) {
      fail(caught)
    }
  }

  function save(event: FormEvent) {
    event.preventDefault()
    void send(() => api<SetupState>('PATCH', '/admin/setup', form), 'Saved.')
  }

  const field = (name: string, label: string, multiline = false) => (
    <label>
      {label}
      {multiline ? (
        <textarea
          value={form[name] ?? ''}
          onChange={(e) => setForm({ ...form, [name]: e.target.value })}
        />
      ) : (
        <input
          value={form[name] ?? ''}
          onChange={(e) => setForm({ ...form, [name]: e.target.value })}
        />
      )}
    </label>
  )

  return (
    <section>
      <h1>Setup</h1>
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
      {state && (
        <>
          <p>
            {state.live ? 'You are live.' : 'Until you go live, the website shows "coming soon".'}
          </p>
          <ul aria-label="Setup checklist">
            {state.items.map((item) => (
              <li key={item.key}>
                <strong>{item.done ? '✓' : '○'}</strong> {item.label}
                {item.required ? '' : ' (optional)'}
                {!item.available && ' — comes later'}
                <br />
                <small>{item.hint}</small>
              </li>
            ))}
          </ul>

          <form onSubmit={save}>
            <h2>Organisation</h2>
            {field('tenant_name', 'Name')}
            {field('support_email', 'Support email')}
            {field('time_zone', 'Time zone')}
            {field('terms_text', 'Terms and refund conditions', true)}
            {field('staff_hold_minutes', 'Minutes staff can hold seats')}
            {field('staff_hold_max_seats', 'Most seats a staff hold can have')}
            {field('entry_opens_minutes', 'Minutes before the start that entry opens')}
            <label>
              Daily report email
              <select
                value={form.daily_report_enabled ?? 'false'}
                onChange={(e) => setForm({ ...form, daily_report_enabled: e.target.value })}
              >
                <option value="false">Off</option>
                <option value="true">On</option>
              </select>
            </label>
            {field('daily_report_hour', 'Send after this hour (0 to 23)')}
            {field('daily_report_recipients', 'Send the daily report to', true)}
            <label>
              Printed ticket size
              <select
                value={form.ticket_paper_size ?? 'a4'}
                onChange={(e) => setForm({ ...form, ticket_paper_size: e.target.value })}
              >
                <option value="a4">A4</option>
                <option value="a5">A5</option>
                <option value="roll">Narrow roll</option>
              </select>
            </label>
            <button type="submit">Save</button>
          </form>

          {!state.live && (
            <button
              type="button"
              onClick={() =>
                void send(() => api<SetupState>('POST', '/admin/setup/go-live'), 'You are live.')
              }
            >
              Go live
            </button>
          )}
        </>
      )}
    </section>
  )
}
