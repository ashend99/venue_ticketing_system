import { act, renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { useChosenSeats } from './seatmap/chosenSeats'

const statuses = (letters: string) =>
  new Map([...letters].map((letter, i) => [`A${i + 1}`, letter]))

describe('picked seats', () => {
  it.each(['H', 'S', 'B', 'R', 'O'])('never picks a seat marked %s', (letter) => {
    const { result } = renderHook(() => useChosenSeats(statuses(letter)))
    act(() => result.current.toggle('A1'))
    expect(result.current.chosen).toEqual([])
    expect(result.current.lost).toEqual([])
  })

  it('drops a picked seat that somebody else takes, and lets the pick be undone', () => {
    const { result, rerender } = renderHook((letters) => useChosenSeats(statuses(letters)), {
      initialProps: 'AA',
    })
    act(() => result.current.toggle('A1'))
    act(() => result.current.toggle('A2'))
    rerender('HA')
    expect(result.current.chosen).toEqual(['A2'])
    expect(result.current.lost).toEqual(['A1'])
    act(() => result.current.toggle('A1'))
    expect(result.current.lost).toEqual([])
  })
})
