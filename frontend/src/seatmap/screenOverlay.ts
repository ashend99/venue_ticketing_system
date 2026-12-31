import { Matrix, Scene, Vector3, VertexBuffer } from '@babylonjs/core'

import { screenMeshes } from './screenVideo'

/**
 * Laying a web player (such as YouTube's) over the model's screen. The 3D engine cannot draw
 * another site's player, so it floats above the view and is reshaped to follow the screen.
 */

export type Point = [number, number]

/** The smallest player YouTube allows, in CSS pixels. */
export const SMALLEST_PLAYER = 200

/**
 * The screen's corners in the room: top left, top right, bottom right, bottom left, as seen by
 * the audience. Null when the model has no screen.
 */
export function screenCorners(scene: Scene): Vector3[] | null {
  const points = screenMeshes(scene).flatMap((mesh) => {
    const world = mesh.computeWorldMatrix(true)
    const data = mesh.getVerticesData(VertexBuffer.PositionKind) ?? []
    return Array.from({ length: data.length / 3 }, (_, i) =>
      Vector3.TransformCoordinates(Vector3.FromArray(data, i * 3), world),
    )
  })
  if (points.length === 0) return null
  const xs = points.map((p) => p.x)
  const ys = points.map((p) => p.y)
  const [left, right] = [Math.min(...xs), Math.max(...xs)]
  const [low, high] = [Math.min(...ys), Math.max(...ys)]
  /** The corner of the screen's surface nearest to a corner of the box around it. */
  const nearest = (x: number, y: number) =>
    points.reduce((best, p) =>
      (p.x - x) ** 2 + (p.y - y) ** 2 < (best.x - x) ** 2 + (best.y - y) ** 2 ? p : best,
    )
  return [nearest(left, high), nearest(right, high), nearest(right, low), nearest(left, low)]
}

/**
 * Where the corners appear on the canvas, in CSS pixels. Null when any of them is behind the
 * camera, as the screen then cannot be covered.
 */
export function projectCorners(scene: Scene, corners: Vector3[]): Point[] | null {
  const engine = scene.getEngine()
  const canvas = engine.getRenderingCanvas()
  const camera = scene.activeCamera
  if (!canvas || !camera) return null
  const [width, height] = [engine.getRenderWidth(), engine.getRenderHeight()]
  const viewport = camera.viewport.toGlobal(width, height)
  const out: Point[] = []
  for (const corner of corners) {
    const p = Vector3.Project(corner, Matrix.Identity(), scene.getTransformMatrix(), viewport)
    if (p.z < 0 || p.z > 1) return null
    out.push([(p.x * canvas.clientWidth) / width, (p.y * canvas.clientHeight) / height])
  }
  return out
}

/** True when a player covering this shape would be big enough to be allowed. */
export function bigEnough([tl, tr, br, bl]: Point[]): boolean {
  const length = (a: Point, b: Point) => Math.hypot(b[0] - a[0], b[1] - a[1])
  return (
    Math.min(length(tl, tr), length(bl, br)) >= SMALLEST_PLAYER &&
    Math.min(length(tl, bl), length(tr, br)) >= SMALLEST_PLAYER
  )
}

/**
 * The CSS transform that reshapes a flat box of the given size, placed at the top left, so that
 * its corners land on the four points (in the order of {@link screenCorners}).
 */
export function quadTransform(width: number, height: number, quad: Point[]): string {
  const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = quad
  const [dx1, dx2, sx] = [x1 - x2, x3 - x2, x0 - x1 + x2 - x3]
  const [dy1, dy2, sy] = [y1 - y2, y3 - y2, y0 - y1 + y2 - y3]
  // How much the shape narrows with distance; both are zero for a plain parallelogram.
  const den = dx1 * dy2 - dx2 * dy1
  const g = (sx * dy2 - dx2 * sy) / den
  const h = (dx1 * sy - sx * dy1) / den
  const a = x1 - x0 + g * x1
  const b = x3 - x0 + h * x3
  const d = y1 - y0 + g * y1
  const e = y3 - y0 + h * y3
  const values = [
    [a / width, d / width, 0, g / width],
    [b / height, e / height, 0, h / height],
    [0, 0, 1, 0],
    [x0, y0, 0, 1],
  ]
  return `matrix3d(${values.flat().join(',')})`
}

/**
 * How far to stand in front of the screen so that it nearly fills the view.
 *
 * @param width The screen's width in the room.
 * @param height The screen's height in the room.
 * @param fov The camera's vertical angle of view, in radians.
 * @param shape The view's width divided by its height.
 */
export function viewingDistance(width: number, height: number, fov: number, shape: number): number {
  const tan = Math.tan(fov / 2)
  // 90% of the view across, or 75% of it from top to bottom, leaving room for the buttons.
  return Math.max(width / 2 / (tan * shape * 0.9), height / 2 / (tan * 0.75))
}
