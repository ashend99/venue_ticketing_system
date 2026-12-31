import { describe, expect, it } from 'vitest'

import { radiusThatFits } from './stayInside'

const bounds = { min: [-10, 0, -30], max: [10, 12, 6] } as const
const fits = (alpha: number, beta: number) =>
  radiusThatFits([0, 2, -10], alpha, beta, {
    min: [...bounds.min],
    max: [...bounds.max],
  })

describe('radiusThatFits', () => {
  it('reaches the wall the camera is facing away from', () => {
    expect(fits(Math.PI / 2, Math.PI / 2)).toBeCloseTo(16) // back wall
    expect(fits(-Math.PI / 2, Math.PI / 2)).toBeCloseTo(20) // front wall
    expect(fits(0, Math.PI / 2)).toBeCloseTo(10) // side wall
  })

  it('stops at the ceiling when looking from above', () => {
    expect(fits(Math.PI / 2, 0)).toBeCloseTo(10)
  })
})
