import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'

import { api, ApiError } from '../api'
import type { LayoutSummary, VenueTree } from '../types'

/** Places, rooms and layouts. A level with only one choice is not shown. */
export default function LayoutsScreen() {
  const [tree, setTree] = useState<VenueTree | null>(null)
  const [placeName, setPlaceName] = useState('')
  const [roomName, setRoomName] = useState('')
  const [layoutName, setLayoutName] = useState('')
  const [seatText, setSeatText] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const fail = (caught: unknown) =>
    setError(caught instanceof ApiError ? caught.message : 'Could not load layouts.')
  const load = useCallback(() => api<VenueTree>('GET', '/admin/venues').then(setTree, fail), [])

  useEffect(() => {
    void load()
  }, [load])

  async function attempt(run: () => Promise<unknown>, done: string) {
    setError('')
    setMessage('')
    try {
      await run()
      setMessage(done)
    } catch (caught) {
      fail(caught)
    }
    await load()
  }

  const locations = tree?.locations ?? []
  const firstRoom = locations[0]?.rooms[0]

  function addPlaceAndRoom(event: FormEvent) {
    event.preventDefault()
    void attempt(async () => {
      const locationId =
        locations[0]?.id ??
        (await api<{ id: string }>('POST', '/admin/locations', { name: placeName || roomName })).id
      await api('POST', '/admin/rooms', { location: locationId, name: roomName })
    }, 'Room added.')
  }

  function addLayout(event: FormEvent) {
    event.preventDefault()
    if (!firstRoom) return
    void attempt(
      () => api('POST', '/admin/layouts', { room: firstRoom.id, name: layoutName }),
      'Layout added.',
    )
  }

  function saveSeats(layout: LayoutSummary) {
    let parsed: unknown
    try {
      parsed = JSON.parse(seatText[layout.id] ?? '')
    } catch {
      setError('The seat list is not valid JSON.')
      return
    }
    void attempt(() => api('PUT', `/admin/layouts/${layout.id}/seats`, parsed), 'Seats saved.')
  }

  return (
    <section>
      <h1>Layouts</h1>
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}

      {locations.map((location) => (
        <div key={location.id}>
          {tree?.levels.show_locations && <h2>{location.name}</h2>}
          {location.rooms.map((room) => (
            <div key={room.id}>
              {(tree?.levels.show_rooms || tree?.levels.show_locations) && <h3>{room.name}</h3>}
              <ul>
                {room.layouts.map((layout) => (
                  <li key={layout.id}>
                    <strong>{layout.name}</strong> — {layout.seat_count} seats
                    {layout.out_of_service_count > 0 &&
                      `, ${layout.out_of_service_count} out of service`}
                    {layout.accepted ? ' · accepted' : ' · not accepted yet'}
                    {layout.locked && ' · in use (editing makes a copy)'}
                    <div>
                      <textarea
                        aria-label={`Seat list for ${layout.name}`}
                        value={seatText[layout.id] ?? ''}
                        onChange={(e) => setSeatText({ ...seatText, [layout.id]: e.target.value })}
                      />
                      <button type="button" onClick={() => saveSeats(layout)}>
                        Save seat list
                      </button>
                      {!layout.accepted && layout.seat_count > 0 && (
                        <button
                          type="button"
                          onClick={() =>
                            void attempt(
                              () => api('POST', `/admin/layouts/${layout.id}/accept`),
                              'Layout accepted.',
                            )
                          }
                        >
                          Accept layout
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() =>
                          void attempt(
                            () => api('POST', `/admin/layouts/${layout.id}/copy`),
                            'Layout copied.',
                          )
                        }
                      >
                        Copy
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      ))}

      {!firstRoom ? (
        <form onSubmit={addPlaceAndRoom}>
          <h2>Add your first room</h2>
          {locations.length === 0 && (
            <label>
              Place name
              <input value={placeName} onChange={(e) => setPlaceName(e.target.value)} />
            </label>
          )}
          <label>
            Room name
            <input value={roomName} onChange={(e) => setRoomName(e.target.value)} required />
          </label>
          <button type="submit">Add room</button>
        </form>
      ) : (
        <form onSubmit={addLayout}>
          <h2>Add a layout</h2>
          <label>
            Layout name
            <input value={layoutName} onChange={(e) => setLayoutName(e.target.value)} required />
          </label>
          <button type="submit">Add layout</button>
        </form>
      )}
    </section>
  )
}
