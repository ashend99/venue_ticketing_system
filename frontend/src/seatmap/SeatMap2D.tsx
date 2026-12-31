import type { PublicLayout } from '../types'
import FrontMarker from './FrontMarker'
import { seatMargins, seatRows } from './rows'

interface Props {
  layout: PublicLayout
  /** Availability letter for each seat key: A is free, anything else is not. */
  statusByKey: Map<string, string>
  chosen: string[]
  onToggle: (seatKey: string) => void
}

/**
 * The 2D seat map: each section as rows of seats, with the front of the room at the top.
 * Layouts without row labels show their seats as one wrapped block.
 */
export default function SeatMap2D({ layout, statusByKey, chosen, onToggle }: Props) {
  return (
    <div className="map2d">
      <FrontMarker />
      {layout.sections.map((section) => (
        <fieldset key={section.key}>
          <legend>{section.name}</legend>
          {seatRows(
            layout.seats.filter((seat) => seat.section === section.key),
            layout.seats,
          ).map((group) => (
            <div key={group.row} className="map2d-row">
              {group.row && <span className="map2d-label">{group.row}</span>}
              <span className="map2d-seats">
                {group.seats.map(({ seat, before }, index) => {
                  const free = (statusByKey.get(seat.seat_key) ?? 'A') === 'A'
                  return (
                    <button
                      key={seat.seat_key}
                      type="button"
                      style={seatMargins(
                        before,
                        index === group.seats.length - 1 ? group.after : 0,
                      )}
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
