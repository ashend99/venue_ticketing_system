import { fireEvent, render, screen, waitFor } from '@testing-library/react'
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
  it('shows Setup, Events and Layouts only to people allowed them', async () => {
    mockApi({ ...base, 'GET /auth/me': () => ({ json: makeUser('box_office') }) })
    render(<App />)
    await screen.findByRole('button', { name: 'Approvals' })
    for (const name of ['Setup', 'Events', 'Layouts']) {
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
  locations: Array.from({ length: locations }, (_, i) => ({
    id: `p${i}`,
    name: `Place ${i}`,
    address: '',
    rooms: Array.from({ length: rooms }, (_, j) => ({
      id: `r${j}`,
      name: `Room ${j}`,
      gap_minutes: 0,
      layouts: i === 0 && j === 0 ? [layout] : [],
    })),
  })),
})

describe('layouts screen', () => {
  it('hides place and room names when each has one choice', async () => {
    mockApi({ ...base, 'GET /admin/venues': () => ({ json: tree() }) })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Layouts' }))
    expect(await screen.findByText(/6 seats/)).toHaveTextContent('1 out of service')
    expect(screen.getByText(/editing makes a copy/)).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Place 0' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Room 0' })).not.toBeInTheDocument()
  })

  it('shows places and rooms when there is more than one', async () => {
    mockApi({ ...base, 'GET /admin/venues': () => ({ json: tree(2, 2) }) })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Layouts' }))
    expect(await screen.findByRole('heading', { name: 'Place 1' })).toBeInTheDocument()
    expect(screen.getAllByRole('heading', { name: 'Room 1' }).length).toBeGreaterThan(0)
  })

  it('saves a seat list, accepts and copies a layout', async () => {
    const calls = mockApi({
      ...base,
      'GET /admin/venues': () => ({ json: tree() }),
      'PUT /admin/layouts/l1/seats': () => ({ json: layout }),
      'POST /admin/layouts/l1/accept': () => ({ json: layout }),
      'POST /admin/layouts/l1/copy': () => ({ status: 201, json: layout }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Layouts' }))
    fireEvent.change(await screen.findByLabelText('Seat list for Concert'), {
      target: { value: '{"sections":[],"seats":[]}' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save seat list' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Seats saved.')
    expect(calls.find((c) => c.key === 'PUT /admin/layouts/l1/seats')?.body).toEqual({
      sections: [],
      seats: [],
    })
    fireEvent.click(screen.getByRole('button', { name: 'Accept layout' }))
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/layouts/l1/accept')).toBe(true),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/layouts/l1/copy')).toBe(true),
    )
  })

  it('refuses a seat list that is not valid JSON before calling the server', async () => {
    const calls = mockApi({ ...base, 'GET /admin/venues': () => ({ json: tree() }) })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Layouts' }))
    fireEvent.change(await screen.findByLabelText('Seat list for Concert'), {
      target: { value: 'nope' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save seat list' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('not valid JSON')
    expect(calls.some((c) => c.key.startsWith('PUT'))).toBe(false)
  })

  it('adds a first room and then a layout when nothing exists yet', async () => {
    let rooms = false
    const calls = mockApi({
      ...base,
      'GET /admin/venues': () => ({
        json: rooms ? tree() : { levels: tree().levels, locations: [] },
      }),
      'POST /admin/locations': () => ({ status: 201, json: { id: 'p0' } }),
      'POST /admin/rooms': () => {
        rooms = true
        return { status: 201, json: { id: 'r0' } }
      },
      'POST /admin/layouts': () => ({ status: 201, json: layout }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Layouts' }))
    fireEvent.change(await screen.findByLabelText('Place name'), {
      target: { value: 'Main building' },
    })
    fireEvent.change(screen.getByLabelText('Room name'), { target: { value: 'Hall' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add room' }))
    expect(await screen.findByRole('heading', { name: 'Add a layout' })).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/rooms')?.body).toEqual({
      location: 'p0',
      name: 'Hall',
    })

    fireEvent.change(screen.getByLabelText('Layout name'), { target: { value: 'Concert' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add layout' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'POST /admin/layouts')?.body).toEqual({
        room: 'r0',
        name: 'Concert',
      }),
    )
  })
})

const occurrence = (over = {}) => ({
  id: 'o1',
  room: 'Hall',
  location: 'Main building',
  layout_id: 'l1',
  starts_at: '2030-02-01T18:00:00Z',
  ends_at: '2030-02-01T20:00:00Z',
  sale_status: 'draft',
  status: 'draft',
  problems: [{ code: 'unpriced_sections', message: 'No price is set for: Back.' }],
  clashes: ['x'],
  ...over,
})
const event = (occurrences = [occurrence()], mode = 'single') => ({
  id: 'e1',
  name: 'Gala',
  description: 'A night out',
  image_url: '',
  schedule_mode: mode,
  default_layout_id: 'l1',
  tiers: [{ id: 't1', name: 'Front', amount_minor: 5000, amount_display: 'Rs. 50.00' }],
  section_prices: {},
  occurrences,
})

describe('events screen', () => {
  it('creates an event with the only accepted layout without asking which', async () => {
    const calls = mockApi({
      ...base,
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
    expect(screen.queryByLabelText('Layout')).not.toBeInTheDocument()
    fireEvent.change(await screen.findByLabelText('Event name'), { target: { value: 'Gala' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create event' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'POST /admin/events')?.body).toEqual({
        name: 'Gala',
        layout: 'l1',
      }),
    )
  })

  it('shows prices in the tenant currency, warnings on drafts, and publishes', async () => {
    let published = false
    const calls = mockApi({
      ...base,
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

    expect(await screen.findByText('Front: Rs. 50.00')).toBeInTheDocument()
    expect(screen.getByText(/No price is set for: Back/)).toBeInTheDocument()
    expect(screen.getByText(/room is already used/)).toBeInTheDocument()
    // 18:00 UTC is 23:30 in Colombo.
    expect(screen.getByText(/1 Feb 2030, 23:30/)).toBeInTheDocument()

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
      'GET /admin/events': () => ({
        json: [
          event(
            [occurrence({ status: 'paused', sale_status: 'paused', problems: [], clashes: [] })],
            'multiple',
          ),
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

    fireEvent.change(screen.getByLabelText('Starts'), { target: { value: '2030-03-01T10:00' } })
    fireEvent.change(screen.getByLabelText('Ends'), { target: { value: '2030-03-01T12:00' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add date' }))
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/events/e1/occurrences')).toBe(true),
    )
  })
})

describe("buyer's event page", () => {
  const open = (path: string) => window.history.pushState({}, '', path)
  const id = '11111111-1111-1111-1111-111111111111'

  it('shows one date without a picker, with prices in the tenant currency', async () => {
    open(`/events/${id}`)
    mockApi({
      'GET /display-settings': base['GET /display-settings'],
      [`GET /events/${id}`]: () => ({
        json: event([occurrence({ sale_status: 'on_sale', status: undefined })]),
      }),
    })
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Gala' })).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.getByText(/1 Feb 2030, 23:30/)).toBeInTheDocument()
    expect(screen.getByText('Front: Rs. 50.00')).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    expect(await screen.findByText('Riverside')).toBeInTheDocument()
  })

  it('lets the buyer pick among several dates', async () => {
    open(`/events/${id}`)
    const second = occurrence({
      id: 'o2',
      starts_at: '2030-02-02T18:00:00Z',
      sale_status: 'coming_soon',
    })
    mockApi({
      'GET /display-settings': base['GET /display-settings'],
      [`GET /events/${id}`]: () => ({
        json: event([occurrence({ sale_status: 'on_sale' }), second], 'multiple'),
      }),
    })
    render(<App />)
    const picker = await screen.findByLabelText('Choose a date and time')
    fireEvent.change(picker, { target: { value: 'o2' } })
    expect(await screen.findByText(/Coming soon/)).toBeInTheDocument()
  })

  it('says so when the event is not available', async () => {
    open(`/events/${id}`)
    mockApi({
      'GET /display-settings': base['GET /display-settings'],
      [`GET /events/${id}`]: () => ({ status: 404 }),
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('This event is not available.')
  })
})
