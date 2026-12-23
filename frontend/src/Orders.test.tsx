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

const ORDER = {
  id: 'o1',
  reference: 'ABCD2345',
  status: 'paid',
  email: 'buyer@example.com',
  total_display: 'Rs. 50.00',
  occurrence: {
    id: 'oc1',
    event: 'Concert',
    starts_at: '2030-02-01T18:00:00Z',
    room: 'Hall',
    location: 'Main',
  },
  items: [
    {
      seat_key: 'A1',
      tier: 'Front',
      price_minor: 5000,
      price_display: 'Rs. 50.00',
      cancelled: false,
      refunded_minor: 0,
    },
  ],
  tickets: [{ id: 't1', seat_key: 'A1', status: 'valid' }],
  refunds: [],
  refundable_minor: 5000,
  seat_changes: [
    {
      id: 'c1',
      old_seat_key: 'B1',
      new_seat_key: 'A1',
      status: 'done',
      settlement: 'desk',
      difference_display: 'Rs. 20.00',
      reference: 'CASH-1',
    },
  ],
}

const ROW = {
  id: 'o1',
  reference: 'ABCD2345',
  email: 'buyer@example.com',
  status: 'paid',
  total_display: 'Rs. 50.00',
  event: 'Concert',
  starts_at: '2030-02-01T18:00:00Z',
}

function routes(overrides: Record<string, () => { status?: number; json?: unknown }> = {}) {
  return {
    'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
    'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
    'GET /admin/orders?q=': () => ({ json: [ROW] }),
    'GET /admin/orders?q=abcd': () => ({ json: [] }),
    'GET /admin/orders/o1': () => ({ json: ORDER }),
    ...overrides,
  }
}

function signedIn(mode: Mode = 'allowed') {
  const user = makeUser('manager', {
    'order.view': 'allowed',
    'order.resend': 'allowed',
    'order.correct_email': mode,
    'order.change_seat': mode,
    'order.waive_difference': mode,
  })
  return { 'GET /auth/me': () => ({ json: user }) }
}

async function openOrder() {
  fireEvent.click(await screen.findByRole('button', { name: 'Orders' }))
  fireEvent.click(await screen.findByRole('button', { name: 'ABCD2345' }))
  await screen.findByText('Order ABCD2345')
}

describe('orders', () => {
  it('lists orders and searches', async () => {
    const calls = mockApi({ ...signedIn(), ...routes() })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Orders' }))
    expect(await screen.findByText('buyer@example.com')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Find by reference or email'), {
      target: { value: 'abcd' },
    })
    expect(await screen.findByText('No orders found.')).toBeInTheDocument()
    expect(calls.some((c) => c.key === 'GET /admin/orders?q=abcd')).toBe(true)
  })

  it('shows the order, its tickets and seat changes, and goes back', async () => {
    mockApi({ ...signedIn(), ...routes() })
    render(<App />)
    await openOrder()
    expect(screen.getByText('Seat A1')).toBeInTheDocument()
    expect(screen.getByText('valid')).toBeInTheDocument()
    expect(screen.getByText(/B1 to A1: done, desk/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back to orders' }))
    expect(await screen.findByRole('heading', { name: 'Orders' })).toBeInTheDocument()
  })

  it('resends the tickets', async () => {
    const calls = mockApi({
      ...signedIn(),
      ...routes({ 'POST /admin/orders/o1/resend': () => ({ json: { status: 'sent' } }) }),
    })
    render(<App />)
    await openOrder()
    fireEvent.click(screen.getByRole('button', { name: 'Resend tickets' }))
    expect(await screen.findByText('Sent again to buyer@example.com.')).toBeInTheDocument()
    expect(calls.some((c) => c.key === 'POST /admin/orders/o1/resend')).toBe(true)
  })

  it('corrects the email', async () => {
    const calls = mockApi({
      ...signedIn(),
      ...routes({
        'PATCH /admin/orders/o1/contact': () => ({ json: { ...ORDER, email: 'new@example.com' } }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.change(screen.getByLabelText('New email'), { target: { value: 'new@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Correct email' }))
    expect(await screen.findByText('Email: new@example.com')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'PATCH /admin/orders/o1/contact')?.body).toMatchObject({
      email: 'new@example.com',
    })
  })

  it('changes a seat with a desk reference', async () => {
    const calls = mockApi({
      ...signedIn(),
      ...routes({
        'POST /admin/orders/o1/seat-changes': () => ({ status: 201, json: { order: ORDER } }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.change(screen.getByLabelText('Seat to change'), { target: { value: 'A1' } })
    fireEvent.change(screen.getByLabelText('New seat'), { target: { value: 'A3' } })
    fireEvent.change(screen.getByLabelText('If the new seat costs more'), {
      target: { value: 'desk' },
    })
    fireEvent.change(screen.getByLabelText('Cash or card machine reference'), {
      target: { value: 'CASH-9' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Change seat' }))
    expect(await screen.findByText('Seat changed.')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/orders/o1/seat-changes')?.body).toMatchObject({
      old_seat: 'A1',
      new_seat: 'A3',
      settle: 'desk',
      reference: 'CASH-9',
    })
  })

  it('says a payment link was sent when the change waits for payment', async () => {
    mockApi({
      ...signedIn(),
      ...routes({
        'POST /admin/orders/o1/seat-changes': () => ({
          status: 201,
          json: { order: ORDER, payment: { status: 'sent' } },
        }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.change(screen.getByLabelText('Seat to change'), { target: { value: 'A1' } })
    fireEvent.change(screen.getByLabelText('New seat'), { target: { value: 'A3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Change seat' }))
    expect(await screen.findByText(/payment link was sent/)).toBeInTheDocument()
  })

  it('shows the server message when a change is refused', async () => {
    mockApi({
      ...signedIn(),
      ...routes({
        'POST /admin/orders/o1/seat-changes': () => ({
          status: 409,
          json: { code: 'seat_unavailable', detail: 'That seat is not available.' },
        }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.change(screen.getByLabelText('Seat to change'), { target: { value: 'A1' } })
    fireEvent.change(screen.getByLabelText('New seat'), { target: { value: 'A3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Change seat' }))
    expect(await screen.findByText('That seat is not available.')).toBeInTheDocument()
  })
})

describe('orders that need approval', () => {
  it('asks for approval when none is ready', async () => {
    const calls = mockApi({
      ...signedIn('needs_approval'),
      ...routes({
        'GET /admin/approvals?status=approved': () => ({ json: [] }),
        'POST /admin/approvals': () => ({ status: 201, json: { id: 'a1' } }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.change(screen.getByLabelText('New email'), { target: { value: 'new@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Correct email' }))
    expect(await screen.findByText(/We asked for it/)).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/approvals')?.body).toMatchObject({
      action: 'order.correct_email',
    })
  })

  it('uses an approved request when there is one', async () => {
    const calls = mockApi({
      ...signedIn('needs_approval'),
      ...routes({
        'GET /admin/approvals?status=approved': () => ({
          json: [{ id: 'a9', action: 'order.correct_email' }],
        }),
        'PATCH /admin/orders/o1/contact': () => ({ json: { ...ORDER, email: 'new@example.com' } }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.change(screen.getByLabelText('New email'), { target: { value: 'new@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Correct email' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'PATCH /admin/orders/o1/contact')?.body).toMatchObject({
        approval_id: 'a9',
      }),
    )
  })

  it('also attaches an approval for waiving a difference', async () => {
    const calls = mockApi({
      ...signedIn('needs_approval'),
      ...routes({
        'GET /admin/approvals?status=approved': () => ({
          json: [
            { id: 'a1', action: 'order.change_seat' },
            { id: 'a2', action: 'order.waive_difference' },
          ],
        }),
        'POST /admin/orders/o1/seat-changes': () => ({ status: 201, json: { order: ORDER } }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.change(screen.getByLabelText('Seat to change'), { target: { value: 'A1' } })
    fireEvent.change(screen.getByLabelText('New seat'), { target: { value: 'A3' } })
    fireEvent.change(screen.getByLabelText('If the new seat costs more'), {
      target: { value: 'waive' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Change seat' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'POST /admin/orders/o1/seat-changes')?.body).toMatchObject(
        { approval_id: 'a1', waive_approval_id: 'a2' },
      ),
    )
  })
})

function signedInWith(extra: Record<string, Mode>) {
  const user = makeUser('manager', {
    'order.view': 'allowed',
    'order.resend': 'allowed',
    ...extra,
  })
  return { 'GET /auth/me': () => ({ json: user }) }
}

describe('cancelling and refunding', () => {
  it('cancels the chosen tickets without a refund', async () => {
    const calls = mockApi({
      ...signedInWith({ 'order.cancel': 'allowed' }),
      ...routes({
        'POST /admin/orders/o1/cancel': () => ({
          json: { ...ORDER, items: [{ ...ORDER.items[0], cancelled: true }] },
        }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.click(screen.getByLabelText('Cancel seat A1'))
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'asked by phone' } })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel tickets' }))
    expect(await screen.findByText('Tickets cancelled.')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/orders/o1/cancel')?.body).toMatchObject({
      seat_keys: ['A1'],
      reason: 'asked by phone',
      refund: false,
    })
    // The cancelled seat can no longer be picked.
    expect(screen.queryByLabelText('Cancel seat A1')).not.toBeInTheDocument()
  })

  it('unticks a seat again', async () => {
    mockApi({ ...signedInWith({ 'order.cancel': 'allowed' }), ...routes() })
    render(<App />)
    await openOrder()
    const box = screen.getByLabelText('Cancel seat A1')
    fireEvent.click(box)
    expect(box).toBeChecked()
    fireEvent.click(box)
    expect(box).not.toBeChecked()
  })

  it('cancels and refunds with an edited amount', async () => {
    const calls = mockApi({
      ...signedInWith({ 'order.cancel': 'allowed', 'refund.create': 'allowed' }),
      ...routes({ 'POST /admin/orders/o1/cancel': () => ({ json: ORDER }) }),
    })
    render(<App />)
    await openOrder()
    fireEvent.click(screen.getByLabelText('Cancel seat A1'))
    fireEvent.click(screen.getByLabelText('Also refund'))
    fireEvent.change(screen.getByLabelText(/Refund amount/), { target: { value: '12.34' } })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel and refund' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'POST /admin/orders/o1/cancel')?.body).toMatchObject({
        refund: true,
        refund_minor: 1234,
      }),
    )
  })

  it('asks for a second approval for the refund, and waits', async () => {
    const calls = mockApi({
      ...signedInWith({ 'order.cancel': 'needs_approval', 'refund.create': 'needs_approval' }),
      ...routes({
        'GET /admin/approvals?status=approved': () => ({
          json: [{ id: 'a1', action: 'order.cancel' }],
        }),
        'POST /admin/approvals': () => ({ status: 201, json: { id: 'a2' } }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.click(screen.getByLabelText('Cancel seat A1'))
    fireEvent.click(screen.getByLabelText('Also refund'))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel and refund' }))
    expect(await screen.findByText(/We asked for it/)).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/approvals')?.body).toMatchObject({
      action: 'refund.create',
    })
    expect(calls.some((c) => c.key === 'POST /admin/orders/o1/cancel')).toBe(false)
  })

  it('sends both approvals when both are ready', async () => {
    const calls = mockApi({
      ...signedInWith({ 'order.cancel': 'needs_approval', 'refund.create': 'needs_approval' }),
      ...routes({
        'GET /admin/approvals?status=approved': () => ({
          json: [
            { id: 'a1', action: 'order.cancel' },
            { id: 'a2', action: 'refund.create' },
          ],
        }),
        'POST /admin/orders/o1/cancel': () => ({ json: ORDER }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.click(screen.getByLabelText('Cancel seat A1'))
    fireEvent.click(screen.getByLabelText('Also refund'))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel and refund' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'POST /admin/orders/o1/cancel')?.body).toMatchObject({
        approval_id: 'a1',
        refund_approval_id: 'a2',
      }),
    )
  })

  it('refunds on its own and lists refunds', async () => {
    const calls = mockApi({
      ...signedInWith({ 'refund.create': 'allowed' }),
      ...routes({
        'GET /admin/orders/o1': () => ({
          json: {
            ...ORDER,
            refunds: [
              {
                id: 'r1',
                order_id: 'o1',
                reference: 'ABCD2345',
                route: 'site_policy',
                status: 'succeeded',
                amount_minor: 500,
                amount_display: 'Rs. 5.00',
                reason: '',
                last_error: '',
                manual_reference: '',
              },
            ],
          },
        }),
        'POST /admin/orders/o1/refunds': () => ({ status: 201, json: ORDER }),
      }),
    })
    render(<App />)
    await openOrder()
    expect(screen.getByText('Refund of Rs. 5.00: succeeded (site policy)')).toBeInTheDocument()
    const button = screen.getByRole('button', { name: 'Refund' })
    expect(button).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Amount to refund'), { target: { value: '5' } })
    fireEvent.change(screen.getByLabelText('Reason for the refund'), { target: { value: 'kind' } })
    fireEvent.click(button)
    expect(await screen.findByText('Refund sent.')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/orders/o1/refunds')?.body).toMatchObject({
      amount_minor: 500,
      reason: 'kind',
    })
  })

  it('shows the message when a refund is refused', async () => {
    mockApi({
      ...signedInWith({ 'refund.create': 'allowed' }),
      ...routes({
        'POST /admin/orders/o1/refunds': () => ({
          status: 409,
          json: { code: 'refund_exceeds_paid', detail: 'That is more than is left to refund.' },
        }),
      }),
    })
    render(<App />)
    await openOrder()
    fireEvent.change(screen.getByLabelText('Amount to refund'), { target: { value: '500' } })
    fireEvent.click(screen.getByRole('button', { name: 'Refund' }))
    expect(await screen.findByText('That is more than is left to refund.')).toBeInTheDocument()
  })
})
