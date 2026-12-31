import { fireEvent, within, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
  window.history.pushState({}, '', '/')
})

const OWNER = makeUser('owner', {
  'settings.manage': 'allowed',
  'event.manage': 'allowed',
  'layout.manage': 'allowed',
})

const base = {
  'GET /auth/me': () => ({ json: OWNER }),
  'GET /display-settings': () => ({
    json: { tenant_name: 'Riverside', time_zone: 'Asia/Colombo' },
  }),
  'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
  'GET /admin/approvals': () => ({ json: [] }),
}

const setupState = (done = false, live = false) => ({
  live,
  items: [
    {
      key: 'organisation',
      label: 'Organisation',
      required: true,
      done,
      available: true,
      hint: 'Name etc.',
    },
    {
      key: 'money_and_mail',
      label: 'Payments and email',
      required: true,
      done: false,
      available: false,
      hint: '',
    },
    {
      key: 'operations',
      label: 'Staff and entry',
      required: false,
      done: false,
      available: true,
      hint: '',
    },
  ],
  settings: {
    tenant_name: 'My organisation',
    support_email: '',
    terms_text: '',
    time_zone: 'Asia/Colombo',
  },
})

describe('menu', () => {
  it('shows Setup, Events and Rooms only to people allowed them', async () => {
    mockApi({ ...base, 'GET /auth/me': () => ({ json: makeUser('box_office') }) })
    render(<App />)
    await screen.findByRole('button', { name: 'Approvals' })
    for (const name of ['Setup', 'Events', 'Rooms']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })
})

describe('setup screen', () => {
  it('shows the checklist, saves the organisation and goes live', async () => {
    let live = false
    const calls = mockApi({
      ...base,
      'GET /admin/setup': () => ({ json: setupState(live, live) }),
      'PATCH /admin/setup': () => ({ json: setupState(true) }),
      'POST /admin/setup/go-live': () => {
        live = true
        return { json: setupState(true, true) }
      },
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Setup' }))

    const list = await screen.findByRole('list', { name: 'Setup checklist' })
    expect(list).toHaveTextContent('Payments and email')
    expect(list).toHaveTextContent('comes later')
    expect(list).toHaveTextContent('Staff and entry (optional)')

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Riverside Arts' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.')
    expect(calls.find((c) => c.key === 'PATCH /admin/setup')?.body).toMatchObject({
      tenant_name: 'Riverside Arts',
    })

    fireEvent.click(screen.getByRole('button', { name: 'Go live' }))
    expect((await screen.findAllByText('You are live.')).length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: 'Go live' })).not.toBeInTheDocument()
  })

  it('shows what is still open when going live is refused', async () => {
    mockApi({
      ...base,
      'GET /admin/setup': () => ({ json: setupState() }),
      'POST /admin/setup/go-live': () => ({
        status: 400,
        json: { detail: 'Still to do: Organisation.' },
      }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Setup' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Go live' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Still to do: Organisation.')
  })
})

const layout = {
  id: 'l1',
  name: 'Concert',
  kind: 'fixed',
  seat_count: 6,
  out_of_service_count: 1,
  accepted: false,
  locked: true,
  copied_from: null,
}
const tree = (rooms = 1, locations = 1) => ({
  levels: { show_locations: locations > 1, show_rooms: rooms > 1, show_layouts: false },
  models: [{ key: 'auditorium', name: 'Auditorium (150 seats)' }],
  locations: Array.from({ length: locations }, (_, i) => ({
    id: `p${i}`,
    name: `Place ${i}`,
    address: '',
    rooms: Array.from({ length: rooms }, (_, j) => ({
      id: `r${j}`,
      name: `Room ${j}`,
      gap_minutes: 0,
      model: '',
      layouts: i === 0 && j === 0 ? [layout] : [],
    })),
  })),
})

const occurrence = (over = {}) => ({
  id: 'o1',
  room: 'Hall',
  location: 'Main building',
  layout_id: 'l1',
  starts_at: '2030-02-01T18:00:00Z',
  ends_at: '2030-02-01T20:00:00Z',
  public_sales_open_at: '2029-12-01T09:00:30Z',
  sale_status: 'draft',
  status: 'draft',
  problems: [{ code: 'unpriced_sections', message: 'No price is set for: Back.' }],
  clashes: ['x'],
  ...over,
})
const event = (occurrences = [occurrence()]) => ({
  id: 'e1',
  name: 'Gala',
  description: 'A night out',
  image_url: '',
  sales_open_at: null,
  default_layout_id: 'l1',
  tiers: [{ id: 't1', name: 'Front', amount_minor: 5000, amount_display: 'Rs. 50.00' }],
  section_prices: {},
  occurrences,
})

describe('events screen', () => {
  it('creates an event after showing the room and its confirmed layout', async () => {
    const calls = mockApi({
      ...base,
      'GET /admin/price-templates': () => ({ json: [] }),
      'GET /admin/events': () => ({ json: [] }),
      'GET /admin/venues': () => ({
        json: {
          levels: tree().levels,
          locations: [
            {
              ...tree().locations[0],
              rooms: [
                { ...tree().locations[0].rooms[0], layouts: [{ ...layout, accepted: true }] },
              ],
            },
          ],
        },
      }),
      'POST /admin/events': () => ({ status: 201, json: event() }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
    await screen.findByRole('heading', { name: 'New event' })
    // Both are already filled in when there is only one of each.
    expect(await screen.findByLabelText('Room')).toHaveDisplayValue('Room 0')
    expect(screen.getByLabelText('Layout')).toHaveDisplayValue('Concert')
    fireEvent.change(await screen.findByLabelText('Event name'), { target: { value: 'Gala' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create event' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'POST /admin/events')?.body).toEqual({
        name: 'Gala',
        layout: 'l1',
      }),
    )
  })

  it('says why an event cannot be created while the layout is not confirmed', async () => {
    mockApi({
      ...base,
      'GET /admin/price-templates': () => ({ json: [] }),
      'GET /admin/events': () => ({ json: [] }),
      'GET /admin/venues': () => ({ json: tree() }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
    expect(await screen.findByText(/confirm one of its layouts/)).toBeInTheDocument()
    expect(screen.getByLabelText('Room')).toHaveDisplayValue('Room 0')
    expect(screen.getByLabelText('Layout')).toHaveDisplayValue('No confirmed layout')
  })

  it('shows prices in the tenant currency, warnings on drafts, and publishes', async () => {
    let published = false
    const calls = mockApi({
      ...base,
      'GET /admin/price-templates': () => ({ json: [] }),
      'GET /admin/events': () => ({
        json: [
          event(
            published
              ? [
                  occurrence({
                    status: 'published',
                    sale_status: 'on_sale',
                    problems: [],
                    clashes: [],
                  }),
                ]
              : [occurrence()],
          ),
        ],
      }),
      'GET /admin/venues': () => ({ json: tree() }),
      'POST /admin/occurrences/o1/publish': () => {
        published = true
        return { json: {} }
      },
      'POST /admin/occurrences/o1/pause': () => ({ json: {} }),
      'POST /admin/occurrences/o1/unpublish': () => ({ json: {} }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Gala' }))

    expect(await screen.findByText('Rs. 50.00')).toBeInTheDocument()
    expect(screen.getByText('Front')).toBeInTheDocument()
    expect(screen.getByText(/No price is set for: Back/)).toBeInTheDocument()
    expect(screen.getByText(/room is already used/)).toBeInTheDocument()
    // 18:00 UTC is 23:30 in Colombo; dates are grouped under their day.
    expect(screen.getByText(/23:30 to/)).toBeInTheDocument()
    expect(screen.getByText(/Friday,? 1 February 2030/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    expect(await screen.findByRole('button', { name: 'Pause sales' })).toBeInTheDocument()
    expect(screen.getByText(/On sale/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Pause sales' }))
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/occurrences/o1/pause')).toBe(true),
    )
  })

  it('offers resume for paused dates, adds prices and dates, and shows server refusals', async () => {
    const calls = mockApi({
      ...base,
      'GET /admin/price-templates': () => ({ json: [] }),
      'GET /admin/events': () => ({
        json: [
          event([
            occurrence({ status: 'paused', sale_status: 'paused', problems: [], clashes: [] }),
          ]),
        ],
      }),
      'GET /admin/venues': () => ({ json: tree() }),
      'POST /admin/occurrences/o1/resume': () => ({ status: 400, json: { detail: 'Nope.' } }),
      'POST /admin/events/e1/tiers': () => ({ status: 201, json: {} }),
      'POST /admin/events/e1/occurrences': () => ({ status: 201, json: {} }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Gala' }))

    fireEvent.click(await screen.findByRole('button', { name: 'Resume sales' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Nope.')

    fireEvent.change(screen.getByLabelText('Price name'), { target: { value: 'Back' } })
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '30.5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add price' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'POST /admin/events/e1/tiers')?.body).toEqual({
        name: 'Back',
        amount_minor: 3050,
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Add more dates' }))
    fireEvent.click(screen.getByLabelText(/One date/))
    fireEvent.change(screen.getByLabelText('Starts'), { target: { value: '2030-03-01T10:00' } })
    fireEvent.change(screen.getByLabelText('Ends'), { target: { value: '2030-03-01T12:00' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add date' }))
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/events/e1/occurrences')).toBe(true),
    )
  })
})

describe('dates of an event', () => {
  const open = async (occurrences: object[]) => {
    const calls = mockApi({
      ...base,
      'GET /admin/events': () => ({ json: [event(occurrences as never)] }),
      'GET /admin/events/e1': () => ({ json: event(occurrences as never) }),
      'GET /admin/price-templates': () => ({ json: [] }),
      'GET /admin/venues': () => ({ json: tree() }),
      'PATCH /admin/events/e1': () => ({ json: {} }),
      'DELETE /admin/events/e1/drafts': () => ({ json: { deleted: 2, kept: 0 } }),
      'POST /admin/events/e1/bulk-schedule': () => ({ status: 201, json: {} }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Gala' }))
    await screen.findByRole('heading', { name: 'Added dates' })
    return calls
  }

  it('keeps a long list of dates closed until asked', async () => {
    await open(Array.from({ length: 6 }, (_, i) => occurrence({ id: `o${i}` })))
    expect(screen.queryByRole('button', { name: 'Change time' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show dates' }))
    expect(screen.getAllByRole('button', { name: 'Change time' })).toHaveLength(6)
    fireEvent.click(screen.getByRole('button', { name: 'Hide dates' }))
    expect(screen.queryByRole('button', { name: 'Change time' })).not.toBeInTheDocument()
  })

  it('clears all draft dates after asking', async () => {
    const calls = await open([occurrence({ id: 'o0' }), occurrence({ id: 'o1' })])
    fireEvent.click(screen.getByRole('button', { name: 'Clear drafts (2)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Keep it' }))
    expect(calls.some((c) => c.key === 'DELETE /admin/events/e1/drafts')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Clear drafts (2)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Yes, clear' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Drafts cleared.')
  })

  it('shows when sales open for a date and changes it under Details', async () => {
    const calls = await open([occurrence({ id: 'o0' })])
    expect(screen.getByText(/^Sales open .*2029/)).toBeInTheDocument()
    const saved = () => calls.filter((c) => c.key === 'PATCH /admin/events/e1')
    const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save details' }))

    // Saving other details leaves sales times alone.
    save()
    await waitFor(() => expect(saved()).toHaveLength(1))
    expect(saved()[0].body).not.toHaveProperty('sales_open_at')

    fireEvent.change(screen.getByLabelText('Sales open on'), {
      target: { value: '2029-11-01T10:00' },
    })
    save()
    await waitFor(() => expect(saved()).toHaveLength(2))
    expect(saved()[1].body).toMatchObject({
      sales_open_at: new Date('2029-11-01T10:00').toISOString(),
    })
  })
})

describe("buyer's event page", () => {
  const open = (path: string) => window.history.pushState({}, '', path)
  const id = '11111111-1111-1111-1111-111111111111'

  it('shows one date without a picker, with prices in the tenant currency', async () => {
    open(`/site/events/${id}`)
    mockApi({
      'GET /display-settings': base['GET /display-settings'],
      [`GET /events/${id}`]: () => ({
        json: event([occurrence({ sale_status: 'on_sale', status: undefined })]),
      }),
    })
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Gala' })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: /date/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /23:30/ })).not.toBeInTheDocument()
    expect(screen.getByText(/1 Feb 2030, 23:30/)).toBeInTheDocument()
    expect(
      within(screen.getByRole('list', { name: 'Prices' })).getByText('Rs. 50.00'),
    ).toBeVisible()
    // The staff menu is not on the buyer site; the site's own links are.
    expect(screen.queryByRole('navigation', { name: 'Main menu' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Find my tickets' })).toBeInTheDocument()
    expect((await screen.findAllByText('Riverside')).length).toBeGreaterThan(0)
  })

  it('lets the buyer pick among several dates', async () => {
    open(`/site/events/${id}`)
    const second = occurrence({
      id: 'o2',
      starts_at: '2030-02-02T18:00:00Z',
      sale_status: 'coming_soon',
    })
    mockApi({
      'GET /display-settings': base['GET /display-settings'],
      [`GET /events/${id}`]: () => ({
        json: event([occurrence({ sale_status: 'on_sale' }), second]),
      }),
    })
    render(<App />)
    // Times are listed for one day at a time.
    fireEvent.click(await screen.findByRole('button', { name: /2 February 2030/ }))
    fireEvent.click(await screen.findByRole('button', { name: /2 Feb 2030, 23:30/ }))
    expect(await screen.findByText(/not on sale yet/)).toBeInTheDocument()
  })

  it('says so when the event is not available', async () => {
    open(`/site/events/${id}`)
    mockApi({
      'GET /display-settings': base['GET /display-settings'],
      [`GET /events/${id}`]: () => ({ status: 404 }),
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('This event is not available.')
  })
})

describe('buyer home page', () => {
  const gala = {
    id: '11111111-1111-1111-1111-111111111111',
    name: 'Gala Night',
    description: 'A night out',
    image_url: '',
    sales_open_at: null,
    default_layout_id: 'l1',
    tiers: [
      { id: 't1', name: 'Front', amount_minor: 5000, amount_display: 'Rs. 50.00' },
      { id: 't2', name: 'Child', amount_minor: 2000, amount_display: 'Rs. 20.00' },
    ],
    section_prices: {},
    occurrences: [
      occurrence({ sale_status: 'on_sale', status: undefined }),
      occurrence({ id: 'o2', starts_at: '2030-02-02T18:00:00Z', sale_status: 'on_sale' }),
    ],
  }

  it('lists events as cards with the lowest price and a link', async () => {
    window.history.pushState({}, '', '/site')
    mockApi({
      'GET /display-settings': () => ({
        json: { tenant_name: 'Riverside', time_zone: 'Asia/Colombo', live: false },
      }),
      'GET /events': () => ({ json: [gala] }),
    })
    render(<App />)
    const card = await screen.findByRole('link', { name: 'Gala Night' })
    expect(card).toHaveAttribute('href', `/site/events/${gala.id}`)
    expect(within(card).queryByText(/more date/)).not.toBeInTheDocument()
    expect(within(card).getByText('From Rs. 20.00')).toBeInTheDocument()
    expect(within(card).getByText('On sale')).toBeInTheDocument()
    expect(within(card).queryByText(/Sales open/)).not.toBeInTheDocument()
    // Not live yet: the site says payments are only tests.
    expect(screen.getByRole('note')).toHaveTextContent('payments here are tests')
  })

  it('shows a coming-soon event without a way to open or book it', async () => {
    window.history.pushState({}, '', '/site')
    const soon = (id: string, opens: string) =>
      occurrence({ id, sale_status: 'coming_soon', public_sales_open_at: opens })
    mockApi({
      'GET /display-settings': () => ({ json: { tenant_name: 'R', time_zone: 'UTC' } }),
      'GET /events': () => ({
        json: [
          {
            ...gala,
            occurrences: [soon('o1', '2029-12-20T09:00:00Z'), soon('o2', '2029-12-05T09:00:00Z')],
          },
        ],
      }),
    })
    render(<App />)
    // The earliest opening of its dates.
    expect(await screen.findByText(/^Sales open 5 Dec 2029/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Gala Night' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Gala Night' })).not.toBeInTheDocument()
  })

  it('offers no dates or seats at the address of a coming-soon event', async () => {
    window.history.pushState({}, '', `/site/events/${gala.id}`)
    const soon = occurrence({
      sale_status: 'coming_soon',
      public_sales_open_at: '2029-12-05T09:00:00Z',
    })
    mockApi({
      'GET /display-settings': () => ({ json: { tenant_name: 'R', time_zone: 'UTC' } }),
      [`GET /events/${gala.id}`]: () => ({ json: { ...gala, occurrences: [soon] } }),
    })
    render(<App />)
    expect(await screen.findByRole('status')).toHaveTextContent('Sales open 5 Dec 2029')
    expect(screen.queryByRole('region', { name: 'Date and time' })).not.toBeInTheDocument()
  })

  it('says so when nothing is on sale, and when the events cannot be loaded', async () => {
    window.history.pushState({}, '', '/site')
    mockApi({
      'GET /display-settings': () => ({
        json: { tenant_name: 'Riverside', time_zone: 'UTC', live: true },
      }),
      'GET /events': () => ({ json: [] }),
    })
    const { unmount } = render(<App />)
    expect(await screen.findByText(/no events on sale right now/)).toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    unmount()

    mockApi({ 'GET /display-settings': () => ({ json: { tenant_name: 'R', time_zone: 'UTC' } }) })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the events')
  })

  it('keeps the staff dashboard at the main address', async () => {
    window.history.pushState({}, '', '/')
    mockApi({ 'GET /auth/me': () => ({ status: 403, json: { detail: 'no' } }) })
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })
})
