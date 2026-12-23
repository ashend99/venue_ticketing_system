import '@testing-library/jest-dom/vitest'
import { afterEach, beforeEach } from 'vitest'

// The screens keep their place in the address, so each test starts from the home address.
afterEach(() => {
  window.location.hash = ''
})

// Staff screens live at the main address; tests of the buyer pages set their own /site address.
beforeEach(() => {
  window.history.pushState({}, '', '/')
})
