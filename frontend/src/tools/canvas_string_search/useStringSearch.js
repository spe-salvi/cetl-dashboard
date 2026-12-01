/**
 * useStringSearch — manages canvas_string_search job lifecycle.
 *
 * Backend contract (see tools/canvas_string_search/routes.py):
 *   POST   /api/canvas_string_search             → { job_id }
 *   GET    /api/canvas_string_search/{id}/stream → SSE events
 *   GET    /api/canvas_string_search/{id}/rows   → completed rows
 *   GET    /api/canvas_string_search/{id}/download → Excel report
 *   DELETE /api/canvas_string_search/{id}        → request cancellation
 *
 * One event type beyond the usual set: "warning", emitted when one or
 * more requested SIS IDs couldn't be resolved or searched. Surfaced via
 * stats.courses_not_found / stats.courses_failed once the run completes.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/canvas_string_search'

export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Turns a FastAPI error `detail` into display text. Pydantic 422s send a
 * list of `{ msg }` objects, which would crash React if rendered directly.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map(d => (typeof d === 'string' ? d : d?.msg))
      .filter(Boolean)
      .join(' ')
  }
  return String(detail)
}

/**
 * React hook that starts a search, follows its progress stream, and loads
 * the result rows. SearchPage reads `state` to decide which panels to show.
 */
export function useStringSearch() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open stream and clears everything back to the idle form. */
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
   * POSTs the form payload, then listens to the job's SSE stream. A 422 is
   * sent back to the form via `setFormError` instead of the error panel.
   */
  const startSearch = useCallback(async (formData, setFormError) => {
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
        const msg = formatDetail(err.detail) || 'Failed to start search'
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

      /** Handles one SSE event from the job stream. */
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
          // Surfaced via stats.courses_not_found / courses_failed once the run completes.
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits the job's return value as data.result.
          const value = data.result || {}
          setStats(value.stats || null)
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(r => {
              if (!r.ok) throw new Error('Could not load results')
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
          setError('Search cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** Treats a dropped stream connection as a failed run. */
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

  /** Asks the server to cancel the current job; the stream then reports "cancelled". */
  const abortSearch = useCallback(async () => {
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
    startSearch, abortSearch, reset, downloadUrl,
  }
}
