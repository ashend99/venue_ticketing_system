import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'
import type { Mode } from './types'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
})

function occurrence(extra: Record<string, unknown> = {}) {
  return {
    id: 'o1',
    room: 'Hall',
    location: 'Main',
    layout_id: 'l1',
    starts_at: '2030-02-01T18:00:00Z',
    ends_at: '2030-02-01T20:00:00Z',
    public_sales_open_at: '2029-12-01T09:00:00Z',
    sale_status: 'on_sale',
    status: 'published',
    problems: [],
    clashes: [],
    ...extra,
  }
}

function eventWith(occurrences: unknown[]) {
  return {
    id: 'e1',
    name: 'Gala',
    description: '',
    image_url: '',
    sales_open_at: null,
    default_layout_id: 'l1',
    tiers: [],
    section_prices: {},
    occurrences,
  }
}

function setup(
  permissions: Record<string, Mode>,
  items: unknown[],
  routes: Record<string, () => { status?: number; json?: unknown }> = {},
) {
  const user = makeUser('manager', { 'event.manage': 'allowed', ...permissions })
  return mockApi({
    'GET /auth/me': () => ({ json: user }),
    'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
    'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
    'GET /admin/events': () => ({ json: [eventWith(items)] }),
    ...routes,
  })
}

async function openEvent() {
  fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Gala' }))
}

describe('cancelling a date', () => {
  it('cancels after the user confirms, and says what happens next', async () => {
    const calls = setup({ 'occurrence.cancel': 'allowed' }, [occurrence()], {
      'POST /admin/occurrences/o1/cancel': () => ({
        json: { occurrence_id: 'o1', status: 'cancelled', total: 2, remaining: 2 },
      }),
    })
    render(<App />)
    await openEvent()
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel this date' }))
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'storm' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm: cancel this date' }))
    expect(await screen.findByText(/Its orders are being cancelled/)).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/occurrences/o1/cancel')?.body).toMatchObject({
      reason: 'storm',
    })
  })

  it('closes the cancel box when the button is pressed again', async () => {
    setup({ 'occurrence.cancel': 'allowed' }, [occurrence()])
    render(<App />)
    await openEvent()
    const button = await screen.findByRole('button', { name: 'Cancel this date' })
    fireEvent.click(button)
    expect(screen.getByRole('group', { name: 'Cancel this date' })).toBeInTheDocument()
    fireEvent.click(button)
    expect(screen.queryByRole('group', { name: 'Cancel this date' })).not.toBeInTheDocument()
  })

  it('asks a manager for approval when the role needs it', async () => {
    const calls = setup({ 'occurrence.cancel': 'needs_approval' }, [occurrence()], {
      'GET /admin/approvals?status=approved': () => ({ json: [] }),
      'POST /admin/approvals': () => ({ status: 201, json: { id: 'a1' } }),
    })
    render(<App />)
    await openEvent()
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel this date' }))
    fireEvent.click(screen.getByRole('button', { name: 'Confirm: cancel this date' }))
    expect(await screen.findByText(/We asked for it/)).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/approvals')?.body).toMatchObject({
      action: 'occurrence.cancel',
    })
  })

  it('hides cancelling from a role that may not', async () => {
    setup({}, [occurrence()])
    render(<App />)
    await openEvent()
    await screen.findByText(/On sale/)
    expect(screen.queryByRole('button', { name: 'Cancel this date' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Postpone' })).not.toBeInTheDocument()
  })

  it('shows progress after cancelling and refunds everyone as its own step', async () => {
    const calls = setup(
      { 'occurrence.cancel': 'allowed', 'refund.create': 'allowed' },
      [occurrence({ status: 'cancelled', sale_status: 'cancelled' })],
      {
        'GET /admin/occurrences/o1/progress': () => ({
          json: { occurrence_id: 'o1', status: 'cancelled', total: 3, remaining: 1 },
        }),
        'POST /admin/occurrences/o1/refunds': () => ({ json: { refunds: 2 } }),
      },
    )
    render(<App />)
    await openEvent()
    expect(await screen.findByText('Orders cancelled: 2 of 3.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Refund everyone' }))
    expect(await screen.findByText('2 refund(s) started.')).toBeInTheDocument()
    expect(calls.some((c) => c.key === 'POST /admin/occurrences/o1/refunds')).toBe(true)
  })

  it('does not offer refunds to a role that may never refund', async () => {
    setup({}, [occurrence({ status: 'cancelled', sale_status: 'cancelled' })], {
      'GET /admin/occurrences/o1/progress': () => ({ status: 500, json: {} }),
    })
    render(<App />)
    await openEvent()
    await screen.findByText(/Cancelled/)
    expect(screen.queryByRole('button', { name: 'Refund everyone' })).not.toBeInTheDocument()
  })
})

describe('postponing a date', () => {
  it('announces a postponement with the date still to be announced', async () => {
    const calls = setup({ 'occurrence.postpone': 'allowed' }, [occurrence()], {
      'POST /admin/occurrences/o1/postpone': () => ({ status: 201, json: {} }),
    })
    render(<App />)
    await openEvent()
    fireEvent.click(await screen.findByRole('button', { name: 'Postpone' }))
    fireEvent.change(screen.getByLabelText('Message to buyers (optional)'), {
      target: { value: 'Sorry' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Announce postponement' }))
    expect(await screen.findByText('Postponed. Buyers are being emailed.')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/occurrences/o1/postpone')?.body).toMatchObject({
      option: 'keep',
      new_starts_at: null,
      new_ends_at: null,
      refund_until: null,
      message: 'Sorry',
    })
  })

  it('sends a known date and a refund offer', async () => {
    const calls = setup({ 'occurrence.postpone': 'allowed' }, [occurrence()], {
      'POST /admin/occurrences/o1/postpone': () => ({ status: 201, json: {} }),
    })
    render(<App />)
    await openEvent()
    fireEvent.click(await screen.findByRole('button', { name: 'Postpone' }))
    fireEvent.change(screen.getByLabelText('What happens to the tickets'), {
      target: { value: 'keep_refund' },
    })
    fireEvent.click(screen.getByLabelText('The new date is already known'))
    fireEvent.change(screen.getByLabelText('New start'), { target: { value: '2030-03-01T18:00' } })
    fireEvent.change(screen.getByLabelText('New end'), { target: { value: '2030-03-01T20:00' } })
    fireEvent.change(screen.getByLabelText('Refunds can be asked for until'), {
      target: { value: '2030-02-20T18:00' },
    })
    fireEvent.change(screen.getByLabelText('Share refunded (%)'), { target: { value: '80' } })
    fireEvent.click(screen.getByRole('button', { name: 'Announce postponement' }))
    await waitFor(() =>
      expect(
        calls.find((c) => c.key === 'POST /admin/occurrences/o1/postpone')?.body,
      ).toMatchObject({ option: 'keep_refund', refund_percent: 80 }),
    )
    const body = calls.find((c) => c.key === 'POST /admin/occurrences/o1/postpone')?.body as {
      new_starts_at: string
      refund_until: string
    }
    expect(body.new_starts_at).toMatch(/^2030-03-01/)
    expect(body.refund_until).toMatch(/^2030-02-20/)
  })

  it('offers start over and falls back to 100% when the percentage is blank', async () => {
    const calls = setup({ 'occurrence.postpone': 'allowed' }, [occurrence()], {
      'POST /admin/occurrences/o1/postpone': () => ({ status: 201, json: {} }),
    })
    render(<App />)
    await openEvent()
    fireEvent.click(await screen.findByRole('button', { name: 'Postpone' }))
    fireEvent.change(screen.getByLabelText('What happens to the tickets'), {
      target: { value: 'start_over' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Announce postponement' }))
    await waitFor(() =>
      expect(
        calls.find((c) => c.key === 'POST /admin/occurrences/o1/postpone')?.body,
      ).toMatchObject({ option: 'start_over', refund_percent: 100 }),
    )
  })

  it('shows the server message when the new date clashes', async () => {
    setup({ 'occurrence.postpone': 'allowed' }, [occurrence()], {
      'POST /admin/occurrences/o1/postpone': () => ({
        status: 409,
        json: { code: 'room_busy', detail: 'The room is already in use at that time.' },
      }),
    })
    render(<App />)
    await openEvent()
    fireEvent.click(await screen.findByRole('button', { name: 'Postpone' }))
    fireEvent.click(screen.getByRole('button', { name: 'Announce postponement' }))
    expect(await screen.findByText('The room is already in use at that time.')).toBeInTheDocument()
  })

  it('sets the new date of a postponed showing and shows the call list', async () => {
    const calls = setup(
      { 'occurrence.postpone': 'allowed' },
      [occurrence({ status: 'postponed', sale_status: 'postponed' })],
      {
        'GET /admin/occurrences/o1/postponement': () => ({
          json: {
            plan: { option: 'keep', new_starts_at: null },
            emails_sent: 4,
            emails_waiting: 1,
            call_list: [
              { order_id: 'x1', reference: 'ABCD2345', email: 'a@b.co', name: 'Bo' },
              { order_id: 'x2', reference: 'EFGH6789', email: 'c@d.co', name: '' },
            ],
          },
        }),
        'POST /admin/occurrences/o1/new-date': () => ({ json: {} }),
      },
    )
    render(<App />)
    await openEvent()
    expect(await screen.findByText(/has no new date yet/)).toBeInTheDocument()
    expect(screen.getByText(/Emails sent: 4, waiting: 1/)).toBeInTheDocument()
    expect(screen.getByText('ABCD2345: a@b.co (Bo)')).toBeInTheDocument()
    expect(screen.getByText('EFGH6789: c@d.co')).toBeInTheDocument()
    const button = screen.getByRole('button', { name: 'Set new date' })
    expect(button).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Set the new start'), {
      target: { value: '2030-04-01T18:00' },
    })
    fireEvent.change(screen.getByLabelText('Set the new end'), {
      target: { value: '2030-04-01T20:00' },
    })
    fireEvent.click(button)
    expect(await screen.findByText(/New date set. Sales resume/)).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/occurrences/o1/new-date')?.body).toMatchObject({
      new_starts_at: expect.stringMatching(/^2030-04-01/),
    })
  })

  it('copes with a postponed showing whose details cannot be loaded', async () => {
    setup(
      { 'occurrence.postpone': 'allowed' },
      [occurrence({ status: 'postponed', sale_status: 'postponed' })],
      { 'GET /admin/occurrences/o1/postponement': () => ({ status: 500, json: {} }) },
    )
    render(<App />)
    await openEvent()
    expect(await screen.findByText(/This date is postponed/)).toBeInTheDocument()
  })
})

describe('refunds that need attention', () => {
  const row = {
    id: 'r1',
    order_id: 'o1',
    reference: 'ABCD2345',
    route: 'staff',
    status: 'needs_staff',
    amount_minor: 5000,
    amount_display: 'Rs. 50.00',
    reason: '',
    last_error: 'Refund failed.',
    manual_reference: '',
  }

  function approvals(routes: Record<string, () => { status?: number; json?: unknown }>) {
    const user = makeUser('owner', { 'refund.create': 'allowed' })
    return mockApi({
      'GET /auth/me': () => ({ json: user }),
      'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
      'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
      'GET /admin/approvals': () => ({ json: [] }),
      ...routes,
    })
  }

  async function openApprovals() {
    fireEvent.click(await screen.findByRole('button', { name: 'Approvals' }))
  }

  it('lists stuck refunds, tries again and marks one done by hand', async () => {
    let stuck = [row, { ...row, id: 'r2', reference: 'EFGH6789' }]
    const calls = approvals({
      'GET /admin/refunds': () => ({ json: stuck }),
      'POST /admin/refunds/r1/retry': () => {
        stuck = stuck.filter((r) => r.id !== 'r1')
        return { json: {} }
      },
      'POST /admin/refunds/r2/mark-done': () => {
        stuck = []
        return { json: {} }
      },
    })
    render(<App />)
    await openApprovals()
    expect(await screen.findByText(/Order ABCD2345: Rs. 50.00 \(needs staff\)/)).toBeInTheDocument()
    expect(screen.getAllByText(/Refund failed\./).length).toBe(2)
    fireEvent.click(screen.getAllByRole('button', { name: 'Try again' })[0])
    expect(await screen.findByText('Tried again.')).toBeInTheDocument()
    const mark = screen.getByRole('button', { name: 'Mark done by hand' })
    expect(mark).toBeDisabled()
    fireEvent.change(screen.getByLabelText('How it was paid (EFGH6789)'), {
      target: { value: 'bank transfer 7' },
    })
    fireEvent.click(mark)
    expect(await screen.findByText('Marked as paid by hand.')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/refunds/r2/mark-done')?.body).toEqual({
      reference: 'bank transfer 7',
    })
    expect(await screen.findByText('No refunds are stuck.')).toBeInTheDocument()
  })

  it('shows the message when a retry is refused', async () => {
    approvals({
      'GET /admin/refunds': () => ({ json: [row] }),
      'POST /admin/refunds/r1/retry': () => ({
        status: 409,
        json: { code: 'refund_not_stuck', detail: 'That refund is not waiting for staff.' },
      }),
    })
    render(<App />)
    await openApprovals()
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('That refund is not waiting for staff.')).toBeInTheDocument()
  })

  it('says something plain when a retry fails without a message', async () => {
    approvals({
      'GET /admin/refunds': () => ({ json: [row] }),
      'POST /admin/refunds/r1/retry': () => {
        throw new Error('offline')
      },
    })
    render(<App />)
    await openApprovals()
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('That did not work.')).toBeInTheDocument()
  })

  it('hides the section from a role the server refuses', async () => {
    approvals({ 'GET /admin/refunds': () => ({ status: 403, json: { detail: 'No.' } }) })
    render(<App />)
    await openApprovals()
    await screen.findByText('Nothing is waiting.')
    expect(screen.queryByText('Refunds that need attention')).not.toBeInTheDocument()
  })
})
