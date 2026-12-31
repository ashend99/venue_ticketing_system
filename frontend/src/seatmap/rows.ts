/**
 * Lays seats out for a flat map the way someone facing the front of the room sees them, with the
 * same left and right, and the same aisles, as the 3D view.
 */

interface Placeable {
  row: string
  x?: number | null
}

export interface PlacedSeat<T> {
  seat: T
  /** Empty space to the left of the seat, counted in seat widths: an aisle or a shorter row. */
  before: number
}

export interface SeatRow<T> {
  row: string
  seats: PlacedSeat<T>[]
  /** Empty space after the last seat, so that every row is equally wide. */
  after: number
}

/** Smaller gaps than this are uneven spacing, not an aisle. */
const MIN_GAP = 0.3

/** Groups seats into rows, keeping the order the rows came in. */
function group<T extends Placeable>(seats: T[]): { row: string; seats: T[] }[] {
  const rows = new Map<string, T[]>()
  for (const seat of seats) rows.set(seat.row, [...(rows.get(seat.row) ?? []), seat])
  return [...rows].map(([row, list]) => ({ row, seats: list }))
}

/** The usual distance between neighbouring seats: the middle value of all of them. */
function usualSpacing<T extends Placeable>(rows: { seats: T[] }[]): number {
  const steps = rows
    .flatMap((r) => r.seats.slice(1).map((seat, i) => seat.x! - r.seats[i].x!))
    .filter((step) => step > 0)
    .sort((a, b) => a - b)
  return steps[Math.floor(steps.length / 2)] ?? 0
}

/**
 * Rows of seats for a flat map. When every seat has a position, each row is ordered by it (the
 * front of a room model is its low-z side, so a larger x is further right) and gaps are kept.
 * Without positions the seats stay in the order given.
 *
 * Pass every seat of the room as `all`, so that sections line up with each other.
 */
export function seatRows<T extends Placeable>(seats: T[], all: T[] = seats): SeatRow<T>[] {
  const rows = group(seats)
  const plain = () =>
    rows.map((r) => ({
      row: r.row,
      seats: r.seats.map((seat) => ({ seat, before: 0 })),
      after: 0,
    }))
  // Without row letters the seats are one wrapped block, so positions say nothing useful.
  if (!all.every((seat) => seat.x != null && seat.row)) return plain()

  const sorted = (list: T[]) => [...list].sort((a, b) => a.x! - b.x!)
  const spacing = usualSpacing(group(all).map((r) => ({ seats: sorted(r.seats) })))
  if (!spacing) return plain()
  const left = Math.min(...all.map((seat) => seat.x!))
  const right = Math.max(...all.map((seat) => seat.x!))
  const gap = (width: number) => (width > MIN_GAP ? Math.round(width * 100) / 100 : 0)

  return rows.map((r) => {
    const ordered = sorted(r.seats)
    return {
      row: r.row,
      seats: ordered.map((seat, i) => ({
        seat,
        before: gap(
          i === 0 ? (seat.x! - left) / spacing : (seat.x! - ordered[i - 1].x!) / spacing - 1,
        ),
      })),
      after: gap((right - ordered[ordered.length - 1].x!) / spacing),
    }
  })
}

/** The width of one seat on the map, including the space around it, in pixels. */
export const SEAT_SLOT_PX = 38

/** CSS margins for a seat, from the empty space beside it. */
export function seatMargins(before: number, after: number) {
  return {
    marginLeft: before ? 2 + before * SEAT_SLOT_PX : undefined,
    marginRight: after ? 2 + after * SEAT_SLOT_PX : undefined,
  }
}
