/**
 * What is drawn over the seats in the 3D view: a yellow light beam for the hovered and picked
 * seats, a grey plate on seats that are taken, and an unseen target on every seat for the pointer.
 */
import {
  Color3,
  Constants,
  Mesh,
  MeshBuilder,
  Scene,
  StandardMaterial,
  TransformNode,
  VertexBuffer,
} from '@babylonjs/core'

const YELLOW = new Color3(1, 0.82, 0.2)
const BEAM_HEIGHT = 4.2

/** A material that shows its own colour, whatever light falls on it. */
function flatMaterial(scene: Scene, name: string, colour: Color3, alpha: number) {
  const material = new StandardMaterial(name, scene)
  material.emissiveColor = colour
  material.disableLighting = true
  material.alpha = alpha
  material.backFaceCulling = false
  return material
}

/**
 * A light falling on one seat: a cone that fades out upwards and a glow on the cushion.
 * Move the returned node to the seat's position. `strength` is from 0 to 1.
 */
export function createSeatLight(
  scene: Scene,
  name: string,
  strength: number,
  parent: TransformNode,
): TransformNode {
  const light = new TransformNode(name, scene)
  light.parent = parent

  const beam = MeshBuilder.CreateCylinder(
    `${name}-beam`,
    { height: BEAM_HEIGHT, diameterTop: 0.22, diameterBottom: 0.86, cap: Mesh.NO_CAP },
    scene,
  )
  // Fade from solid at the seat to nothing at the top.
  const positions = beam.getVerticesData(VertexBuffer.PositionKind) ?? []
  const colours: number[] = []
  for (let i = 0; i < positions.length; i += 3) {
    colours.push(1, 1, 1, 0.5 - positions[i + 1] / BEAM_HEIGHT)
  }
  beam.setVerticesData(VertexBuffer.ColorKind, colours)
  beam.hasVertexAlpha = true
  beam.position.y = BEAM_HEIGHT / 2 - 0.1

  const glow = MeshBuilder.CreateDisc(`${name}-glow`, { radius: 0.36, tessellation: 32 }, scene)
  glow.rotation.x = Math.PI / 2
  glow.position.y = 0.02

  for (const [mesh, alpha] of [
    [beam, strength],
    [glow, strength * 0.8],
  ] as const) {
    const material = flatMaterial(scene, `${mesh.name}-material`, YELLOW, alpha)
    // Added to what is behind, like real light, rather than painted over it.
    material.alphaMode = Constants.ALPHA_ADD
    material.disableDepthWrite = true
    mesh.material = material
    mesh.parent = light
    mesh.isPickable = false
  }
  return light
}

/** The unseen shape around a chair that the pointer can hit. */
export function createSeatTarget(scene: Scene, seatKey: string): Mesh {
  const target = MeshBuilder.CreateBox(
    `target-${seatKey}`,
    { width: 0.52, height: 0.8, depth: 0.55 },
    scene,
  )
  target.isVisible = false
  target.metadata = { seatKey }
  return target
}

/** The grey plate that marks a taken seat. Make instances of it, one per taken seat. */
export function createTakenPlate(scene: Scene): Mesh {
  const plate = MeshBuilder.CreateBox('taken', { width: 0.5, height: 0.08, depth: 0.5 }, scene)
  plate.material = flatMaterial(scene, 'taken-material', new Color3(0.55, 0.57, 0.6), 1)
  plate.isPickable = false
  plate.isVisible = false // only its instances are drawn
  return plate
}
