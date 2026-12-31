import { fireEvent, within, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { mockApi } from './testHelpers'

// The real viewer needs WebGL and a large 3D engine; a stand-in shows what it was given.
vi.mock('./seatmap/SeatViewer3D', () => ({
  default: ({ model, chosen }: { model: { url: string }; chosen: string[] }) => (
    <p>
      3D viewer for {model.url} with {chosen.length} picked
    </p>
  ),
}))

const ID = '11111111-1111-1111-1111-111111111111'
const ORDER = '22222222-2222-2222-2222-222222222222'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
  window.history.pushState({}, '', '/')
})

const display = {
  'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
}

const event = {
  id: ID,
  name: 'Concert',
  description: '',
  image_url: '',
  sales_open_at: null,
  default_layout_id: 'l1',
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
      sale_status: 'on_sale',
    },
  ],
}

const layout = {
  id: 'l1',
  name: 'Concert',
  sections: [{ key: 'A', name: 'Front' }],
  seats: [
    { seat_key: 'A1', section: 'A', row: 'A', number: '1' },
    { seat_key: 'A2', section: 'A', row: 'A', number: '2' },
  ],
}

const hold = {
  id: 'h1',
  occurrence_id: 'o1',
  expires_at: '2030-01-01T00:10:00Z',
  seconds_left: 540,
  items: [{ seat_key: 'A1', price_minor: 5000, price_display: 'Rs. 50.00' }],
  total_minor: 5000,
  total_display: 'Rs. 50.00',
}

const bookingRoutes = {
  ...display,
  [`GET /events/${ID}`]: () => ({ json: event }),
  'GET /layouts/l1': () => ({ json: layout }),
  'GET /occurrences/o1/availability': () => ({
    json: { sale_status: 'on_sale', availability: 'AS' },
  }),
  'GET /holds/current': () => ({ status: 404, json: { code: 'no_hold' } }),
  'GET /occurrences/o1/prices': () => ({
    json: { A: [{ tier_id: 't1', name: 'Front', price_minor: 5000, price_display: 'Rs. 50.00' }] },
  }),
}

describe('seat selection and checkout', () => {
  it('shows taken seats as unavailable and holds the chosen seat', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    const calls = mockApi({
      ...bookingRoutes,
      'POST /holds': () => ({ status: 201, json: hold }),
    })
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Seat A2 unavailable' })).toBeDisabled()
    fireEvent.click(await screen.findByRole('button', { name: 'Seat A1' }))
    fireEvent.click(screen.getByRole('button', { name: /Hold 1 seat/ }))
    expect(await screen.findByText('Total: Rs. 50.00')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /holds')?.body).toEqual({
      occurrence: 'o1',
      seat_keys: ['A1'],
    })
  })

  it('lets the buyer pick a price for each seat when a section offers several', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    const calls = mockApi({
      ...bookingRoutes,
      'GET /occurrences/o1/prices': () => ({
        json: {
          A: [
            { tier_id: 't1', name: 'Adult', price_minor: 5000, price_display: 'Rs. 50.00' },
            { tier_id: 't2', name: 'Child', price_minor: 2000, price_display: 'Rs. 20.00' },
          ],
        },
      }),
      'POST /holds': () => ({ status: 201, json: hold }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Seat A1' }))
    // The default (first) option is shown until the buyer changes it.
    const choice = await screen.findByRole('combobox', { name: 'Seat A1' })
    expect(choice).toHaveValue('t1')
    fireEvent.change(choice, { target: { value: 't2' } })
    fireEvent.click(screen.getByRole('button', { name: /Hold 1 seat/ }))
    await screen.findByText('Total: Rs. 50.00')
    expect(calls.find((c) => c.key === 'POST /holds')?.body).toEqual({
      occurrence: 'o1',
      seat_keys: ['A1'],
      tiers: { A1: 't2' },
    })
  })

  it('shows the 2D map by row, with no 3D switch when the layout has no model', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    mockApi({ ...bookingRoutes })
    render(<App />)
    // Seats are listed under their row label, by seat number.
    expect(await screen.findByRole('button', { name: 'Seat A1' })).toHaveTextContent('1')
    expect(screen.queryByRole('group', { name: 'Seat view' })).not.toBeInTheDocument()
  })

  it('offers a 3D view when the layout has a model and keeps the picked seats across views', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    const withModel = {
      ...layout,
      model: { url: '/hall.glb' },
      seats: layout.seats.map((seat, i) => ({ ...seat, x: i, y: 0.6, z: 0 })),
    }
    mockApi({ ...bookingRoutes, 'GET /layouts/l1': () => ({ json: withModel }) })
    render(<App />)
    await screen.findByRole('button', { name: 'Seat A1' })
    const view = screen.getByRole('group', { name: 'Seat view' })
    expect(within(view).getByRole('button', { name: '2D map' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Seat A1' }))
    fireEvent.click(within(view).getByRole('button', { name: '3D view' }))
    expect(await screen.findByText('3D viewer for /hall.glb with 1 picked')).toBeInTheDocument()
    fireEvent.click(within(view).getByRole('button', { name: '2D map' }))
    expect(await screen.findByRole('button', { name: 'Seat A1' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('names the seats that were taken when a hold clashes', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    mockApi({
      ...bookingRoutes,
      'POST /holds': () => ({
        status: 409,
        json: { code: 'seat_unavailable', detail: 'x', seat_keys: ['A1'] },
      }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Seat A1' }))
    fireEvent.click(screen.getByRole('button', { name: /Hold 1 seat/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('A1')
  })

  it('shows the hold already running in another window instead of holding twice', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    let held = false
    mockApi({
      ...bookingRoutes,
      // Nothing was held when this window opened; the other window held the seat afterwards.
      'GET /holds/current': () =>
        held ? { json: hold } : { status: 404, json: { code: 'no_hold' } },
      'POST /holds': () => {
        held = true
        return {
          status: 409,
          json: {
            code: 'already_holding',
            detail: 'You are already holding these seats.',
            seat_keys: ['A1'],
          },
        }
      },
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Seat A1' }))
    fireEvent.click(screen.getByRole('button', { name: /Hold 1 seat/ }))
    expect(await screen.findByText('Held for 9 minutes')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('already holding')
  })

  it('continues a running hold after a refresh, then releases it', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    const calls = mockApi({
      ...bookingRoutes,
      'GET /holds/current': () => ({ json: hold }),
      'DELETE /holds/h1': () => ({ status: 204 }),
    })
    render(<App />)
    expect(await screen.findByText('Held for 9 minutes')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Choose different seats' }))
    await waitFor(() => expect(calls.some((c) => c.key === 'DELETE /holds/h1')).toBe(true))
    expect(await screen.findByRole('button', { name: 'Seat A1' })).toBeInTheDocument()
  })

  it('needs an email and the terms before payment, then goes to the order page', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    const assign = vi.fn()
    vi.stubGlobal('location', {
      ...window.location,
      assign,
      pathname: `/site/events/${ID}`,
      search: '',
    })
    const calls = mockApi({
      ...bookingRoutes,
      'GET /holds/current': () => ({ json: hold }),
      'POST /orders': () => ({
        status: 201,
        json: { id: ORDER, order_token: 'tok', payment: 'not_required' },
      }),
    })
    render(<App />)
    const pay = await screen.findByRole('button', { name: 'Continue to payment' })
    expect(pay).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } })
    fireEvent.click(screen.getByLabelText('I accept the terms'))
    fireEvent.click(pay)
    await waitFor(() => expect(assign).toHaveBeenCalledWith(`/site/orders/${ORDER}?token=tok`))
    expect(calls.find((c) => c.key === 'POST /orders')?.body).toMatchObject({
      hold: 'h1',
      email: 'a@b.co',
      terms_accepted: true,
    })
  })

  it('goes to the payment page when the provider gave one', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    const assign = vi.fn()
    vi.stubGlobal('location', {
      ...window.location,
      assign,
      pathname: `/site/events/${ID}`,
      search: '',
    })
    mockApi({
      ...bookingRoutes,
      'GET /holds/current': () => ({ json: hold }),
      'POST /orders': () => ({
        status: 201,
        json: { id: ORDER, order_token: 'tok', payment: 'ready', checkout_url: 'https://pay/x' },
      }),
    })
    render(<App />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'a@b.co' } })
    fireEvent.click(screen.getByLabelText('I accept the terms'))
    fireEvent.click(screen.getByLabelText(/news about future events/))
    fireEvent.click(screen.getByRole('button', { name: 'Continue to payment' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://pay/x'))
  })

  it('goes back to seat choice when the hold expired during checkout', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    mockApi({
      ...bookingRoutes,
      'GET /holds/current': () => ({ json: hold }),
      'POST /orders': () => ({
        status: 409,
        json: { code: 'hold_expired', detail: 'Your seats were released.', seat_keys: [] },
      }),
    })
    render(<App />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'a@b.co' } })
    fireEvent.click(screen.getByLabelText('I accept the terms'))
    fireEvent.click(screen.getByRole('button', { name: 'Continue to payment' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('released')
    expect(screen.getByRole('button', { name: 'Seat A1' })).toBeInTheDocument()
  })

  it('shows the order page for a pending order and starts another payment', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}?token=tok`)
    const assign = vi.fn()
    vi.stubGlobal('location', {
      ...window.location,
      assign,
      pathname: `/site/orders/${ORDER}`,
      search: '?token=tok',
    })
    mockApi({ ...display, ...orderRoutes('pending'), ...retryRoute })
    render(<App />)
    expect(await screen.findByText(/Waiting for your payment/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Pay now' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://pay/retry'))
  })

  it('says so when payment cannot be restarted', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}`)
    mockApi({
      ...display,
      ...orderRoutes('pending'),
      [`POST /orders/${ORDER}/checkout`]: () => ({ json: { payment: 'payment_unavailable' } }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Pay now' }))
    expect(await screen.findByText(/unavailable right now/)).toBeInTheDocument()
  })
})

const retryRoute = {
  [`POST /orders/${ORDER}/checkout?token=tok`]: () => ({
    json: { payment: 'ready', checkout_url: 'https://pay/retry' },
  }),
}

function orderRoutes(status: string, extra: Record<string, unknown> = {}) {
  const order = {
    id: ORDER,
    reference: 'ABCD2345',
    status,
    email: 'a@b.co',
    total_display: 'Rs. 50.00',
    payment_attempts_left: 2,
    occurrence: {
      id: 'o1',
      event: 'Concert',
      starts_at: '2030-02-01T18:00:00Z',
      room: 'Hall',
      location: 'Main',
    },
    items: [],
    tickets: status === 'paid' ? [{ id: 't1', seat_key: 'A1', status: 'valid', token: 'x' }] : [],
    cancellation: {
      available: false,
      reason: 'not_offered',
      percent: 0,
      refund_minor: 0,
      refund_display: '',
      cutoff_at: null,
    },
    refunded: { returned_display: null, pending_display: null },
    postponement: null,
    ...extra,
  }
  return {
    [`GET /orders/${ORDER}?token=tok`]: () => ({ json: order }),
    [`GET /orders/${ORDER}`]: () => ({ json: order }),
  }
}

describe('order confirmation', () => {
  it('shows tickets with their QR code and lets the buyer resend', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}?token=tok`)
    const calls = mockApi({
      ...display,
      ...orderRoutes('paid'),
      [`POST /orders/${ORDER}/resend?token=tok`]: () => ({ json: { status: 'sent' } }),
    })
    render(<App />)
    expect(await screen.findByText('ABCD2345')).toBeInTheDocument()
    expect(screen.getByAltText('QR code for seat A1')).toHaveAttribute(
      'src',
      `/api/v1/orders/${ORDER}/tickets/t1/qr.svg?token=tok`,
    )
    expect(screen.getByRole('link', { name: /Download tickets/ })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send again' }))
    expect(await screen.findByText('Sent again to a@b.co.')).toBeInTheDocument()
    expect(calls.length).toBeGreaterThan(0)
  })

  it.each([
    ['expired', /expired/],
    ['refunded', /payment has been returned/],
  ])('explains a %s order', async (status, text) => {
    window.history.pushState({}, '', `/site/orders/${ORDER}`)
    mockApi({ ...display, ...orderRoutes(status) })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
  })

  it('says an unknown order could not be found', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}`)
    mockApi({
      ...display,
      [`GET /orders/${ORDER}`]: () => ({ status: 404, json: { detail: 'no' } }),
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('could not find')
  })

  it('shows a general message when the order cannot be loaded', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}`)
    mockApi({
      ...display,
      [`GET /orders/${ORDER}`]: () => ({ status: 500, json: { detail: 'x' } }),
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load')
  })
})

describe('find my tickets and the test payment page', () => {
  it('says when the email was found and the link was sent', async () => {
    window.history.pushState({}, '', '/site/my-tickets')
    mockApi({
      'GET /my-tickets': () => ({ status: 403, json: { detail: 'expired' } }),
      'POST /my-tickets/email-link': () => ({
        json: { status: 'sent', detail: 'We found a@b.co and sent a link to your tickets.' },
      }),
    })
    render(<App />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'a@b.co' } })
    fireEvent.click(screen.getByRole('button', { name: 'Email me a link' }))
    expect(await screen.findByText(/We found a@b.co and sent a link/)).toBeInTheDocument()
  })

  it('says when no tickets were found for the email', async () => {
    window.history.pushState({}, '', '/site/my-tickets')
    mockApi({
      'GET /my-tickets': () => ({ status: 403, json: { detail: 'expired' } }),
      'POST /my-tickets/email-link': () => ({
        json: { status: 'not_found', detail: 'We could not find any tickets for a@b.co.' },
      }),
    })
    render(<App />)
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'a@b.co' } })
    fireEvent.click(screen.getByRole('button', { name: 'Email me a link' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('could not find any tickets')
    // The form stays, so a different address can be tried.
    expect(screen.getByLabelText('Email')).toBeInTheDocument()
  })

  it('lists orders once a link was opened', async () => {
    window.history.pushState({}, '', '/site/my-tickets?token=abc')
    mockApi({
      'GET /my-tickets?token=abc': () => ({
        json: {
          orders: [
            {
              id: ORDER,
              reference: 'ABCD2345',
              occurrence: { event: 'Concert' },
            },
          ],
        },
      }),
    })
    render(<App />)
    expect(await screen.findByRole('link', { name: /Concert · ABCD2345/ })).toHaveAttribute(
      'href',
      `/site/orders/${ORDER}`,
    )
  })

  it('sends the test payment result and moves to the order', async () => {
    window.history.pushState({}, '', '/site/pay/fake/fake_abc')
    const assign = vi.fn()
    vi.stubGlobal('location', {
      ...window.location,
      assign,
      pathname: '/site/pay/fake/fake_abc',
      search: '',
    })
    mockApi({ 'POST /payments/fake/fake_abc/pay': () => ({ json: { order: ORDER } }) })
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Pay' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith(`/site/orders/${ORDER}`))
  })

  it('explains that the test page is for development only', async () => {
    window.history.pushState({}, '', '/site/pay/fake/fake_abc')
    mockApi({ 'POST /payments/fake/fake_abc/pay': () => ({ status: 404 }) })
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Fail' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('development')
  })
})

const OPEN_CANCEL = {
  available: true,
  reason: '',
  percent: 50,
  refund_minor: 2500,
  refund_display: 'Rs. 25.00',
  cutoff_at: '2030-01-31T18:00:00Z',
}

describe('cancelling and postponements', () => {
  it('lets the buyer cancel with an emailed code', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}?token=tok`)
    let cancelled = false
    const calls = mockApi({
      ...display,
      [`GET /orders/${ORDER}?token=tok`]: () => ({
        json: orderRoutes(cancelled ? 'cancelled' : 'paid', {
          cancellation: cancelled ? { ...OPEN_CANCEL, available: false } : OPEN_CANCEL,
          refunded: { returned_display: cancelled ? 'Rs. 25.00' : null, pending_display: null },
        })[`GET /orders/${ORDER}?token=tok`]().json,
      }),
      [`POST /orders/${ORDER}/cancel-code?token=tok`]: () => ({ json: { status: 'sent' } }),
      [`POST /orders/${ORDER}/cancel?token=tok`]: () => {
        cancelled = true
        return { json: { status: 'cancelled', refund_minor: 2500 } }
      },
    })
    render(<App />)
    expect(
      await screen.findByText(/Cancelling gives you Rs. 25.00 back \(50%\)/),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Email me a code' }))
    fireEvent.change(await screen.findByLabelText('Code from your email'), {
      target: { value: '123456' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel my order' }))
    expect(await screen.findByText('Your order was cancelled.')).toBeInTheDocument()
    expect(screen.getByText(/This order was cancelled/)).toBeInTheDocument()
    expect(screen.getByText(/Rs. 25.00 was refunded to you/)).toBeInTheDocument()
    expect(calls.find((c) => c.key.includes('/cancel?'))?.body).toEqual({ code: '123456' })
  })

  it('says when a refund is still being processed', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}?token=tok`)
    mockApi({
      ...display,
      ...orderRoutes('cancelled', {
        refunded: { returned_display: null, pending_display: 'Rs. 25.00' },
      }),
    })
    render(<App />)
    expect(
      await screen.findByText('Your refund of Rs. 25.00 is being processed.'),
    ).toBeInTheDocument()
  })

  it('shows the server message when the code is wrong', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}?token=tok`)
    mockApi({
      ...display,
      ...orderRoutes('paid', { cancellation: OPEN_CANCEL }),
      [`POST /orders/${ORDER}/cancel-code?token=tok`]: () => ({ json: { status: 'sent' } }),
      [`POST /orders/${ORDER}/cancel?token=tok`]: () => ({
        status: 400,
        json: { code: 'code_invalid', detail: 'That code is not right.' },
      }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Email me a code' }))
    fireEvent.change(await screen.findByLabelText('Code from your email'), {
      target: { value: '000000' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel my order' }))
    expect(await screen.findByText('That code is not right.')).toBeInTheDocument()
  })

  it('says so when a code cannot be sent', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}?token=tok`)
    mockApi({
      ...display,
      ...orderRoutes('paid', { cancellation: OPEN_CANCEL }),
      [`POST /orders/${ORDER}/cancel-code?token=tok`]: () => {
        throw new Error('network down')
      },
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Email me a code' }))
    expect(await screen.findByText('That did not work.')).toBeInTheDocument()
  })

  it('shows a postponement with no date and offers the refund', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}?token=tok`)
    let gone = false
    mockApi({
      ...display,
      [`GET /orders/${ORDER}?token=tok`]: () => ({
        json: orderRoutes(gone ? 'cancelled' : 'paid', {
          postponement: {
            option: 'keep_refund',
            old_starts_at: '2030-02-01T18:00:00Z',
            new_starts_at: null,
            message: 'Sorry about this',
            refund_offer: gone
              ? null
              : {
                  until: '2030-01-20T18:00:00Z',
                  percent: 90,
                  refund_minor: 4500,
                  refund_display: 'Rs. 45.00',
                },
          },
        })[`GET /orders/${ORDER}?token=tok`]().json,
      }),
      [`POST /orders/${ORDER}/postponement-refund-code?token=tok`]: () => ({
        json: { status: 'sent' },
      }),
      [`POST /orders/${ORDER}/postponement-refund?token=tok`]: () => {
        gone = true
        return { json: { status: 'refunded', refund_minor: 4500 } }
      },
    })
    render(<App />)
    expect(await screen.findByText('This date was postponed')).toBeInTheDocument()
    expect(screen.getByText(/new date is not known yet/)).toBeInTheDocument()
    expect(screen.getByText('Sorry about this')).toBeInTheDocument()
    expect(screen.getByText(/stay valid for the new date/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Email me a code' }))
    fireEvent.change(await screen.findByLabelText('Code from your email'), {
      target: { value: '111111' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Take the refund' }))
    expect(await screen.findByText('Your refund is on its way.')).toBeInTheDocument()
  })

  it('shows the new date once it is known, and nothing about refunds after start over', async () => {
    window.history.pushState({}, '', `/site/orders/${ORDER}?token=tok`)
    mockApi({
      ...display,
      ...orderRoutes('cancelled', {
        postponement: {
          option: 'start_over',
          old_starts_at: '2030-02-01T18:00:00Z',
          new_starts_at: '2030-03-01T18:00:00Z',
          message: '',
          refund_offer: null,
        },
      }),
    })
    render(<App />)
    expect(await screen.findByText(/The new date and time:/)).toBeInTheDocument()
    expect(screen.queryByText(/stay valid for the new date/)).not.toBeInTheDocument()
  })

  it('tells a buyer on the event page that a date was postponed', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    const postponed = {
      ...event,
      occurrences: [
        {
          ...event.occurrences[0],
          sale_status: 'postponed',
          postponement: { new_starts_at: '2030-03-01T18:00:00Z', message: 'See you then' },
        },
        {
          ...event.occurrences[0],
          id: 'o2',
          sale_status: 'postponed',
          postponement: { new_starts_at: null, message: '' },
        },
      ],
    }
    mockApi({ ...display, [`GET /events/${ID}`]: () => ({ json: postponed }) })
    render(<App />)
    fireEvent.click((await screen.findAllByRole('button', { pressed: false }))[0])
    expect(await screen.findByText(/New date:/)).toBeInTheDocument()
    expect(screen.getByText(/See you then/)).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { pressed: false })[0])
    expect(await screen.findByText(/The new date is not known yet/)).toBeInTheDocument()
  })
})

describe('choosing a day', () => {
  const on = (day: number) => ({
    ...event.occurrences[0],
    id: `d${day}`,
    starts_at: `2030-02-${String(day).padStart(2, '0')}T18:00:00Z`,
  })

  it('lists the times of one day at a time and pages through the days', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    const month = { ...event, occurrences: Array.from({ length: 10 }, (_, i) => on(i + 1)) }
    mockApi({ ...display, [`GET /events/${ID}`]: () => ({ json: month }) })
    render(<App />)
    expect(await screen.findByRole('button', { name: '1 Feb 2030, 18:00' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '2 Feb 2030, 18:00' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /2 February 2030/ }))
    expect(screen.getByRole('button', { name: '2 Feb 2030, 18:00' })).toBeInTheDocument()

    expect(screen.getByRole('button', { name: 'Earlier days' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Later days' }))
    expect(screen.getByRole('button', { name: /10 February 2030/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Later days' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Earlier days' }))
    expect(screen.getByRole('button', { name: /1 February 2030/ })).toBeInTheDocument()
  })
})

describe('moving between the two steps', () => {
  const second = { ...event.occurrences[0], id: 'o2', starts_at: '2030-02-02T18:00:00Z' }
  const twoDates = {
    ...bookingRoutes,
    [`GET /events/${ID}`]: () => ({
      json: { ...event, occurrences: [...event.occurrences, second] },
    }),
  }

  it('opens the seats after a time is chosen, and goes back', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    mockApi(twoDates)
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Choose seats' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '1 Feb 2030, 18:00' }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose seats' }))
    expect(window.location.search).toBe('?showing=o1')
    expect(await screen.findByRole('button', { name: 'Seat A1' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Change day or time/ }))
    expect(window.location.search).toBe('')
    expect(screen.getByRole('button', { name: '1 Feb 2030, 18:00' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('opens on the seats after a refresh, and follows the back button', async () => {
    window.history.pushState({}, '', `/site/events/${ID}?showing=o1`)
    mockApi(twoDates)
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Seat A1' })).toBeInTheDocument()

    window.history.pushState({}, '', `/site/events/${ID}`)
    fireEvent.popState(window)
    expect(screen.getByRole('button', { name: 'Choose seats' })).toBeInTheDocument()

    window.history.pushState({}, '', `/site/events/${ID}?showing=o1`)
    fireEvent.popState(window)
    expect(await screen.findByRole('button', { name: 'Seat A1' })).toBeInTheDocument()
  })
})

describe('terms at checkout', () => {
  const withTerms = (extra: Record<string, unknown>) => ({
    ...bookingRoutes,
    'GET /display-settings': () => ({
      json: { tenant_name: 'Riverside', time_zone: 'UTC', ...extra },
    }),
    'GET /holds/current': () => ({ json: hold }),
  })

  it('shows the terms and the cancellation windows before the buyer accepts', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    mockApi(
      withTerms({
        terms_text: 'No refunds after entry.',
        site_cancellation_enabled: true,
        site_cancellation_rules: [
          { hours_before: 72, percent: 100 },
          { hours_before: 24, percent: 50 },
        ],
      }),
    )
    render(<App />)
    expect(await screen.findByText('Read the terms and refund conditions')).toBeInTheDocument()
    expect(screen.getByText('No refunds after entry.')).toBeInTheDocument()
    const windows = screen.getByRole('list', { name: 'Cancellation windows' })
    expect(windows).toHaveTextContent('Full refund if you cancel at least 72 hours before')
    expect(windows).toHaveTextContent('50% refund if you cancel at least 24 hours before')
  })

  it('says cancelling is not offered online, and who to contact', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    mockApi(withTerms({ terms_text: 'Be kind.', support_email: 'help@example.com' }))
    render(<App />)
    expect(await screen.findByText(/You cannot cancel online\./)).toHaveTextContent(
      'Contact help@example.com',
    )
  })

  it('does not add a terms section when the tenant has none', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    mockApi(withTerms({}))
    render(<App />)
    await screen.findByLabelText('I accept the terms')
    expect(screen.queryByText('Read the terms and refund conditions')).toBeNull()
  })

  it('does not name a contact when there is no support email', async () => {
    window.history.pushState({}, '', `/site/events/${ID}`)
    mockApi(withTerms({ terms_text: 'Be kind.' }))
    render(<App />)
    expect(await screen.findByText('You cannot cancel online.')).toBeInTheDocument()
  })
})
