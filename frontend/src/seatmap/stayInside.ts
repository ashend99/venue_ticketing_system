/**
 * Keeps the turning view inside a room. The camera circles a point; as it nears a wall or the
 * ceiling it moves closer to that point, and moves back out when there is room again.
 */

type Point = [number, number, number]

/** The space the camera may be in, as two opposite corners. */
export interface Bounds {
  min: Point
  max: Point
}

/**
 * How far from `target` the camera can be, looking from these angles, before it leaves `bounds`.
 * The angles are those of an orbiting camera: `alpha` around the up axis, `beta` down from it.
 */
export function radiusThatFits(target: Point, alpha: number, beta: number, bounds: Bounds) {
  // The direction from the target out to the camera.
  const out = [Math.cos(alpha) * Math.sin(beta), Math.cos(beta), Math.sin(alpha) * Math.sin(beta)]
  let radius = Infinity
  out.forEach((step, axis) => {
    if (Math.abs(step) < 1e-6) return // moving along this wall, never into it
    const edge = step > 0 ? bounds.max[axis] : bounds.min[axis]
    radius = Math.min(radius, (edge - target[axis]) / step)
  })
  return radius
}
