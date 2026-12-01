// Test helpers for forms that use the shared TermPicker.
import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

/** The term list the fake /terms endpoints return: newest first, as the server sends it. */
export const TEST_TERMS = [
  { id: 122, name: 'Spring 2027', start_at: '2027-01-10T00:00:00Z' },
  { id: 120, name: 'Fall 2026', start_at: '2026-08-20T00:00:00Z' },
  { id: 117, name: 'Spring 2026', start_at: '2026-01-10T00:00:00Z' },
]

/** A fetch response object with the given JSON body. */
export function jsonResponse(body, { ok = true, status = ok ? 200 : 500 } = {}) {
  return { ok, status, json: async () => body }
}

/**
 * Stubs fetch so any URL ending in /terms (with or without ?account_id=)
 * answers with `terms`, and everything else goes to `other(url, init)`.
 * Pass `terms: null` to make the term list fail. Returns the mock.
 */
export function stubFetchWithTerms({ terms = TEST_TERMS, other } = {}) {
  const fetchMock = vi.fn((url, init) => {
    if (/\/terms(\?|$)/.test(String(url))) {
      return Promise.resolve(terms === null ? jsonResponse({}, { ok: false }) : jsonResponse(terms))
    }
    return other ? other(url, init) : Promise.resolve(jsonResponse({}))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Waits for the term list to load, then picks `termName` in the picker labelled `label`. */
export async function pickTerm(termName, label = 'Term') {
  await screen.findByRole('option', { name: termName })
  await userEvent.selectOptions(screen.getByLabelText(label), termName)
}
