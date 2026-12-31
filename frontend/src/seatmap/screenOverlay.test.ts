import { describe, expect, it } from 'vitest'

import { bigEnough, quadTransform, viewingDistance, type Point } from './screenOverlay'

/** Where a CSS matrix3d puts a point of the flat box. */
function moved(transform: string, x: number, y: number): number[] {
  const m = transform.slice(9, -1).split(',').map(Number)
  const w = m[3] * x + m[7] * y + m[15]
  return [(m[0] * x + m[4] * y + m[12]) / w, (m[1] * x + m[5] * y + m[13]) / w]
}

describe('screen overlay', () => {
  it('puts each corner of the box on its point, however the screen is slanted', () => {
    const quad: Point[] = [
      [100, 50],
      [500, 80],
      [480, 260],
      [120, 300],
    ]
    const transform = quadTransform(800, 400, quad)
    const corners = [moved(transform, 0, 0), moved(transform, 800, 0)]
    corners.push(moved(transform, 800, 400), moved(transform, 0, 400))
    corners.forEach(([x, y], i) => {
      expect(x).toBeCloseTo(quad[i][0])
      expect(y).toBeCloseTo(quad[i][1])
    })
  })

  it('knows a shape too small for a player', () => {
    const box = (w: number, h: number): Point[] => [
      [0, 0],
      [w, 0],
      [w, h],
      [0, h],
    ]
    expect(bigEnough(box(440, 200))).toBe(true)
    expect(bigEnough(box(190, 80))).toBe(false)
  })

  it('stands back further for a narrow view', () => {
    expect(viewingDistance(10, 4, 1, 1)).toBeGreaterThan(viewingDistance(10, 4, 1, 2))
  })
})
