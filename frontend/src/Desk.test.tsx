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

const SHOWING = {
  id: 'oc1',
  event: 'Concert',
  room: 'Hall',
  location: 'Main',
  layout_id: 'l1',
  starts_at: '2030-02-01T18:00:00Z',
  sale_status: 'on_sale',
  public_sales_open_at: '2030-01-01T00:00:00Z',
  staff_sales_open_at: null,
}

const LAYOUT = {
  id: 'l1',
  name: 'Concert',
  sections: [{ key: 'A', name: 'Front' }],
  seats: [
    { seat_key: 'A1', section: 'A' },
    { seat_key: 'A2', section: 'A' },
    { seat_key: 'A3', section: 'A' },
  ],
}

const HOLD = {
  id: 'h1',
  occurrence_id: 'oc1',
  expires_at: '2030-01-01T00:15:00Z',
  seconds_left: 900,
  items: [
    { seat_key: 'A1', price_minor: 5000, price_display: 'Rs. 50.00' },
    { seat_key: 'A2', price_minor: 5000, price_display: 'Rs. 50.00' },
  ],
  total_minor: 10000,
  total_display: 'Rs. 100.00',
}

const SALE = {
  payment: 'paid',
  order: { id: 'o1', reference: 'ABCD2345', total_display: 'Rs. 100.00' },
}

const PRINT = {
  order_id: 'o1',
  reference: 'ABCD2345',
  paper_size: 'a5',
  reprint: false,
  reissued: false,
  event: 'Concert',
  room: 'Hall',
  location: 'Main',
  starts_at: '2030-02-01T18:00:00Z',
  tickets: [
    { id: 't1', seat_key: 'A1', tier: 'Front', price_display: 'Rs. 50.00', print_count: 1 },
    { id: 't2', seat_key: 'A2', tier: 'Front', price_display: 'Rs. 50.00', print_count: 1 },
  ],
}

function signedIn(overrides: Record<string, Mode> = {}) {
  const user = makeUser('box_office', {
    'order.sell_desk': 'allowed',
    'reservation.create': 'allowed',
    'reservation.convert': 'allowed',
    'reservation.release': 'allowed',
    ...overrides,
  })
  return { 'GET /auth/me': () => ({ json: user }) }
}

function boxRoutes(extra: Record<string, () => { status?: number; json?: unknown }> = {}) {
  return {
    'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
    'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
    'GET /admin/box-office/showings': () => ({ json: [SHOWING] }),
    'GET /admin/holds/current': () => ({ status: 404, json: { detail: 'none' } }),
    'GET /layouts/l1': () => ({ json: LAYOUT }),
    'GET /admin/occurrences/oc1/seats': () => ({
      json: {
        occurrence_id: 'oc1',
        layout_id: 'l1',
        sale_status: 'on_sale',
        availability: 'AAR',
        tag: 'x',
      },
    }),
    ...extra,
  }
}

async function openBox() {
  fireEvent.click(await screen.findByRole('button', { name: 'Box office' }))
  await screen.findByRole('button', { name: 'Seat A1' })
}

describe('box office', () => {
  it('sells held seats for cash and opens the print page', async () => {
    const calls = mockApi({
      ...signedIn(),
      ...boxRoutes({
        'POST /admin/holds': () => ({ status: 201, json: HOLD }),
        'POST /admin/sales': () => ({ status: 201, json: SALE }),
        'POST /admin/orders/o1/print': () => ({ json: PRINT }),
      }),
    })
    render(<App />)
    await openBox()
    // A reserved seat is shown to staff as reserved and cannot be picked.
    expect(screen.getByRole('button', { name: 'Seat A3 reserved' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Seat A1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Seat A2' }))
    fireEvent.click(screen.getByRole('button', { name: 'Hold these seats' }))
    expect(await screen.findByText('Total: Rs. 100.00')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Complete sale' }))
    expect(await screen.findByText(/Order ABCD2345/)).toBeInTheDocument()
    const sale = calls.find((c) => c.key === 'POST /admin/sales')?.body as Record<string, unknown>
    expect(sale).toMatchObject({ hold: 'h1', method: 'cash', channel: 'desk', email: '' })
    fireEvent.click(screen.getByRole('button', { name: 'Print tickets' }))
    expect(await screen.findByLabelText('Ticket A1')).toBeInTheDocument()
    expect(screen.getByAltText('Code for seat A2')).toHaveAttribute(
      'src',
      '/api/v1/admin/orders/o1/tickets/t2/qr.svg',
    )
  })

  it('adds a seat range and shows an error when a seat was taken', async () => {
    const calls = mockApi({
      ...signedIn(),
      ...boxRoutes({
        'GET /admin/occurrences/oc1/seat-range?first=A1&last=A2': () => ({
          json: { seat_keys: ['A1', 'A2'] },
        }),
        'POST /admin/holds': () => ({
          status: 409,
          json: { code: 'seat_unavailable', detail: 'x', seat_keys: ['A2'] },
        }),
      }),
    })
    render(<App />)
    await openBox()
    fireEvent.change(screen.getByLabelText('From seat'), { target: { value: 'A1' } })
    fireEvent.change(screen.getByLabelText('To seat'), { target: { value: 'A2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add range' }))
    expect(await screen.findByText('Chosen: A1, A2')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Hold these seats' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('not available: A2')
    expect(calls.some((c) => c.key === 'POST /admin/holds')).toBe(true)
    expect(screen.getByText('Chosen: none')).toBeInTheDocument()
  })

  it('picks up a running hold, asks for approval before free tickets, then gives seats back', async () => {
    const calls = mockApi({
      ...signedIn({ 'order.complimentary': 'needs_approval' }),
      ...boxRoutes({
        'GET /admin/holds/current': () => ({ json: HOLD }),
        'GET /admin/approvals?status=approved': () => ({ json: [] }),
        'POST /admin/approvals': () => ({ status: 201, json: {} }),
        'DELETE /admin/holds/h1': () => ({ status: 204 }),
      }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Box office' }))
    await screen.findByText('Total: Rs. 100.00')
    fireEvent.click(screen.getByLabelText('Free tickets'))
    fireEvent.click(screen.getByRole('button', { name: 'Complete sale' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("needs a manager's approval")
    expect(calls.some((c) => c.key === 'POST /admin/approvals')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Give the seats back' }))
    expect(await screen.findByRole('button', { name: 'Hold these seats' })).toBeInTheDocument()
  })

  it('sends a changed price with its reason and shows a payment link', async () => {
    const calls = mockApi({
      ...signedIn({ 'order.discount': 'allowed' }),
      ...boxRoutes({
        'GET /admin/holds/current': () => ({ json: HOLD }),
        'POST /admin/sales': () => ({
          status: 201,
          json: { ...SALE, payment: 'ready', checkout_url: 'https://pay.example/1' },
        }),
      }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Box office' }))
    await screen.findByText('Total: Rs. 100.00')
    fireEvent.change(screen.getByLabelText('New price for A1'), { target: { value: '10' } })
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'Friend' } })
    fireEvent.click(screen.getByLabelText('Payment link'))
    fireEvent.click(screen.getByRole('button', { name: 'Complete sale' }))
    expect(await screen.findByText('https://pay.example/1')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Print tickets' })).toBeNull()
    const sale = calls.find((c) => c.key === 'POST /admin/sales')?.body as Record<string, unknown>
    expect(sale).toMatchObject({ method: 'link', prices: { A1: 1000 }, reason: 'Friend' })
    fireEvent.click(screen.getByRole('button', { name: 'New sale' }))
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Box office' })).toBeInTheDocument(),
    )
  })

  it('hides the box office menu from people who cannot sell', async () => {
    mockApi({ ...signedIn({ 'order.sell_desk': 'not_allowed' }), ...boxRoutes() })
    render(<App />)
    await screen.findByRole('button', { name: 'Approvals' })
    expect(screen.queryByRole('button', { name: 'Box office' })).toBeNull()
  })
})

const RESERVATION = {
  id: 'r1',
  occurrence_id: 'oc1',
  event: 'Concert',
  starts_at: '2030-02-01T18:00:00Z',
  holder_name: 'Sponsor',
  note: 'VIP',
  status: 'active',
  ends_at: '2030-01-20T00:00:00Z',
  seat_keys: ['A1', 'A2'],
  created_by: 'm@example.com',
}

describe('reservations', () => {
  const routes = (extra: Record<string, () => { status?: number; json?: unknown }> = {}) => ({
    ...boxRoutes(),
    'GET /admin/reservations': () => ({ json: [RESERVATION] }),
    ...extra,
  })

  async function openReservations() {
    fireEvent.click(await screen.findByRole('button', { name: 'Reservations' }))
    await screen.findByText('Sponsor')
  }

  it('reserves a range of seats', async () => {
    const calls = mockApi({
      ...signedIn(),
      ...routes({
        'GET /admin/occurrences/oc1/seat-range?first=A1&last=A3': () => ({
          json: { seat_keys: ['A1', 'A2', 'A3'] },
        }),
        'POST /admin/reservations': () => ({ status: 201, json: RESERVATION }),
      }),
    })
    render(<App />)
    await openReservations()
    expect(screen.getByText('A1, A2')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('From seat'), { target: { value: 'A1' } })
    fireEvent.change(screen.getByLabelText('To seat'), { target: { value: 'A3' } })
    fireEvent.change(screen.getByLabelText('Who is it for'), { target: { value: 'Press' } })
    fireEvent.change(screen.getByLabelText('Keep until'), { target: { value: '2030-01-20T10:00' } })
    fireEvent.click(screen.getByRole('button', { name: 'Reserve' }))
    expect(await screen.findByText('Reserved 3 seat(s).')).toBeInTheDocument()
    const body = calls.find((c) => c.key === 'POST /admin/reservations')?.body as Record<
      string,
      unknown
    >
    expect(body).toMatchObject({ seat_keys: ['A1', 'A2', 'A3'], holder_name: 'Press' })
  })

  it('releases a reservation', async () => {
    mockApi({
      ...signedIn(),
      ...routes({ 'POST /admin/reservations/r1/release': () => ({ json: RESERVATION }) }),
    })
    render(<App />)
    await openReservations()
    fireEvent.click(screen.getByRole('button', { name: 'Release Sponsor' }))
    expect(await screen.findByText('Released.')).toBeInTheDocument()
  })

  it('converts a reservation to paid tickets and opens the print page', async () => {
    mockApi({
      ...signedIn(),
      ...routes({
        'POST /admin/reservations/r1/convert': () => ({ status: 201, json: SALE }),
        'POST /admin/orders/o1/print': () => ({ json: PRINT }),
      }),
    })
    render(<App />)
    await openReservations()
    fireEvent.click(screen.getByRole('button', { name: 'Sell Sponsor' }))
    expect(await screen.findByLabelText('Ticket A1')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(await screen.findByRole('heading', { name: 'Reservations' })).toBeInTheDocument()
  })

  it('asks for approval first when free tickets need it', async () => {
    const calls = mockApi({
      ...signedIn({ 'order.complimentary': 'needs_approval' }),
      ...routes({
        'GET /admin/approvals?status=approved': () => ({ json: [] }),
        'POST /admin/approvals': () => ({ status: 201, json: {} }),
      }),
    })
    render(<App />)
    await openReservations()
    fireEvent.click(screen.getByRole('button', { name: 'Give free Sponsor' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("needs a manager's approval")
    expect(calls.some((c) => c.key === 'POST /admin/approvals')).toBe(true)
  })

  it('shows the server message when an action is refused', async () => {
    mockApi({
      ...signedIn(),
      ...routes({
        'POST /admin/reservations/r1/release': () => ({
          status: 409,
          json: { detail: 'That reservation has already ended.' },
        }),
      }),
    })
    render(<App />)
    await openReservations()
    fireEvent.click(screen.getByRole('button', { name: 'Release Sponsor' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already ended')
  })
})

describe('printed tickets', () => {
  it('finds an order, prints, and asks for new codes', async () => {
    const calls = mockApi({
      ...signedIn(),
      ...boxRoutes({
        'GET /admin/orders?q=': () => ({
          json: [
            {
              id: 'o1',
              reference: 'ABCD2345',
              email: '',
              status: 'paid',
              total_display: 'Rs. 100.00',
              event: 'Concert',
              starts_at: '2030-02-01T18:00:00Z',
            },
          ],
        }),
        'POST /admin/orders/o1/print': () => ({ json: { ...PRINT, reprint: true } }),
      }),
    })
    const print = vi.fn()
    vi.stubGlobal('print', print)
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Printed tickets' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Print ABCD2345' }))
    expect(
      await screen.findByText(/Reprint: these tickets were printed before/),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Print' }))
    expect(print).toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /New codes/ }))
    await waitFor(() =>
      expect(calls.filter((c) => c.key === 'POST /admin/orders/o1/print')).toHaveLength(2),
    )
    expect(calls.filter((c) => c.key === 'POST /admin/orders/o1/print')[1].body).toEqual({
      reissue: true,
    })
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(await screen.findByRole('heading', { name: 'Printed tickets' })).toBeInTheDocument()
  })

  it('shows why tickets could not be prepared', async () => {
    mockApi({
      ...signedIn(),
      ...boxRoutes({
        'GET /admin/orders?q=': () => ({
          json: [
            {
              id: 'o1',
              reference: 'ABCD2345',
              email: '',
              status: 'paid',
              total_display: '',
              event: 'C',
              starts_at: '2030-02-01T18:00:00Z',
            },
          ],
        }),
        'POST /admin/orders/o1/print': () => ({
          status: 409,
          json: { detail: 'This order has no valid tickets.' },
        }),
      }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Printed tickets' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Print ABCD2345' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('no valid tickets')
  })
})
