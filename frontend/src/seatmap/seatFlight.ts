/**
 * The glide between the view of the whole room and the view from a seat. It has its own camera,
 * which is only active while moving, so the two real cameras keep their own controls.
 */
import { FreeCamera, Scene, Vector3 } from '@babylonjs/core'

const DURATION_MS = 1600

/** Where a camera is, which way it looks and how wide it sees. */
export interface Pose {
  position: Vector3
  target: Vector3
  /** Field of view, in radians. */
  fov: number
}

/** A unit vector from the camera towards what it looks at. */
const direction = (pose: Pose) => pose.target.subtract(pose.position).normalize()

export function createFlight(scene: Scene) {
  const camera = new FreeCamera('flight', Vector3.Zero(), scene)
  camera.inputs.clear()
  camera.minZ = 0.05
  let flight: { from: Pose; to: Pose; elapsed: number; done: () => void } | null = null

  function apply(position: Vector3, look: Vector3, fov: number) {
    camera.position.copyFrom(position)
    camera.setTarget(position.add(look))
    camera.fov = fov
  }

  scene.onBeforeRenderObservable.add(() => {
    if (!flight) return
    const { from, to, done } = flight
    flight.elapsed += scene.getEngine().getDeltaTime()
    const k = Math.min(1, flight.elapsed / DURATION_MS)
    const eased = k * k * (3 - 2 * k) // slow to start and slow to arrive
    apply(
      Vector3.Lerp(from.position, to.position, eased),
      Vector3.Lerp(direction(from), direction(to), eased),
      from.fov + (to.fov - from.fov) * eased,
    )
    if (k >= 1) {
      flight = null
      done()
    }
  })

  return {
    camera,
    /** Where the glide is now, to start another one from the middle of it. */
    pose: (): Pose => ({
      position: camera.position.clone(),
      target: camera.getTarget().clone(),
      fov: camera.fov,
    }),
    /** Move from one pose to another, then call `done`. Jumps if the device asks for less motion. */
    fly(from: Pose, to: Pose, done: () => void) {
      if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
        flight = null
        done()
        return
      }
      apply(from.position, direction(from), from.fov)
      scene.activeCamera = camera
      flight = { from, to, elapsed: 0, done }
    },
  }
}
