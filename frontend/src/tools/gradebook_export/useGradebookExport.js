/**
 * useGradebookExport — manages gradebook_export job lifecycle.
 *
 * Backend contract (see tools/gradebook_export/routes.py):
 *   GET    /api/gradebook_export/config       -> { auto_login_available } (read by the form)
 *   POST   /api/gradebook_export                -> { job_id }
 *   GET    /api/gradebook_export/{id}/stream    -> SSE events
 *   GET    /api/gradebook_export/{id}/courses   -> completed per-course results
 *   GET    /api/gradebook_export/{id}/download  -> the encrypted archive
 *   DELETE /api/gradebook_export/{id}            -> request cancellation
 *
 * There is no "env" field — like download_course_content/delete_inactive,
 * this tool uses the shared, process-wide CANVAS_ENV switch rather than
 * a per-request toggle.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/gradebook_export'

/** The page's four phases: before a run, while it streams, after it finishes, and after it fails or is cancelled. */
export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Runs one gradebook export from the page: starts the job, follows its SSE
 * stream into messages/warnings, then loads the per-course results and the
 * archive download link. Returns the run state plus start/abort/reset actions.
 */
export function useGradebookExport() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [messages, setMessages] = useState([])
  const [summary, setSummary] = useState(null)
  const [courses, setCourses] = useState([])
  const [warnings, setWarnings] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open stream and clears everything back to the idle form. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setMessages([])
    setSummary(null)
    setCourses([])
    setWarnings([])
    setError(null)
  }, [])

  /**
   * POSTs the form to start a run and subscribes to its event stream. A 422
   * is shown on the form via setFormError; other failures put the page in ERROR.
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
        const msg = err.detail || 'Failed to start run'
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

      /** Routes one SSE event: progress/warning lines accumulate; result, error and cancelled end the run. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start' || event.type === 'progress') {
          if (data.message) {
            setMessages(prev => [...prev, data.message])
          }
        }
        else if (event.type === 'warning') {
          if (data.message) {
            setWarnings(w => [...w, data.message])
          }
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          const value = data.result || {}
          setSummary(value)
          if (value.total_courses > 0) {
            fetch(`${API_BASE}/${job_id}/courses`)
              .then(r => r.json())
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

      /** Treats a dropped stream as a failed run (the job itself may still be running on the server). */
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

  /** Asks the server to cancel the current job; the stream's 'cancelled' event updates the page. */
  const abortRun = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch (e) {
      // ignore — SSE will surface the cancellation event
    }
  }, [jobId])

  const downloadUrl = jobId && summary?.archive_path ? `${API_BASE}/${jobId}/download` : null

  return {
    state, jobId, messages, summary, courses, warnings, error,
    startRun, abortRun, reset, downloadUrl,
  }
}
