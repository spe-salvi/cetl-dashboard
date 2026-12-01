/**
 * usePublishCourses — manages publish_courses job lifecycle.
 *
 * Backend contract (see tools/publish_courses/routes.py):
 *   GET    /api/publish_courses/terms            → term list for the dropdown
 *   POST   /api/publish_courses                  → { job_id }
 *   GET    /api/publish_courses/{id}/stream      → SSE events
 *   GET    /api/publish_courses/{id}/rows        → completed rows
 *   GET    /api/publish_courses/{id}/download    → Excel report — works
 *                                                    identically for a real
 *                                                    run and a dry-run preview
 *   DELETE /api/publish_courses/{id}             → request cancellation
 *
 * One event type beyond the usual set: "warning", emitted when one or more
 * courses ended up FAILED (Canvas rejected the action — commonly
 * unpublishing a course with student submissions). Surfaced via
 * stats.counts.failed once the run completes.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/publish_courses'

export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Turns the server's error `detail` into readable text. Validation errors (422) arrive as a
 * list of objects, which would crash React if shown directly.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map(d => (typeof d === 'string' ? d : d?.msg || ''))
      .filter(Boolean)
      .join(' ')
  }
  return String(detail)
}

/**
 * React hook that runs one publish/unpublish job: starts it, listens for live progress,
 * and loads the result rows when it finishes. The page reads its state to decide what to show.
 */
export function usePublishCourses() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open progress stream and clears everything back to the starting state. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ completed: 0, total: 0, pct: 0, desc: '' })
    setStats(null)
    setRows([])
    setError(null)
  }, [])

  /** Starts a run on the server, then listens to its progress stream until it ends. */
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
        const msg = formatDetail(err.detail) || 'Failed to start run'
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

      /** Handles one progress event from the server and updates state to match. */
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
          // Surfaced via stats.counts.failed once the run completes;
          // nothing to do here beyond letting it pass through.
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits the payload as data.result.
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
          setError('Run cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** The stream dropped (server down or network issue), so the run is shown as failed. */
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

  /** Asks the server to cancel the current run; the stream then reports the cancellation. */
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
