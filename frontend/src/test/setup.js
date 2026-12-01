// Vitest setup: adds jest-dom matchers (toBeInTheDocument, toBeDisabled, ...)
// and unmounts rendered components between tests.
import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})
