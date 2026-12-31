import { Color3, HemisphericLight, PBRMaterial, Scene, Vector3 } from '@babylonjs/core'

/** Safety signs stay faintly lit in a real hall; every other lamp goes out. */
const SAFETY_SIGN = /exit/i
/** The share of their brightness that safety signs keep in the dark. */
const SAFETY_GLOW = 0.25

/** The surface that lights up once the room is dark. */
const SCREEN = /screen/i

/** How strongly the screen lights the dark room; higher makes the hall brighter. */
const SCREEN_GLOW = 0.035

/** The colour a lit screen gives off. */
const SCREEN_LIT = new Color3(0.78, 0.8, 0.86)

export interface HouseLights {
  /** Switch to the dark room, or back to the lit one, at once. */
  setDark(dark: boolean): void
}

/**
 * Lights on and off for a room: puts out the main light and every lamp, so that only the screen
 * lights the room. The screen and safety signs are found by material name, so a model without
 * those names simply goes dark.
 *
 * @param scene The scene holding the model.
 * @param main The light that lights the whole room.
 * @param towardsScreen Direction from the seats to the screen; the screen's glow comes from there.
 */
export function createHouseLights(
  scene: Scene,
  main: HemisphericLight,
  towardsScreen: Vector3,
): HouseLights {
  const bright = main.intensity
  const glow = new HemisphericLight('screen-glow', towardsScreen.normalizeToNew(), scene)
  // Nearly white: a blue light would bring the blue strips back out of the dark.
  glow.diffuse = new Color3(0.82, 0.83, 0.86)
  glow.specular = Color3.Black()
  glow.groundColor = Color3.Black()
  glow.intensity = 0

  // What each material looked like with the lights on, noted the first time it is changed.
  const original = new Map<PBRMaterial, { color: Color3; intensity: number; surface: Color3 }>()

  /** Set every light for the room: `t` is 0 when fully lit and 1 when dark. */
  function apply(t: 0 | 1) {
    main.intensity = bright * (1 - t)
    glow.intensity = SCREEN_GLOW * t
    for (const material of scene.materials) {
      if (!(material instanceof PBRMaterial)) continue
      const screen = SCREEN.test(material.name)
      let was = original.get(material)
      if (!was) {
        was = {
          color: material.emissiveColor.clone(),
          intensity: material.emissiveIntensity,
          surface: material.albedoColor.clone(),
        }
        original.set(material, was)
      }
      if (screen) {
        material.emissiveColor = Color3.Lerp(was.color, SCREEN_LIT, t)
        material.emissiveIntensity = was.intensity + (1 - was.intensity) * t
      } else {
        const left = SAFETY_SIGN.test(material.name) ? SAFETY_GLOW : 0
        material.emissiveIntensity = was.intensity * (1 - (1 - left) * t)
        // A lamp that is off must not show its colour either, as a blue strip would under
        // the screen's light. Lamps are the materials that glow with the lights on.
        const lamp = !was.color.equals(Color3.BlackReadOnly)
        if (lamp) material.albedoColor = was.surface.scale(1 - (1 - left) * t)
      }
    }
  }

  return {
    setDark(dark) {
      apply(dark ? 1 : 0)
    },
  }
}
