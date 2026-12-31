import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './App'
import { startTheme } from './theme'

// Before the first paint, so that a dark dashboard does not flash light.
startTheme()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
