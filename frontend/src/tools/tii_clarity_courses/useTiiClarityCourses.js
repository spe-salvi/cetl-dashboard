/**
 * useTiiClarityCourses — manages tii_clarity_courses job lifecycle.
 *
 * Backend contract (see tools/tii_clarity_courses/routes.py):
 *   GET    /api/tii_clarity_courses/config      → { default_terms, beta_configured }
 *   POST   /api/tii_clarity_courses             → { job_id }
 *   GET    /api/tii_clarity_courses/{id}/stream → SSE events
 *   GET    /api/tii_clarity_courses/{id}/rows   → completed rows
 *   GET    /api/tii_clarity_courses/{id}/download → Excel report
 *   DELETE /api/tii_clarity_courses/{id}        → request cancellation
 *
 * Progress events carry a "phase" field ("terms" while listing courses
 * per term, "courses" while scanning each course's assignments) since
 * the run has two distinct stages with different progress shapes.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/tii_clarity_courses'

const INITIAL_PROGRESS = { phase: 'terms', completed: 0, total: 0, pct: 0, desc: '' }

/** The four page states the hook moves through: idle form, running scan, finished results, or error. */
export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Turn a FastAPI error `detail` into display text. Pydantic 422s send an
 * array of `{msg, ...}` objects, which React can't render directly.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map(d => d?.msg || String(d)).join(' ')
  return String(detail)
}

/**
 * Runs one Clarity scan: POSTs the form, follows the SSE stream for
 * progress and warnings, then loads the result rows. Exposes state plus
 * start/abort/reset actions for TiiClarityPage.
 */
export function useTiiClarityCourses() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState(INITIAL_PROGRESS)
  const [warnings, setWarnings] = useState([])
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Close any open stream and return everything to the idle state. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress(INITIAL_PROGRESS)
    setWarnings([])
    setStats(null)
    setRows([])
    setError(null)
  }, [])

  /** Start a scan; a 422 goes to the form via `setFormError`, any other failure to the page error. */
  const startScan = useCallback(async (formData, setFormError) => {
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
        const msg = formatDetail(err.detail) || 'Failed to start scan'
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

      /** Handle one server event: update progress, collect warnings, or finish the run. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress({ ...INITIAL_PROGRESS, desc: data.message || 'Starting...' })
        }
        else if (event.type === 'progress') {
          setProgress({
            phase: data.phase,
            completed: data.completed ?? 0,
            total: data.total ?? 0,
            pct: data.pct ?? 0,
            desc: data.desc || '',
          })
        }
        else if (event.type === 'warning') {
          if (data.message) setWarnings(prev => [...prev, data.message])
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits the orchestrator's return value under `result`.
          const result = data.result || {}
          setStats(result.stats || null)
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(async r => {
              if (!r.ok) {
                const body = await r.json().catch(() => ({}))
                throw new Error(formatDetail(body.detail) || `Failed to load results (HTTP ${r.status})`)
              }
              return r.json()
            })
            .then(rowsPayload => {
              setRows(Array.isArray(rowsPayload) ? rowsPayload : [])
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
          setError('Scan cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** A dropped stream ends the run in the error state. */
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

  /** Ask the server to cancel the current scan; the SSE stream then reports the cancellation. */
  const abortScan = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch (e) {
      // ignore — SSE will surface the cancellation event
    }
  }, [jobId])

  const downloadUrl = jobId ? `${API_BASE}/${jobId}/download` : null

  return {
    state, jobId, progress, warnings, stats, rows, error,
    startScan, abortScan, reset, downloadUrl,
  }
}
