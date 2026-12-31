import {
  ArcRotateCamera,
  Color3,
  Color4,
  Engine,
  FreeCamera,
  HemisphericLight,
  Mesh,
  MeshBuilder,
  Scene,
  StandardMaterial,
  Vector3,
} from '@babylonjs/core'
import '@babylonjs/loaders/glTF'
import { ImportMeshAsync } from '@babylonjs/core/Loading/sceneLoader'
import { useEffect, useMemo, useRef, useState } from 'react'

import type { LayoutSeat, ModelInfo } from '../types'

interface Props {
  model: ModelInfo
  seats: LayoutSeat[]
  statusByKey: Map<string, string>
  chosen: string[]
  onToggle: (seatKey: string) => void
  /** The line under the view; the default is for buyers. */
  hint?: string
}

type Status = 'free' | 'taken' | 'yours'

/** Show or hide the parts of a model that would block the view from above. */
function showCovers(scene: Scene, names: string[] | undefined, visible: boolean) {
  for (const mesh of scene.meshes) {
    if (names?.some((name) => mesh.name.startsWith(name))) mesh.setEnabled(visible)
  }
}

/** What a seat marker looks like for each state. */
const COLOURS: Record<Status, Color3> = {
  free: new Color3(0.2, 0.75, 0.45),
  taken: new Color3(0.45, 0.47, 0.5),
  yours: new Color3(0.31, 0.27, 0.9),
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
 * The 3D venue: the model with a marker on every seat. Tap a marker to pick or drop a seat, drag
 * to turn the model, and open "View from seat" to look around from where the seat is.
 */
export default function SeatViewer3D({
  model,
  seats,
  statusByKey,
  chosen,
  onToggle,
  hint = 'Tap a seat to pick it. Drag to turn the room.',
}: Props) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const supported = useMemo(() => hasWebGL(), [])
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading')
  const [inSeat, setInSeat] = useState('')
  // What the scene needs to reach from React callbacks and effects.
  const world = useRef<{
    scene: Scene
    overview: ArcRotateCamera
    seatCamera: FreeCamera
    markers: Map<string, Mesh>
    materials: Record<Status, StandardMaterial>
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
    scene.activeCamera = overview

    // The seat camera never moves; dragging only turns it. Keys are removed so the page's
    // own keys keep working.
    const seatCamera = new FreeCamera('seat', Vector3.Zero(), scene)
    seatCamera.inputs.removeByType('FreeCameraKeyboardMoveInput')
    seatCamera.angularSensibility = 2500
    seatCamera.fov = (75 * Math.PI) / 180
    seatCamera.minZ = 0.03

    const materials = Object.fromEntries(
      (Object.keys(COLOURS) as Status[]).map((status) => {
        const material = new StandardMaterial(`seat-${status}`, scene)
        material.emissiveColor = COLOURS[status]
        material.disableLighting = true
        return [status, material]
      }),
    ) as Record<Status, StandardMaterial>

    // One small marker per seat, sitting just above the cushion.
    const markers = new Map<string, Mesh>()
    for (const seat of seats) {
      if (seat.x == null || seat.y == null || seat.z == null) continue
      const marker = MeshBuilder.CreateSphere(`m-${seat.seat_key}`, { diameter: 0.34 }, scene)
      marker.position.set(seat.x, seat.y + 0.55, seat.z)
      marker.metadata = { seatKey: seat.seat_key }
      marker.material = materials.free
      markers.set(seat.seat_key, marker)
    }

    // A tap (not a drag) on a marker picks or drops that seat.
    let downAt: { x: number; y: number } | null = null
    scene.onPointerObservable.add((info) => {
      if (info.type === 1) downAt = { x: scene.pointerX, y: scene.pointerY } // pointer down
      if (info.type !== 32 || scene.activeCamera !== overview) return // pointer tap
      if (downAt && Math.hypot(scene.pointerX - downAt.x, scene.pointerY - downAt.y) > 6) return
      // A predicate replaces Babylon's own isPickable check, so taken seats are excluded here.
      const hit = scene.pick(
        scene.pointerX,
        scene.pointerY,
        (mesh) => !!mesh.metadata?.seatKey && mesh.isPickable,
      )
      const key = hit?.pickedMesh?.metadata?.seatKey as string | undefined
      if (key) toggle.current(key)
    })

    world.current = { scene, overview, seatCamera, markers, materials }

    // The mouse wheel zooms the room; without this the page behind scrolls at the same time.
    const surface = canvas.current
    const keepPageStill = (event: WheelEvent) => event.preventDefault()
    surface.addEventListener('wheel', keepPageStill, { passive: false })

    ImportMeshAsync(model.url, scene).then(
      () => {
        if (disposed) return
        showCovers(scene, model.view.overviewHides, scene.activeCamera === seatCamera)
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
      world.current = null
      engine.stopRenderLoop()
      scene.dispose()
      engine.dispose()
    }
    // The scene is built once for this model; seat changes are applied by the effect below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model.url, supported])

  // Colour the markers: free, taken, or picked by this buyer.
  useEffect(() => {
    const w = world.current
    if (!w) return
    for (const [key, marker] of w.markers) {
      const picked = chosen.includes(key)
      const free = (statusByKey.get(key) ?? 'A') === 'A'
      const status: Status = picked ? 'yours' : free ? 'free' : 'taken'
      marker.material = w.materials[status]
      marker.isPickable = free || picked
      marker.scaling.setAll(picked ? 1.5 : 1)
    }
  }, [statusByKey, chosen, state])

  // Leaving the seat view when its seat is dropped.
  const seatToView = chosen[chosen.length - 1]
  useEffect(() => {
    if (inSeat && !chosen.includes(inSeat)) leaveSeat()
    // leaveSeat only reads refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chosen])

  function viewFrom(seatKey: string) {
    const w = world.current
    const marker = w?.markers.get(seatKey)
    if (!w || !marker) return
    const eye = marker.position.clone()
    // The marker sits above the cushion; the eyes are a little higher.
    eye.y += model.view.eyeHeight - 0.55
    w.seatCamera.position.copyFrom(eye)
    w.seatCamera.setTarget(new Vector3(...model.view.focus))
    w.overview.detachControl()
    w.scene.activeCamera = w.seatCamera
    w.seatCamera.attachControl(canvas.current, true)
    // Markers would clutter the view, so they are hidden until the buyer goes back.
    w.markers.forEach((m) => m.setEnabled(false))
    showCovers(w.scene, model.view.overviewHides, true)
    setInSeat(seatKey)
  }

  function leaveSeat() {
    const w = world.current
    if (!w) return
    w.seatCamera.detachControl()
    w.scene.activeCamera = w.overview
    w.overview.attachControl(canvas.current, true)
    w.markers.forEach((m) => m.setEnabled(true))
    showCovers(w.scene, model.view.overviewHides, false)
    setInSeat('')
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
