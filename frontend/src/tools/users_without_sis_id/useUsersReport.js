/**
 * useUsersReport — manages users_without_sis_id job lifecycle.
 *
 * Backend contract (see tools/users_without_sis_id/routes.py):
 *   POST   /api/users_without_sis_id             → { job_id }
 *   GET    /api/users_without_sis_id/{id}/stream → SSE events
 *   GET    /api/users_without_sis_id/{id}/rows   → completed rows
 *   GET    /api/users_without_sis_id/{id}/download → Excel report
 *   DELETE /api/users_without_sis_id/{id}        → request cancellation
 *
 * One event type beyond the usual set: "warning", emitted when none of
 * the scanned users have an SIS ID at all (a strong signal the token
 * lacks permission to read them). Surfaced via stats.permission_warning
 * once the run completes, not as a separate piece of state — the
 * ProgressView reads it straight off the final stats. The same goes for
 * users whose Logins lookup failed: they arrive as stats.unverified.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/users_without_sis_id'

/** The page's four lifecycle states; UsersPage picks what to show from these. */
export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Turn a FastAPI error `detail` into display text. Pydantic 422s send an array
 * of `{ msg }` objects, which React can't render directly, so their messages are joined.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (Array.isArray(detail)) return detail.map(d => d?.msg || String(d)).join(' ')
  return String(detail)
}

/**
 * Own the whole job lifecycle for the page: start the run, follow its SSE stream,
 * load the rows when it finishes, and expose abort/reset and the download link.
 */
export function useUsersReport() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Close any open stream and return every piece of state to its starting value. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ completed: 0, total: 0, pct: 0, desc: '' })
    setStats(null)
    setRows([])
    setError(null)
  }, [])

  /**
   * POST the form, then listen on the job's stream. A 422 goes back to the form via
   * setFormError; any other failure puts the page in the ERROR state.
   */
  const startReport = useCallback(async (formData, setFormError) => {
    reset()
    setState(JOB_STATE.RUNNING)

    try {
      const res = await fetch(API_BASE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(formData),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        const msg = formatDetail(err.detail) || 'Failed to start report'
        if (res.status === 422 && setFormError) {
          setFormError(msg)
          setState(JOB_STATE.IDLE)
          return
        }
        throw new Error(msg)
      }
      const { job_id } = await res.json()
      setJobId(job_id)

      const es = new EventSource(`${API_BASE}/${job_id}/stream`)
      esRef.current = es

      /** Route each server event to the matching state update. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress({ completed: 0, total: 0, pct: 0, desc: data.message || 'Starting...' })
        }
        else if (event.type === 'progress') {
          setProgress({
            completed: data.completed,
            total: data.total,
            pct: data.pct,
            desc: data.desc || '',
          })
        }
        else if (event.type === 'warning') {
          // Surfaced via stats.permission_warning once the run completes;
          // nothing to do here beyond letting it pass through.
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          const result = data.result || {}
          setStats(result.stats || null)
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(r => {
              if (!r.ok) throw new Error(`Failed to load results (HTTP ${r.status})`)
              return r.json()
            })
            .then(rowsPayload => {
              setRows(rowsPayload)
              setState(JOB_STATE.COMPLETE)
            })
            .catch(err => {
              setError(err.message)
              setState(JOB_STATE.ERROR)
            })
        }
        else if (event.type === 'error') {
          es.close()
          esRef.current = null
          setError(data.error || 'An unexpected error occurred.')
          setState(JOB_STATE.ERROR)
        }
        else if (event.type === 'cancelled') {
          es.close()
          esRef.current = null
          setError('Report cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** A dropped stream connection ends the run in the ERROR state. */
      es.onerror = () => {
        if (esRef.current) { esRef.current.close(); esRef.current = null }
        setError('Connection to server lost.')
        setState(JOB_STATE.ERROR)
      }

    } catch (err) {
      setError(err.message)
      setState(JOB_STATE.ERROR)
    }
  }, [reset])

  /** Ask the server to cancel the running job; the stream then reports the cancellation. */
  const abortReport = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch (e) {
      // ignore — SSE will surface the cancellation event
    }
  }, [jobId])

  const downloadUrl = jobId ? `${API_BASE}/${jobId}/download` : null

  return {
    state, jobId, progress, stats, rows, error,
    startReport, abortReport, reset, downloadUrl,
  }
}
