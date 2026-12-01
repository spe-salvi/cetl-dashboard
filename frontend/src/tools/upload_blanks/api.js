/**
 * Small fetch helpers for the Upload Blanks page.
 *
 * Backend contract (see tools/upload_blanks/routes.py):
 *   GET    /api/upload_blanks/terms
 *   GET    /api/upload_blanks/courses?query=&term_id=
 *   GET    /api/upload_blanks/courses/{id}/assignments?query=
 *   GET    /api/upload_blanks/courses/{id}/students?query=
 *   POST   /api/upload_blanks/preview          → who would get a blank (changes nothing)
 *   POST   /api/upload_blanks                  → { job_id }  (writes to Canvas)
 *   GET    /api/upload_blanks/{id}/stream      → SSE events
 *   GET    /api/upload_blanks/{id}/rows        → per-student results
 *   GET    /api/upload_blanks/{id}/download    → Excel report
 *   DELETE /api/upload_blanks/{id}             → cancel
 */

export const API_BASE = '/api/upload_blanks'

/**
 * Turns the server's error `detail` into readable text. Validation errors (422) arrive as a
 * list of objects, which would crash React if shown directly.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map(d => (typeof d === 'string' ? d : d?.msg || '')).filter(Boolean).join(' ')
  }
  return String(detail)
}

/** Fetches JSON, throwing an Error with the server's message when the response isn't OK. */
export async function fetchJSON(path, options) {
  const res = await fetch(path, options)
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(formatDetail(body.detail) || `Request failed (${res.status})`)
  return body
}

/** GET with query parameters (empty values are left out). */
export function getJSON(path, params = {}) {
  const query = new URLSearchParams(
    Object.entries(params).filter(([, v]) => v !== '' && v !== null && v !== undefined),
  ).toString()
  return fetchJSON(query ? `${path}?${query}` : path)
}

/** POST a JSON body. */
export function postJSON(path, body) {
  return fetchJSON(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
}

/** A student's display name, last name first when Canvas has it. */
export const studentLabel = s => s.sortable_name || s.name || '(no name)'

/** A student's secondary line: Canvas ID, SIS ID and login. */
export const studentMeta = s =>
  [`id ${s.id ?? s.student_id}`, s.sis_user_id && `SIS ${s.sis_user_id}`, s.login_id].filter(Boolean).join(' · ')
