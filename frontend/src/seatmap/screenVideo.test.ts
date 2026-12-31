import { describe, expect, it } from 'vitest'

import { coverUv } from './screenVideo'

describe('coverUv', () => {
  it('cuts the top and bottom of a video taller than the screen', () => {
    expect(coverUv(0, 0, 2, 1)).toEqual([0, 0.25])
    expect(coverUv(1, 1, 2, 1)).toEqual([1, 0.75])
  })

  it('cuts the sides of a video wider than the screen', () => {
    expect(coverUv(0, 0, 1, 2)).toEqual([0.25, 0])
    expect(coverUv(1, 1, 1, 2)).toEqual([0.75, 1])
  })
})
