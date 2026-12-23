import type { LayoutSeat, PublicLayout } from '../types'

interface Props {
  layout: PublicLayout
  /** Availability letter for each seat key: A is free, anything else is not. */
  statusByKey: Map<string, string>
  chosen: string[]
  onToggle: (seatKey: string) => void
}

/** Groups a section's seats into rows, keeping the order they came in. */
function rowsOf(seats: LayoutSeat[]): { row: string; seats: LayoutSeat[] }[] {
  const rows: { row: string; seats: LayoutSeat[] }[] = []
  for (const seat of seats) {
    const found = rows.find((r) => r.row === seat.row)
    if (found) found.seats.push(seat)
    else rows.push({ row: seat.row, seats: [seat] })
  }
  return rows
}

/**
 * The 2D seat map: each section as rows of seats, with the front of the room at the top.
 * Layouts without row labels show their seats as one wrapped block.
 */
export default function SeatMap2D({ layout, statusByKey, chosen, onToggle }: Props) {
  return (
    <div className="map2d">
      <p className="map2d-front" aria-hidden="true">
        Front
      </p>
      {layout.sections.map((section) => (
        <fieldset key={section.key}>
          <legend>{section.name}</legend>
          {rowsOf(layout.seats.filter((seat) => seat.section === section.key)).map((group) => (
            <div key={group.row} className="map2d-row">
              {group.row && <span className="map2d-label">{group.row}</span>}
              <span className="map2d-seats">
                {group.seats.map((seat) => {
                  const free = (statusByKey.get(seat.seat_key) ?? 'A') === 'A'
                  return (
                    <button
                      key={seat.seat_key}
                      type="button"
                      aria-pressed={chosen.includes(seat.seat_key)}
                      aria-label={`Seat ${seat.seat_key}${free ? '' : ' unavailable'}`}
                      disabled={!free}
                      onClick={() => onToggle(seat.seat_key)}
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
  )
}
