import { describe, expect, it } from 'vitest'

import { seatRows } from './rows'

const seat = (key: string, x?: number) => ({ key, row: key[0], x })
const keys = (rows: ReturnType<typeof seatRows<ReturnType<typeof seat>>>) =>
  rows.map((r) => r.seats.map((s) => s.seat.key))

describe('seatRows', () => {
  it('orders a row from left to right as seen facing the front', () => {
    // Seat 1 has the largest x, so it is on the right.
    const rows = seatRows([seat('A1', 2), seat('A2', 1), seat('A3', 0)])
    expect(keys(rows)).toEqual([['A3', 'A2', 'A1']])
  })

  it('leaves room for an aisle and keeps rows equally wide', () => {
    const rows = seatRows([
      seat('A1', 0),
      seat('A2', 1),
      seat('A3', 3),
      seat('A4', 4),
      seat('B1', 1),
    ])
    expect(rows[0].seats.map((s) => s.before)).toEqual([0, 0, 1, 0])
    expect(rows[1].seats[0].before).toBe(1)
    expect(rows[1].after).toBe(3)
  })

  it('keeps the given order when seats have no position', () => {
    const rows = seatRows([seat('A2'), seat('A1')])
    expect(keys(rows)).toEqual([['A2', 'A1']])
    expect(rows[0].seats[0].before).toBe(0)
  })
})
