/**
 * useDownloadCourseContent — manages download_course_content job lifecycle.
 *
 * Backend contract (see tools/download_course_content/routes.py):
 *   POST   /api/download_course_content               → { job_id } (optional term_id override)
 *   GET    /api/download_course_content/{id}/stream    → SSE events
 *   GET    /api/download_course_content/{id}/courses   → completed per-course results
 *   GET    /api/download_course_content/{id}/download  → the encrypted archive
 *   DELETE /api/download_course_content/{id}            → request cancellation
 *
 * There is no "env" field in the request — like delete_inactive/
 * publish_courses/portfolio_provisioning, this tool uses the shared,
 * process-wide CANVAS_ENV switch rather than a per-request toggle.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/download_course_content'

/** The page's four states: nothing started, running, finished with results, or failed/cancelled. */
export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Turn a FastAPI error `detail` into one readable string. Pydantic 422s
 * send an array of `{msg, ...}` objects, which React can't render directly.
 */
function detailMessage(detail) {
  if (Array.isArray(detail)) return detail.map(d => d?.msg || String(d)).join('; ')
  return typeof detail === 'string' ? detail : ''
}

/**
 * Drives one export run for the page: starts the job, follows its SSE
 * stream, loads the per-course results when it finishes, and exposes the
 * archive download link (only when the run produced an archive).
 */
export function useDownloadCourseContent() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [courseStatuses, setCourseStatuses] = useState({})
  const [summary, setSummary] = useState(null)
  const [courses, setCourses] = useState([])
  const [warnings, setWarnings] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Close any open stream and return every piece of run state to its starting value. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ completed: 0, total: 0, pct: 0, desc: '' })
    setCourseStatuses({})
    setSummary(null)
    setCourses([])
    setWarnings([])
    setError(null)
  }, [])

  /**
   * POST the form to start a run, then subscribe to its progress stream.
   * A 422 (bad input) goes back to the form via setFormError instead of
   * failing the page.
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
        const msg = detailMessage(err.detail) || 'Failed to start run'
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

      /** Handle one SSE event from the job: start, progress, warning, or a terminal result/error/cancelled. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress(p => ({ ...p, desc: data.message || 'Starting...' }))
        }
        else if (event.type === 'progress') {
          if (data.course_id != null) {
            setCourseStatuses(prev => ({
              ...prev,
              [data.course_id]: { course_code: data.course_code, status: data.status },
            }))
          }
          setProgress(p => ({
            completed: data.completed ?? p.completed,
            total: data.total ?? p.total,
            pct: data.pct ?? p.pct,
            desc: data.message || (data.course_code ? `${data.course_code}: ${data.status}` : p.desc),
          }))
        }
        else if (event.type === 'warning') {
          setWarnings(w => [...w, data.message].filter(Boolean))
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          const value = data.result || {}
          setSummary(value)
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          if (value.total_courses > 0) {
            fetch(`${API_BASE}/${job_id}/courses`)
              .then(r => {
                if (!r.ok) throw new Error(`Failed to load course results (HTTP ${r.status})`)
                return r.json()
              })
              .then(rows => {
                setCourses(rows)
                setState(JOB_STATE.COMPLETE)
              })
              .catch(err => {
                setError(err.message)
                setState(JOB_STATE.ERROR)
              })
          } else {
            setState(JOB_STATE.COMPLETE)
          }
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

      /** The stream dropped before a terminal event arrived. */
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

  /** Ask the server to cancel the current run (it also deletes the run's temp files). */
  const abortRun = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch (e) {
      // ignore — SSE will surface the cancellation event
    }
  }, [jobId])

  const downloadUrl = jobId && summary?.has_archive ? `${API_BASE}/${jobId}/download` : null

  return {
    state, jobId, progress, courseStatuses, summary, courses, warnings, error,
    startRun, abortRun, reset, downloadUrl,
  }
}
