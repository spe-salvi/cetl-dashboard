/**
 * useDeleteInactive — manages delete_inactive job lifecycle.
 *
 * Backend contract (see tools/delete_inactive/routes.py):
 *   GET    /api/delete_inactive/terms            → term list for the dropdown (static, no Canvas call)
 *   POST   /api/delete_inactive                  → { job_id }
 *   GET    /api/delete_inactive/{id}/stream      → SSE events
 *   GET    /api/delete_inactive/{id}/rows        → completed rows
 *   GET    /api/delete_inactive/{id}/rollback    → SIS-import rollback CSV — available for a
 *                                                    dry run too, since it previews exactly
 *                                                    what a real run would target
 *   GET    /api/delete_inactive/{id}/download    → full xlsx audit report
 *   DELETE /api/delete_inactive/{id}             → request cancellation
 *
 * There is no "env" field in the request — this tool permanently deletes
 * Canvas enrollments, so it uses the shared, process-wide CANVAS_ENV switch
 * rather than a per-request live/beta toggle. See routes.py's docstring.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/delete_inactive'

export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Turns a FastAPI error `detail` into one readable string. Route-level
 * checks send a plain string; Pydantic schema validation sends an array
 * of `{ loc, msg }` objects, which can't be rendered directly.
 */
export function formatErrorDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map(d => (typeof d === 'string' ? d : d?.msg))
      .filter(Boolean)
      .join('; ')
  }
  return String(detail)
}

/**
 * Hook that runs one delete_inactive job: POSTs the form, follows the SSE
 * stream into progress/warnings state, then fetches the result rows.
 * Returns the state plus startRun / abortRun / reset and download URLs.
 */
export function useDeleteInactive() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [warnings, setWarnings] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open stream and returns every piece of state to idle. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ completed: 0, total: 0, pct: 0, desc: '' })
    setStats(null)
    setRows([])
    setWarnings([])
    setError(null)
  }, [])

  /**
   * Starts a run with the form payload. A 422 (bad term/cutoff) is shown
   * back on the form via setFormError; anything else becomes the ERROR state.
   */
  const startRun = useCallback(async (formData, setFormError) => {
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
        const msg = formatErrorDetail(err.detail) || 'Failed to start run'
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

      /** Applies one SSE event (start/progress/warning/result/error/cancelled) to state. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress({ completed: 0, total: 0, pct: 0, desc: data.message || 'Starting...' })
        }
        else if (event.type === 'progress') {
          setProgress(p => ({
            completed: data.completed ?? p.completed,
            total: data.total ?? p.total,
            pct: data.pct ?? p.pct,
            desc: data.desc || data.message || p.desc,
          }))
        }
        else if (event.type === 'warning') {
          setWarnings(w => [...w, data.message].filter(Boolean))
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // The job registry emits emit("result", result=...), so the
          // payload is data.result; data.value is kept as a fallback.
          const value = data.result || data.value || {}
          setStats(value.stats || null)
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(r => {
              if (!r.ok) throw new Error(`Could not load results (HTTP ${r.status}).`)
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
          setError('Run cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** A dropped stream ends the run in the ERROR state. */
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

  /**
   * Asks the server to cancel the current job. Deletions already sent to
   * Canvas are not undone; the stream then reports the cancellation.
   */
  const abortRun = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch (e) {
      // ignore — SSE will surface the cancellation event
    }
  }, [jobId])

  const rollbackUrl = jobId && stats?.rollback_available ? `${API_BASE}/${jobId}/rollback` : null
  const downloadUrl = jobId ? `${API_BASE}/${jobId}/download` : null

  return {
    state, jobId, progress, stats, rows, warnings, error,
    startRun, abortRun, reset, rollbackUrl, downloadUrl,
  }
}
