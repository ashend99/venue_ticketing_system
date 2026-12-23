import { lazy, Suspense, useMemo, useState } from 'react'

import type { PreviewSeat, SeatSet } from '../types'

// The 3D viewer (and the engine behind it) is only downloaded when someone asks for it.
const SeatViewer3D = lazy(() => import('./SeatViewer3D'))

interface Props {
  data: SeatSet
  /** Seat keys the layout leaves out. */
  unused?: Set<string>
  /** Given when seats can be left out or put back; gets one seat or a whole row. */
  onToggle?: (seatKeys: string[]) => void
}

/** Groups a section's seats into rows, keeping the order they came in. */
function rowsOf(seats: PreviewSeat[]): { row: string; seats: PreviewSeat[] }[] {
  const rows: { row: string; seats: PreviewSeat[] }[] = []
  for (const seat of seats) {
    const found = rows.find((r) => r.row === seat.row)
    if (found) found.seats.push(seat)
    else rows.push({ row: seat.row, seats: [seat] })
  }
  return rows
}

/** A room or layout as buyers will see it, on a 2D map or in the 3D view. */
export default function SeatPreview({ data, unused = new Set(), onToggle }: Props) {
  const [view, setView] = useState<'2d' | '3d'>('2d')
  const [looking, setLooking] = useState<string[]>([])
  const model = data.model
  const has3d = !!model && data.seats.some((seat) => seat.x != null)
  const statusByKey = useMemo(
    () => new Map([...unused].map((key) => [key, 'X'] as [string, string])),
    [unused],
  )

  return (
    <div>
      {has3d && (
        <div className="view-toggle" role="group" aria-label="Seat view">
          <button type="button" aria-pressed={view === '2d'} onClick={() => setView('2d')}>
            2D map
          </button>
          <button type="button" aria-pressed={view === '3d'} onClick={() => setView('3d')}>
            3D view
          </button>
        </div>
      )}
      {view === '3d' && model && has3d ? (
        <Suspense fallback={<p>Loading the 3D view…</p>}>
          <SeatViewer3D
            model={model}
            seats={data.seats}
            statusByKey={statusByKey}
            chosen={looking}
            onToggle={(key) => setLooking([key])}
            hint="Tap a seat, then look from it. Grey seats are left out."
          />
        </Suspense>
      ) : (
        <div className="map2d">
          <p className="map2d-front" aria-hidden="true">
            Front
          </p>
          {data.sections.map((section) => (
            <fieldset key={section.key}>
              <legend>{section.name}</legend>
              {rowsOf(data.seats.filter((seat) => seat.section === section.key)).map((group) => (
                <div key={group.row} className="map2d-row">
                  {group.row &&
                    (onToggle ? (
                      <button
                        type="button"
                        className="map2d-label"
                        aria-label={`Row ${group.row}`}
                        onClick={() => onToggle(group.seats.map((seat) => seat.seat_key))}
                      >
                        {group.row}
                      </button>
                    ) : (
                      <span className="map2d-label">{group.row}</span>
                    ))}
                  <span className="map2d-seats">
                    {group.seats.map((seat) => {
                      const left = unused.has(seat.seat_key)
                      return (
                        <button
                          key={seat.seat_key}
                          type="button"
                          className={left ? 'preview-seat left-out' : 'preview-seat'}
                          aria-label={`Seat ${seat.seat_key}${left ? ' left out' : ''}`}
                          disabled={!onToggle}
                          onClick={() => onToggle?.([seat.seat_key])}
                        >
                          {group.row && seat.number ? seat.number : seat.seat_key}
                        </button>
                      )
                    })}
                  </span>
                </div>
              ))}
            </fieldset>
          ))}
        </div>
      )}
    </div>
  )
}
