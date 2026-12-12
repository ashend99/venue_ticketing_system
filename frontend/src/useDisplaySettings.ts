import { useEffect, useState } from 'react'

import { api } from './api'
import type { DisplaySettings } from './types'

const FALLBACK: DisplaySettings = { tenant_name: '', time_zone: 'UTC' }

/** The tenant's name and time zone, for showing dates. */
export function useDisplaySettings(): DisplaySettings {
  const [settings, setSettings] = useState<DisplaySettings>(FALLBACK)
  useEffect(() => {
    api<DisplaySettings>('GET', '/display-settings').then(setSettings, () => undefined)
  }, [])
  return settings
}
