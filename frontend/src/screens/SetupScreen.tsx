import { useCallback, useEffect, useState } from 'react'
import { Notices } from '../ui'
import type { FormEvent } from 'react'

import { api, ApiError } from '../api'
import { formatDateTime } from '../format'
import { useDisplaySettings } from '../useDisplaySettings'
import type { CancellationWindow, SetupState } from '../types'

/** Everything the form edits, in the types the server wants (numbers stay numbers). */
interface Form {
  tenant_name: string
  support_email: string
  time_zone: string
  currency_code: string
  currency_symbol: string
  symbol_position: string
  terms_text: string
  site_cancellation_enabled: boolean
  site_cancellation_rules: CancellationWindow[]
  staff_hold_minutes: string
  staff_hold_max_seats: string
  entry_opens_minutes: string
  daily_report_enabled: boolean
  daily_report_time: string
  daily_report_recipients: string
  ticket_paper_size: string
}

const text = (value: unknown, fallback = '') => (value == null ? fallback : String(value))

function toForm(settings: SetupState['settings']): Form {
  return {
    tenant_name: text(settings.tenant_name),
    support_email: text(settings.support_email),
    time_zone: text(settings.time_zone),
    currency_code: text(settings.currency_code, 'LKR'),
    currency_symbol: text(settings.currency_symbol, 'Rs.'),
    symbol_position: text(settings.symbol_position, 'before'),
    terms_text: text(settings.terms_text),
    site_cancellation_enabled: settings.site_cancellation_enabled === true,
    site_cancellation_rules: Array.isArray(settings.site_cancellation_rules)
      ? settings.site_cancellation_rules
      : [],
    staff_hold_minutes: text(settings.staff_hold_minutes, '15'),
    staff_hold_max_seats: text(settings.staff_hold_max_seats, '50'),
    entry_opens_minutes: text(settings.entry_opens_minutes, '120'),
    daily_report_enabled: settings.daily_report_enabled === true,
    // The server sends 08:00:00; the time box wants 08:00.
    daily_report_time: text(settings.daily_report_time, '08:00').slice(0, 5),
    // Stored one per line, shown and typed as a comma separated list.
    daily_report_recipients: text(settings.daily_report_recipients)
      .split(/[\s,]+/)
      .filter(Boolean)
      .join(', '),
    ticket_paper_size: text(settings.ticket_paper_size, 'a4'),
  }
}

/** The setup checklist, the organisation settings and the go-live button. */
export default function SetupScreen() {
  const { time_zone: zone } = useDisplaySettings()
  const [state, setState] = useState<SetupState | null>(null)
  const [form, setForm] = useState<Form | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const apply = useCallback((next: SetupState) => {
    setState(next)
    setForm(toForm(next.settings))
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
    if (form) void send(() => api<SetupState>('PATCH', '/admin/setup', form), 'Saved.')
  }

  if (!state || !form) {
    return (
      <section>
        <h1>Setup</h1>
        {error && <p role="alert">{error}</p>}
      </section>
    )
  }

  const set = <K extends keyof Form>(name: K, value: Form[K]) => setForm({ ...form, [name]: value })
  const options = state.options
  // A saved value that is not in the list (an older setting) stays selectable.
  const zones = options?.time_zones.includes(form.time_zone)
    ? options.time_zones
    : [form.time_zone, ...(options?.time_zones ?? [])]
  const currencies = options?.currencies ?? []

  function changeCurrency(code: string) {
    const known = currencies.find((c) => c.code === code)
    setForm({
      ...form!,
      currency_code: code,
      currency_symbol: known?.symbol ?? form!.currency_symbol,
    })
  }

  function changeWindow(index: number, change: Partial<CancellationWindow>) {
    set(
      'site_cancellation_rules',
      form!.site_cancellation_rules.map((w, i) => (i === index ? { ...w, ...change } : w)),
    )
  }

  const numberField = (name: keyof Form, label: string, min: number, max?: number) => (
    <label>
      {label}
      <input
        type="number"
        min={min}
        max={max}
        step={1}
        value={String(form[name])}
        onChange={(e) => set(name, e.target.value as never)}
      />
    </label>
  )

  return (
    <section>
      <h1>Setup</h1>
      <Notices message={message} error={error} />
      <p>{state.live ? 'You are live.' : 'Until you go live, the website shows "coming soon".'}</p>
      <ul aria-label="Setup checklist" className="checklist">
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
        <label>
          Name
          <input value={form.tenant_name} onChange={(e) => set('tenant_name', e.target.value)} />
        </label>
        <label>
          Support email
          <input
            type="email"
            value={form.support_email}
            onChange={(e) => set('support_email', e.target.value)}
          />
        </label>
        <label>
          Time zone
          <select value={form.time_zone} onChange={(e) => set('time_zone', e.target.value)}>
            {zones.map((zone) => (
              <option key={zone} value={zone}>
                {zone}
              </option>
            ))}
          </select>
        </label>
        <label>
          Currency
          <select value={form.currency_code} onChange={(e) => changeCurrency(e.target.value)}>
            {currencies.map((c) => (
              <option key={c.code} value={c.code}>
                {c.code} ({c.symbol})
              </option>
            ))}
          </select>
        </label>
        <label>
          Currency symbol
          <input
            value={form.currency_symbol}
            onChange={(e) => set('currency_symbol', e.target.value)}
          />
        </label>
        <label>
          Symbol position
          <select
            value={form.symbol_position}
            onChange={(e) => set('symbol_position', e.target.value)}
          >
            <option value="before">Before the number</option>
            <option value="after">After the number</option>
          </select>
        </label>

        <h2>Terms and cancelling</h2>
        <p>
          Buyers see these words before they pay and must tick that they accept them. Changing the
          words starts a new terms version. The words do not refund anything by themselves: refunds
          follow the cancellation windows below.
        </p>
        <label>
          Terms and refund conditions
          <textarea value={form.terms_text} onChange={(e) => set('terms_text', e.target.value)} />
        </label>
        {state.terms_history && state.terms_history.length > 0 && (
          <details>
            <summary>
              Earlier versions of the terms ({state.terms_history.length} saved, buyers' orders keep
              the version they accepted)
            </summary>
            <ul aria-label="Terms versions">
              {state.terms_history.map((t) => (
                <li key={t.version}>
                  <strong>Version {t.version}</strong>, saved {formatDateTime(t.saved_at, zone)}
                  <pre className="terms">{t.text || '(empty)'}</pre>
                </li>
              ))}
            </ul>
          </details>
        )}
        <label>
          <input
            type="checkbox"
            checked={form.site_cancellation_enabled}
            onChange={(e) => set('site_cancellation_enabled', e.target.checked)}
          />
          Let buyers cancel online
        </label>
        {form.site_cancellation_enabled && (
          <fieldset>
            <legend>Cancellation windows</legend>
            <p>
              Each window gives a refund percentage when a buyer cancels at least that many hours
              before the start. After the last window, buyers cannot cancel online.
            </p>
            {form.site_cancellation_rules.map((w, index) => (
              <div key={index}>
                <label>
                  Hours before the start
                  <input
                    type="number"
                    min={1}
                    value={w.hours_before}
                    onChange={(e) => changeWindow(index, { hours_before: Number(e.target.value) })}
                  />
                </label>
                <label>
                  Refund percent
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={w.percent}
                    onChange={(e) => changeWindow(index, { percent: Number(e.target.value) })}
                  />
                </label>
                <button
                  type="button"
                  onClick={() =>
                    set(
                      'site_cancellation_rules',
                      form.site_cancellation_rules.filter((_, i) => i !== index),
                    )
                  }
                >
                  Remove window {index + 1}
                </button>
              </div>
            ))}
            <button
              type="button"
              onClick={() =>
                set('site_cancellation_rules', [
                  ...form.site_cancellation_rules,
                  { hours_before: 24, percent: 100 },
                ])
              }
            >
              Add window
            </button>
          </fieldset>
        )}

        <h2>Staff and entry</h2>
        {numberField('staff_hold_minutes', 'Minutes staff can hold seats', 1)}
        {numberField('staff_hold_max_seats', 'Most seats a staff hold can have', 1)}
        {numberField('entry_opens_minutes', 'Minutes before the start that entry opens', 0)}
        <label>
          Printed ticket size
          <select
            value={form.ticket_paper_size}
            onChange={(e) => set('ticket_paper_size', e.target.value)}
          >
            <option value="a4">A4</option>
            <option value="a5">A5</option>
            <option value="roll">Narrow roll</option>
          </select>
        </label>

        <h2>Daily report email</h2>
        <p>
          Each day, after the time below in your time zone, an email with the previous day’s sales,
          refunds and how full the next showings are goes to the addresses you list.
        </p>
        <label>
          <input
            type="checkbox"
            checked={form.daily_report_enabled}
            onChange={(e) => set('daily_report_enabled', e.target.checked)}
          />
          Send the daily report
        </label>
        <label>
          Send after this time
          <input
            type="time"
            required
            value={form.daily_report_time}
            onChange={(e) => set('daily_report_time', e.target.value)}
          />
        </label>
        <label>
          Send the daily report to
          <input
            type="text"
            placeholder="owner@example.com, manager@example.com"
            value={form.daily_report_recipients}
            onChange={(e) => set('daily_report_recipients', e.target.value)}
          />
        </label>
        <small>Separate addresses with commas.</small>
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
    </section>
  )
}
