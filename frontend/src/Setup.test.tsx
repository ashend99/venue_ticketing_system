import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
  window.history.pushState({}, '', '/')
})

const OWNER = makeUser('owner', { 'settings.manage': 'allowed' })

const state = (settings: Record<string, unknown> = {}) => ({
  live: false,
  items: [
    {
      key: 'organisation',
      label: 'Organisation',
      required: true,
      done: false,
      available: true,
      hint: '',
    },
  ],
  settings: {
    tenant_name: 'Riverside',
    support_email: 'help@example.com',
    terms_text: 'No refunds after entry.',
    time_zone: 'Asia/Colombo',
    currency_code: 'LKR',
    currency_symbol: 'Rs.',
    symbol_position: 'before',
    staff_hold_minutes: 15,
    staff_hold_max_seats: 50,
    entry_opens_minutes: 120,
    daily_report_enabled: false,
    daily_report_time: '08:00:00',
    daily_report_recipients: '',
    ticket_paper_size: 'a4',
    site_cancellation_enabled: false,
    site_cancellation_rules: [],
    ...settings,
  },
  options: {
    time_zones: ['UTC', 'Asia/Colombo', 'Asia/Kolkata'],
    currencies: [
      { code: 'LKR', symbol: 'Rs.' },
      { code: 'USD', symbol: '$' },
    ],
  },
})

const base = {
  'GET /auth/me': () => ({ json: OWNER }),
  'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
  'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
}

async function openSetup() {
  fireEvent.click(await screen.findByRole('button', { name: 'Setup' }))
  await screen.findByRole('heading', { name: 'Organisation' })
}

describe('setup form', () => {
  it('offers the time zone and currency as drop-down menus', async () => {
    const calls = mockApi({
      ...base,
      'GET /admin/setup': () => ({ json: state() }),
      'PATCH /admin/setup': () => ({
        json: state({ time_zone: 'Asia/Kolkata', currency_code: 'USD' }),
      }),
    })
    render(<App />)
    await openSetup()
    const zone = screen.getByLabelText('Time zone') as HTMLSelectElement
    expect(zone.tagName).toBe('SELECT')
    expect(
      within(zone)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['UTC', 'Asia/Colombo', 'Asia/Kolkata'])
    expect(zone.value).toBe('Asia/Colombo')
    fireEvent.change(zone, { target: { value: 'Asia/Kolkata' } })
    // Choosing a currency fills in its usual symbol, which can still be edited.
    fireEvent.change(screen.getByLabelText('Currency'), { target: { value: 'USD' } })
    expect(screen.getByLabelText('Currency symbol')).toHaveValue('$')
    fireEvent.change(screen.getByLabelText('Currency symbol'), { target: { value: 'US$' } })
    fireEvent.change(screen.getByLabelText('Symbol position'), { target: { value: 'after' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.')
    expect(calls.find((c) => c.key === 'PATCH /admin/setup')?.body).toMatchObject({
      time_zone: 'Asia/Kolkata',
      currency_code: 'USD',
      currency_symbol: 'US$',
      symbol_position: 'after',
    })
  })

  it('keeps an older saved time zone selectable when it is not in the list', async () => {
    mockApi({ ...base, 'GET /admin/setup': () => ({ json: state({ time_zone: 'Mars/Base' }) }) })
    render(<App />)
    await openSetup()
    expect(screen.getByLabelText('Time zone')).toHaveValue('Mars/Base')
  })

  it('sends on and off as real true and false and numbers as text the server can read', async () => {
    const calls = mockApi({
      ...base,
      'GET /admin/setup': () => ({ json: state() }),
      'PATCH /admin/setup': () => ({ json: state({ daily_report_enabled: true }) }),
    })
    render(<App />)
    await openSetup()
    fireEvent.click(screen.getByLabelText('Send the daily report'))
    fireEvent.change(screen.getByLabelText('Send after this time'), {
      target: { value: '07:30' },
    })
    fireEvent.change(screen.getByLabelText('Send the daily report to'), {
      target: { value: 'a@example.com, b@example.com' },
    })
    fireEvent.change(screen.getByLabelText('Minutes staff can hold seats'), {
      target: { value: '20' },
    })
    fireEvent.change(screen.getByLabelText('Most seats a staff hold can have'), {
      target: { value: '30' },
    })
    fireEvent.change(screen.getByLabelText('Minutes before the start that entry opens'), {
      target: { value: '60' },
    })
    fireEvent.change(screen.getByLabelText('Printed ticket size'), { target: { value: 'roll' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByRole('status')
    expect(calls.find((c) => c.key === 'PATCH /admin/setup')?.body).toMatchObject({
      daily_report_enabled: true,
      daily_report_time: '07:30',
      daily_report_recipients: 'a@example.com, b@example.com',
      staff_hold_minutes: '20',
      staff_hold_max_seats: '30',
      entry_opens_minutes: '60',
      ticket_paper_size: 'roll',
    })
  })

  it('explains the daily report and shows the server message when a save is refused', async () => {
    mockApi({
      ...base,
      'GET /admin/setup': () => ({ json: state() }),
      'PATCH /admin/setup': () => ({
        status: 400,
        json: { detail: 'Daily report recipients: oops is not a valid email address.' },
      }),
    })
    render(<App />)
    await openSetup()
    expect(screen.getByText(/previous day’s sales/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('oops is not a valid email address')
  })

  it('edits the terms and the cancellation windows', async () => {
    const calls = mockApi({
      ...base,
      'GET /admin/setup': () => ({ json: state() }),
      'PATCH /admin/setup': () => ({ json: state() }),
    })
    render(<App />)
    await openSetup()
    expect(screen.queryByText('Cancellation windows')).toBeNull()
    fireEvent.change(screen.getByLabelText('Terms and refund conditions'), {
      target: { value: 'New words.' },
    })
    fireEvent.click(screen.getByLabelText('Let buyers cancel online'))
    fireEvent.click(screen.getByRole('button', { name: 'Add window' }))
    fireEvent.change(screen.getByLabelText('Hours before the start'), { target: { value: '72' } })
    fireEvent.change(screen.getByLabelText('Refund percent'), { target: { value: '50' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add window' }))
    expect(screen.getAllByLabelText('Hours before the start')).toHaveLength(2)
    fireEvent.click(screen.getByRole('button', { name: 'Remove window 2' }))
    expect(screen.getAllByLabelText('Hours before the start')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByRole('status')
    expect(calls.find((c) => c.key === 'PATCH /admin/setup')?.body).toMatchObject({
      terms_text: 'New words.',
      site_cancellation_enabled: true,
      site_cancellation_rules: [{ hours_before: 72, percent: 50 }],
    })
  })

  it('shows saved cancellation windows and says when setup cannot load', async () => {
    mockApi({
      ...base,
      'GET /admin/setup': () => ({
        json: state({
          site_cancellation_enabled: true,
          site_cancellation_rules: [{ hours_before: 48, percent: 100 }],
        }),
      }),
    })
    render(<App />)
    await openSetup()
    expect(screen.getByLabelText('Hours before the start')).toHaveValue(48)
  })

  it('shows an error when setup cannot load', async () => {
    mockApi({ ...base, 'GET /admin/setup': () => ({ status: 500, json: {} }) })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Setup' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })
})

describe('setup screen details', () => {
  it('shows no bullets on the checklist, a time box, and every saved terms version', async () => {
    mockApi({
      ...base,
      'GET /admin/setup': () => ({
        json: {
          ...state({ daily_report_recipients: 'a@example.com\nb@example.com' }),
          terms_history: [
            { version: '2', text: 'Newer words.', saved_at: '2030-01-02T10:00:00Z' },
            { version: '1', text: 'Older words.', saved_at: '2030-01-01T10:00:00Z' },
          ],
        },
      }),
    })
    render(<App />)
    await openSetup()
    expect(screen.getByRole('list', { name: 'Setup checklist' })).toHaveClass('checklist')
    expect(screen.getByLabelText('Send after this time')).toHaveValue('08:00')
    // Saved one per line, but shown as a comma separated list.
    expect(screen.getByLabelText('Send the daily report to')).toHaveValue(
      'a@example.com, b@example.com',
    )
    const versions = within(screen.getByRole('list', { name: 'Terms versions' }))
    expect(versions.getByText('Newer words.')).toBeInTheDocument()
    expect(versions.getByText('Older words.')).toBeInTheDocument()
  })
})
