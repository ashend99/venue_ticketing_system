import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
})

const gala = {
  id: 'e1',
  name: 'Gala',
  description: '',
  image_url: '',
  sales_open_at: null,
  default_layout_id: null,
  tiers: [],
  section_prices: {},
  occurrences: [
    {
      id: 'o1',
      room: 'Hall',
      location: 'Main',
      layout_id: 'l1',
      starts_at: '2030-02-01T18:00:00Z',
      ends_at: '2030-02-01T20:00:00Z',
      public_sales_open_at: '2029-12-01T09:00:00Z',
      sale_status: 'on_sale',
      status: 'published',
    },
  ],
}

type Approval = { id: string; action: string; payload: Record<string, string> }

const open = async (mode: 'allowed' | 'needs_approval', approved: Approval[] = []) => {
  const calls = mockApi({
    'GET /auth/me': () => ({
      json: makeUser('owner', { 'event.manage': 'allowed', 'event.delete': mode }),
    }),
    'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
    'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
    'GET /admin/approvals?status=approved': () => ({ json: approved }),
    'GET /admin/approvals': () => ({ json: [] }),
    'POST /admin/approvals': () => ({ status: 201, json: {} }),
    'GET /admin/events': () => ({ json: [gala] }),
    'GET /admin/events?removed=1': () => ({
      json: [{ ...gala, id: 'e2', name: 'Old show', removed_at: '2030-01-01T10:00:00Z' }],
    }),
    'GET /admin/venues': () => ({ json: { levels: {}, locations: [] } }),
    'GET /admin/price-templates': () => ({ json: [] }),
    'GET /admin/events/e1/removal': () => ({
      json: { published: true, showings: 1, tickets: 2 },
    }),
    'POST /admin/events/e1/removal': () => ({ json: { occurrences: ['o1'] } }),
  })
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
  await screen.findByRole('table', { name: 'Events' })
  return calls
}

/** Picks what happens to the tickets, types the name and presses Delete event. */
async function choose(option: RegExp) {
  fireEvent.click(screen.getByRole('button', { name: 'Delete Gala' }))
  const dialog = within(screen.getByRole('dialog'))
  expect(await dialog.findByText(/2 tickets are sold for 1 upcoming showing/)).toBeInTheDocument()
  const go = dialog.getByRole('button', { name: 'Delete event' })
  expect(go).toBeDisabled()
  fireEvent.click(dialog.getByRole('radio', { name: option }))
  expect(go).toBeDisabled()
  fireEvent.change(dialog.getByLabelText(/Type the event name/), { target: { value: 'Gala' } })
  fireEvent.click(go)
}

const sent = (calls: { key: string; body?: unknown }[], key: string) =>
  calls.find((c) => c.key === key)?.body

describe('deleting a published event', () => {
  it('asks what happens to sold tickets and needs the name typed', async () => {
    const calls = await open('allowed')
    await choose(/Keep the tickets/)
    expect(await screen.findByRole('status')).toHaveTextContent('Deleted Gala.')
    expect(sent(calls, 'POST /admin/events/e1/removal')).toEqual({ tickets: 'keep' })
  })

  it("asks for the owner's approval first when the role needs it", async () => {
    const calls = await open('needs_approval')
    await choose(/Cancel, refund later/)
    expect(await screen.findByRole('alert')).toHaveTextContent("owner's approval")
    expect(sent(calls, 'POST /admin/approvals')).toMatchObject({
      action: 'event.delete',
      payload: { event_id: 'e1', tickets: 'cancel' },
    })
    expect(sent(calls, 'POST /admin/events/e1/removal')).toBeUndefined()
  })

  it('uses an approval given for this event and choice', async () => {
    const calls = await open('needs_approval', [
      { id: 'a1', action: 'event.delete', payload: { event_id: 'e1', tickets: 'refund' } },
    ])
    await choose(/Cancel and refund everyone/)
    await waitFor(() =>
      expect(sent(calls, 'POST /admin/events/e1/removal')).toEqual({
        tickets: 'refund',
        approval_id: 'a1',
      }),
    )
  })

  it('lists removed events on request', async () => {
    await open('allowed')
    fireEvent.click(screen.getByRole('button', { name: 'Show removed events' }))
    const table = await screen.findByRole('table', { name: 'Removed events' })
    expect(table).toHaveTextContent('Old show')
    fireEvent.click(screen.getByRole('button', { name: 'Hide removed events' }))
    expect(screen.queryByRole('table', { name: 'Removed events' })).not.toBeInTheDocument()
  })
})
