import { Color3, HemisphericLight, NullEngine, PBRMaterial, Scene, Vector3 } from '@babylonjs/core'
import { describe, expect, it } from 'vitest'

import { createHouseLights } from './houseLights'

/** A scene with a screen, a lamp, an exit sign and a plain wall. */
function room() {
  const scene = new Scene(new NullEngine())
  const main = new HemisphericLight('main', Vector3.Up(), scene)
  main.intensity = 1.3
  const screen = new PBRMaterial('Screen', scene)
  const lamp = new PBRMaterial('Downlight', scene)
  const wall = new PBRMaterial('Wall', scene)
  const exit = new PBRMaterial('Exit sign', scene)
  lamp.emissiveIntensity = 4
  lamp.emissiveColor = new Color3(0, 0, 1)
  lamp.albedoColor = new Color3(0, 0, 1)
  const lights = createHouseLights(scene, main, new Vector3(0, 0, -1))
  return { main, screen, lamp, wall, exit, lights }
}

describe('house lights', () => {
  it('leaves only the screen and a faint exit sign lit', () => {
    const { main, screen, lamp, wall, exit, lights } = room()
    lights.setDark(true)
    expect(main.intensity).toBe(0)
    expect(lamp.emissiveIntensity).toBe(0)
    expect(exit.emissiveIntensity).toBeCloseTo(0.25)
    expect(screen.emissiveColor.r).toBeGreaterThan(0.7)
    expect(lamp.albedoColor.b).toBe(0)
    expect(wall.albedoColor.b).toBe(1)
  })

  it('puts everything back when the lights come on again', () => {
    const { main, screen, lamp, lights } = room()
    lights.setDark(true)
    lights.setDark(false)
    expect(main.intensity).toBeCloseTo(1.3)
    expect(lamp.emissiveIntensity).toBeCloseTo(4)
    expect(lamp.albedoColor.b).toBeCloseTo(1)
    expect(screen.emissiveColor.r).toBeCloseTo(0)
  })
})
