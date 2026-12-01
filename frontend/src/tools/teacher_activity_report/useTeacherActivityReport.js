/**
 * useTeacherActivityReport — manages teacher_activity_report job lifecycle.
 *
 * Backend contract (see tools/teacher_activity_report/routes.py):
 *   GET    /api/teacher_activity_report/config      → { auto_login_available }
 *   POST   /api/teacher_activity_report              → { job_id }
 *   GET    /api/teacher_activity_report/{id}/stream  → SSE events (message-only progress,
 *                                                        no numeric total — this pipeline
 *                                                        scrapes an HTML page per course/teacher
 *                                                        pair, so there's no upfront item count)
 *   GET    /api/teacher_activity_report/{id}/rows    → completed rows
 *   GET    /api/teacher_activity_report/{id}/download → Excel report (single sheet)
 *   DELETE /api/teacher_activity_report/{id}         → request cancellation
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/teacher_activity_report'

/** The four page states the hook moves through: idle form, running report, finished results, or error. */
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
 * Runs one teacher activity report: POSTs the form, follows the SSE
 * stream for progress and warnings, then loads the result rows. Exposes
 * state plus start/abort/reset actions for TeacherActivityPage.
 */
export function useTeacherActivityReport() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [messages, setMessages] = useState([])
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
    setMessages([])
    setWarnings([])
    setStats(null)
    setRows([])
    setError(null)
  }, [])

  /** Start a run; a 422 goes to the form via `setFormError`, any other failure to the page error. */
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

      /** Handle one server event: log progress/warnings, or finish on result/error/cancelled. */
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
            setMessages(prev => [...prev, data.message])
            setWarnings(prev => [...prev, data.message])
          }
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          const result = data.result || {}
          setStats(result.stats || null)
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(r => {
              if (!r.ok) throw new Error(`Failed to load results (HTTP ${r.status})`)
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

  /** Ask the server to cancel the current job; the stream then reports the cancellation. */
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
    state, jobId, messages, warnings, stats, rows, error,
    startReport, abortReport, reset, downloadUrl,
  }
}
