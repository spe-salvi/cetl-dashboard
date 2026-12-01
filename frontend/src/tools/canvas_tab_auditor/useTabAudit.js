/**
 * useTabAudit — manages canvas_tab_auditor job lifecycle.
 *
 * Backend contract (see tools/canvas_tab_auditor/routes.py and
 * orchestration.py):
 *   POST   /api/canvas_tab_auditor             → { job_id }
 *   GET    /api/canvas_tab_auditor/{id}/stream → SSE events
 *   GET    /api/canvas_tab_auditor/{id}/rows   → completed rows
 *   GET    /api/canvas_tab_auditor/{id}/download → Excel report
 *   DELETE /api/canvas_tab_auditor/{id}        → request cancellation
 *
 * Result shape (job.result, also embedded in the terminal SSE event's
 * data.result): { rows, stats, metrics } — stats fields are
 * tool_name/total_courses/courses_enabled/courses_disabled/errors/
 * success_rate, matching orchestration.py's run_tab_audit exactly.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/canvas_tab_auditor'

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
 * React hook that runs one tab audit: starts the job, follows its live progress stream,
 * and loads the result rows when it finishes. The page reads its state to decide what to show.
 */
export function useTabAudit() {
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

  /**
   * Starts an audit on the server, then listens to its progress stream until it ends.
   * A 422 validation error goes back to the form via `setFormError` instead of the error state.
   */
  const startAudit = useCallback(async (formData, setFormError) => {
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
        const msg = formatDetail(err.detail) || 'Failed to start audit'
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
          setProgress({
            completed: data.completed,
            total: data.total,
            pct: data.pct,
            desc: data.desc || '',
          })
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
          setError('Audit cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** The stream dropped (server down or network issue), so the audit is shown as failed. */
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

  /** Asks the server to cancel the current audit; the stream then reports the cancellation. */
  const abortAudit = useCallback(async () => {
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
    startAudit, abortAudit, reset, downloadUrl,
  }
}
