import {
  ArcRotateCamera,
  Color4,
  Engine,
  FreeCamera,
  HemisphericLight,
  InstancedMesh,
  Mesh,
  Scene,
  TransformNode,
  Vector3,
} from '@babylonjs/core'
import '@babylonjs/loaders/glTF'
import { ImportMeshAsync } from '@babylonjs/core/Loading/sceneLoader'
import { useEffect, useMemo, useRef, useState } from 'react'

import type { LayoutSeat, ModelInfo } from '../types'
import { createHouseLights, type HouseLights } from './houseLights'
import { createFlight } from './seatFlight'
import { createSeatLight, createSeatTarget, createTakenPlate } from './seatLights'
import { radiusThatFits } from './stayInside'

interface Props {
  model: ModelInfo
  seats: LayoutSeat[]
  statusByKey: Map<string, string>
  chosen: string[]
  onToggle: (seatKey: string) => void
  /** The line under the view; the default is for buyers. */
  hint?: string
}

/** True when WebGL can run here; some old phones and locked-down browsers cannot. */
function hasWebGL(): boolean {
  try {
    const canvas = document.createElement('canvas')
    return !!(canvas.getContext('webgl2') || canvas.getContext('webgl'))
  } catch {
    return false
  }
}

/**
 * The 3D venue: the model, with a light beam that follows the pointer from seat to seat. Click a
 * seat to pick or drop it, drag to turn the model, and open "View from seat" to look around from
 * where the seat is.
 */
export default function SeatViewer3D({
  model,
  seats,
  statusByKey,
  chosen,
  onToggle,
  hint = 'Click or tap a seat to pick it. Drag to turn the room.',
}: Props) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const supported = useMemo(() => hasWebGL(), [])
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading')
  const [inSeat, setInSeat] = useState('')
  const [dark, setDark] = useState(false)
  // What the scene needs to reach from React callbacks and effects.
  const world = useRef<{
    scene: Scene
    overview: ArcRotateCamera
    seatCamera: FreeCamera
    flight: ReturnType<typeof createFlight>
    /** The pointer target of every seat, by seat key. */
    targets: Map<string, Mesh>
    /** Parent of the beams and plates, so they can all be hidden at once. */
    overlay: TransformNode
    plate: Mesh
    plates: Map<string, InstancedMesh>
    lights: Map<string, TransformNode>
    house: HouseLights
  } | null>(null)
  const toggle = useRef(onToggle)
  toggle.current = onToggle

  // Build the scene once. It is torn down when the viewer closes.
  useEffect(() => {
    if (!supported || !canvas.current) return
    let disposed = false
    const engine = new Engine(canvas.current, true, { preserveDrawingBuffer: false })
    const scene = new Scene(engine)
    // glTF files use a right-handed system; keeping it means seat positions need no flipping.
    scene.useRightHandedSystem = true
    scene.clearColor = new Color4(0.06, 0.07, 0.1, 1)
    const light = new HemisphericLight('light', new Vector3(0.2, 1, 0.3), scene)
    light.intensity = 1.3

    const o = model.view.overview
    const overview = new ArcRotateCamera(
      'overview',
      o.alpha,
      o.beta,
      o.radius,
      new Vector3(...o.target),
      scene,
    )
    overview.lowerRadiusLimit = o.minRadius
    overview.upperRadiusLimit = o.maxRadius
    overview.wheelDeltaPercentage = 0.02
    overview.attachControl(canvas.current, true)
    overview.minZ = 0.05
    if (o.minBeta != null) overview.lowerBetaLimit = o.minBeta
    if (o.maxBeta != null) overview.upperBetaLimit = o.maxBeta
    // Sliding the view sideways (right-drag) could carry it through a wall.
    overview.panningSensibility = 0
    scene.activeCamera = overview

    // In a model with walls, the camera turns all the way round but comes closer near a wall.
    const bounds = o.bounds
    if (bounds) {
      let wanted = o.radius // the distance the buyer has zoomed to
      let applied = o.radius
      scene.onBeforeRenderObservable.add(() => {
        // Anything that changed the radius since the last frame was the buyer zooming.
        wanted = Math.min(o.maxRadius, Math.max(o.minRadius, wanted + overview.radius - applied))
        const fits = radiusThatFits(o.target, overview.alpha, overview.beta, bounds)
        applied = Math.min(wanted, fits)
        overview.lowerRadiusLimit = Math.min(o.minRadius, applied)
        overview.radius = applied
      })
    }

    // The seat camera never moves; dragging only turns it. Keys are removed so the page's
    // own keys keep working.
    const seatCamera = new FreeCamera('seat', Vector3.Zero(), scene)
    seatCamera.inputs.removeByType('FreeCameraKeyboardMoveInput')
    seatCamera.angularSensibility = 2500
    seatCamera.fov = (75 * Math.PI) / 180
    seatCamera.minZ = 0.03

    const flight = createFlight(scene)
    const overlay = new TransformNode('overlay', scene)
    const plate = createTakenPlate(scene)
    const targets = new Map<string, Mesh>()
    for (const seat of seats) {
      if (seat.x == null || seat.y == null || seat.z == null) continue
      const target = createSeatTarget(scene, seat.seat_key)
      target.position.set(seat.x, seat.y + 0.2, seat.z)
      targets.set(seat.seat_key, target)
    }

    // The beam that follows the pointer. It glides from the last seat to the next.
    const hover = createSeatLight(scene, 'hover', 0.55, overlay)
    hover.setEnabled(false)
    const hoverAt = Vector3.Zero()
    scene.onBeforeRenderObservable.add(() => {
      const step = 1 - Math.exp(-engine.getDeltaTime() / 60)
      Vector3.LerpToRef(hover.position, hoverAt, step, hover.position)
    })

    /** The seat under the pointer, leaving out taken seats. */
    const seatUnderPointer = () => {
      // A predicate replaces Babylon's own isPickable check, so taken seats are excluded here.
      const hit = scene.pick(
        scene.pointerX,
        scene.pointerY,
        (mesh) => !!mesh.metadata?.seatKey && mesh.isPickable,
      )
      return hit?.pickedMesh ?? null
    }
    const stopHover = () => {
      hover.setEnabled(false)
      if (canvas.current) canvas.current.style.cursor = ''
    }

    // We pick seats ourselves, so Babylon need not search the model on every pointer move.
    scene.skipPointerMovePicking = true
    let downAt: { x: number; y: number } | null = null
    scene.onPointerObservable.add((info) => {
      if (info.type === 1) downAt = { x: scene.pointerX, y: scene.pointerY } // pointer down
      if (scene.activeCamera !== overview) return
      if (info.type === 4 && info.event.buttons === 0) {
        // Pointer moving with no button held, so not a drag.
        const seat = seatUnderPointer()
        if (!seat) return stopHover()
        hoverAt.copyFrom(seat.position).y -= 0.2
        if (!hover.isEnabled()) hover.position.copyFrom(hoverAt)
        hover.setEnabled(true)
        if (canvas.current) canvas.current.style.cursor = 'pointer'
      }
      if (info.type !== 32) return // pointer tap
      // A tap (not a drag) on a seat picks or drops it.
      if (downAt && Math.hypot(scene.pointerX - downAt.x, scene.pointerY - downAt.y) > 6) return
      const key = seatUnderPointer()?.metadata?.seatKey as string | undefined
      if (key) toggle.current(key)
    })

    // The screen is at the model's focus point, so its glow comes from that direction.
    const towardsScreen = new Vector3(...model.view.focus).subtract(new Vector3(...o.target))
    const house = createHouseLights(scene, light, towardsScreen)

    world.current = {
      scene,
      overview,
      seatCamera,
      flight,
      targets,
      overlay,
      plate,
      plates: new Map(),
      lights: new Map(),
      house,
    }

    // The mouse wheel zooms the room; without this the page behind scrolls at the same time.
    const surface = canvas.current
    const keepPageStill = (event: WheelEvent) => event.preventDefault()
    surface.addEventListener('wheel', keepPageStill, { passive: false })
    surface.addEventListener('pointerleave', stopHover)

    ImportMeshAsync(model.url, scene).then(
      () => {
        if (disposed) return
        setState('ready')
      },
      () => !disposed && setState('failed'),
    )

    engine.runRenderLoop(() => scene.render())
    const resize = () => engine.resize()
    window.addEventListener('resize', resize)
    return () => {
      disposed = true
      window.removeEventListener('resize', resize)
      surface.removeEventListener('wheel', keepPageStill)
      surface.removeEventListener('pointerleave', stopHover)
      world.current = null
      engine.stopRenderLoop()
      scene.dispose()
      engine.dispose()
    }
    // The scene is built once for this model; seat changes are applied by the effect below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model.url, supported])

  // A beam stays on each picked seat, and a grey plate marks each taken one.
  useEffect(() => {
    const w = world.current
    if (!w) return
    for (const [key, target] of w.targets) {
      const picked = chosen.includes(key)
      const taken = !picked && (statusByKey.get(key) ?? 'A') !== 'A'
      target.isPickable = !taken

      let light = w.lights.get(key)
      if (picked && !light) {
        light = createSeatLight(w.scene, `picked-${key}`, 0.95, w.overlay)
        light.position.copyFrom(target.position).y -= 0.2
        w.lights.set(key, light)
      } else if (!picked && light) {
        light.dispose(false, true)
        w.lights.delete(key)
      }

      let plate = w.plates.get(key)
      if (taken && !plate) {
        plate = w.plate.createInstance(`taken-${key}`)
        plate.position.copyFrom(target.position).y -= 0.15
        plate.parent = w.overlay
        w.plates.set(key, plate)
      }
      plate?.setEnabled(taken)
    }
  }, [statusByKey, chosen, state])

  useEffect(() => {
    world.current?.house.setDark(dark)
  }, [dark, state])

  // Leaving the seat view when its seat is dropped.
  const seatToView = chosen[chosen.length - 1]
  useEffect(() => {
    if (inSeat && !chosen.includes(inSeat)) leaveSeat()
    // leaveSeat only reads refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chosen])

  /** What the active camera sees now, whichever of the three it is. */
  function currentPose() {
    const w = world.current!
    if (w.scene.activeCamera === w.flight.camera) return w.flight.pose()
    const camera = w.scene.activeCamera === w.overview ? w.overview : w.seatCamera
    return {
      position: camera.position.clone(),
      target: camera.getTarget().clone(),
      fov: camera.fov,
    }
  }

  /** Glide down to a seat; the buyer can look around once there. */
  function viewFrom(seatKey: string) {
    const w = world.current
    const target = w?.targets.get(seatKey)
    if (!w || !target) return
    const eye = target.position.clone()
    // The target is centred just above the seat position; the eyes are higher.
    eye.y += model.view.eyeHeight - 0.2
    const focus = new Vector3(...model.view.focus)
    const from = currentPose()
    w.overview.detachControl()
    // Beams and plates would clutter the view, so they are hidden until the buyer goes back.
    w.overlay.setEnabled(false)
    if (canvas.current) canvas.current.style.cursor = ''
    setInSeat(seatKey)
    w.flight.fly(from, { position: eye, target: focus, fov: w.seatCamera.fov }, () => {
      w.seatCamera.position.copyFrom(eye)
      w.seatCamera.setTarget(focus)
      w.scene.activeCamera = w.seatCamera
      w.seatCamera.attachControl(canvas.current, true)
    })
  }

  /** Glide back up to the view of the whole room. */
  function leaveSeat() {
    const w = world.current
    if (!w) return
    const from = currentPose()
    w.seatCamera.detachControl()
    setInSeat('')
    const { overview } = w
    const to = {
      position: overview.position.clone(),
      target: overview.target.clone(),
      fov: overview.fov,
    }
    w.flight.fly(from, to, () => {
      w.scene.activeCamera = overview
      overview.attachControl(canvas.current, true)
      w.overlay.setEnabled(true)
    })
  }

  if (!supported || state === 'failed')
    return (
      <p role="status" className="viewer3d-note">
        The 3D view is not available on this device. Use the 2D map to choose your seats.
      </p>
    )

  return (
    <div className="viewer3d">
      <canvas ref={canvas} aria-label="3D view of the room" />
      {state === 'loading' && <p className="viewer3d-loading">Loading the 3D view…</p>}
      {state === 'ready' && (
        <button
          type="button"
          className="viewer3d-lights"
          aria-pressed={dark}
          onClick={() => setDark(!dark)}
        >
          {dark ? 'Lights on' : 'Lights off'}
        </button>
      )}
      <div className="viewer3d-bar">
        {inSeat ? (
          <>
            <span>Looking from seat {inSeat}. Drag to look around.</span>
            <button type="button" onClick={leaveSeat}>
              Back to the room
            </button>
          </>
        ) : (
          <>
            <span>{hint}</span>
            {seatToView && (
              <button type="button" onClick={() => viewFrom(seatToView)}>
                View from seat {seatToView}
              </button>
            )}
          </>
        )}
      </div>
    </div>
  )
}
