import {
  AbstractMesh,
  Color3,
  Material,
  Scene,
  StandardMaterial,
  Vector3,
  VertexBuffer,
  VideoTexture,
} from '@babylonjs/core'

/** The surface the video is drawn on, found by its material's name. */
const SCREEN = /screen/i

export interface ScreenVideo {
  /** Start (or restart) the video. Rejects when the file cannot be loaded or played. */
  play(): Promise<void>
  /** Take the video off the screen. */
  stop(): void
  setMuted(muted: boolean): void
}

/** The meshes that make up the model's screen; empty when the model has none. */
export function screenMeshes(scene: Scene): AbstractMesh[] {
  return scene.meshes.filter(
    (mesh) => SCREEN.test(mesh.material?.name ?? '') && mesh.getTotalVertices() > 0,
  )
}

/**
 * Where a point of the screen reads from the video, so that the picture covers the whole screen
 * without being stretched: whatever does not fit is cut off equally on both sides.
 *
 * @param u Position across the screen, 0 to 1.
 * @param v Position up the screen, 0 to 1.
 * @param screen The screen's width divided by its height.
 * @param video The video's width divided by its height.
 */
export function coverUv(u: number, v: number, screen: number, video: number): [number, number] {
  const across = Math.min(1, screen / video)
  const up = Math.min(1, video / screen)
  return [0.5 + (u - 0.5) * across, 0.5 + (v - 0.5) * up]
}

/**
 * Lay the video flat over the screen. Models need not carry usable texture coordinates, so
 * they are worked out from where each corner of the screen is.
 */
function mapOnto(meshes: AbstractMesh[], videoShape: number) {
  const points = meshes.map((mesh) => {
    const world = mesh.computeWorldMatrix(true)
    const data = mesh.getVerticesData(VertexBuffer.PositionKind) ?? []
    return Array.from({ length: data.length / 3 }, (_, i) =>
      Vector3.TransformCoordinates(Vector3.FromArray(data, i * 3), world),
    )
  })
  const all = points.flat()
  const xs = all.map((p) => p.x)
  const ys = all.map((p) => p.y)
  const [left, bottom] = [Math.min(...xs), Math.min(...ys)]
  const [width, height] = [Math.max(...xs) - left, Math.max(...ys) - bottom]
  meshes.forEach((mesh, index) => {
    const uvs = points[index].flatMap((p) =>
      coverUv((p.x - left) / width, (p.y - bottom) / height, width / height, videoShape),
    )
    mesh.setVerticesData(VertexBuffer.UVKind, uvs, false)
  })
}

/**
 * Play a video file on the model's screen. The file is only fetched once ``play`` is called.
 * It starts muted, which browsers require and buyers expect.
 *
 * @param scene The scene holding the model.
 * @param url Where the video file is; its host must let other sites load it.
 * @returns The controls, or null when the model has no screen.
 */
export function createScreenVideo(scene: Scene, url: string): ScreenVideo | null {
  const meshes = screenMeshes(scene)
  if (meshes.length === 0) return null
  const before: (Material | null)[] = meshes.map((mesh) => mesh.material)
  let video: HTMLVideoElement | null = null
  let texture: VideoTexture | null = null
  let material: StandardMaterial | null = null
  let muted = true

  function stop() {
    meshes.forEach((mesh, i) => (mesh.material = before[i]))
    material?.dispose()
    texture?.dispose()
    if (video) {
      video.pause()
      video.removeAttribute('src')
      video.load() // stops any download still running
    }
    video = texture = material = null
  }

  return {
    async play() {
      stop()
      const element = document.createElement('video')
      element.crossOrigin = 'anonymous' // the 3D engine may only draw files shared this way
      element.muted = muted
      element.loop = true
      element.playsInline = true
      element.src = url
      video = element
      await element.play()
      if (video !== element) return // stopped, or started again, while loading
      mapOnto(meshes, element.videoWidth / element.videoHeight || 16 / 9)
      texture = new VideoTexture('promo', element, scene, false, false)
      // Its own material, unaffected by the room's lights: a screen gives off its own picture.
      material = new StandardMaterial('promo', scene)
      material.disableLighting = true
      material.diffuseColor = Color3.Black()
      material.emissiveTexture = texture
      material.backFaceCulling = false
      for (const mesh of meshes) mesh.material = material
    },
    stop,
    setMuted(value) {
      muted = value
      if (video) video.muted = value
    },
  }
}
