/**
 * useMsLtiReport — manages ms_lti_report job lifecycle.
 *
 * Backend contract (see tools/ms_lti_report/routes.py):
 *   GET    /api/ms_lti_report/config      → { beta_configured }
 *   POST   /api/ms_lti_report             → { job_id }
 *   GET    /api/ms_lti_report/{id}/stream → SSE events
 *   GET    /api/ms_lti_report/{id}/rows   → completed rows
 *   GET    /api/ms_lti_report/{id}/download → Excel report
 *   DELETE /api/ms_lti_report/{id}        → request cancellation
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/ms_lti_report'

/** The four page states the hook moves through: idle form, running scan, finished results, or error. */
export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Turn a FastAPI error `detail` into display text. Pydantic 422s send an
 * array of `{msg, ...}` objects, which would crash React if rendered directly.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map(d => d?.msg || String(d)).join(' ')
  return String(detail)
}

/**
 * Drives one MS LTI scan from the page: POSTs the form, follows the job's SSE
 * stream for progress, then loads the result rows. Exposes state plus
 * start/abort/reset actions for MsLtiPage.
 */
export function useMsLtiReport() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Close any open stream and return every piece of state to its initial value. */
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
   * Start a scan with the form's payload. A 422 goes back to the form via
   * setFormError; any other failure puts the page in the ERROR state.
   */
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

      /** Handle one server event: update progress, or finish on result/error/cancelled. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress({ completed: 0, total: 0, pct: 0, desc: data.message || 'Starting...' })
        }
        else if (event.type === 'progress') {
          setProgress({
            completed: data.completed ?? 0,
            total: data.total ?? 0,
            pct: data.pct ?? 0,
            desc: data.desc || '',
          })
        }
        else if (event.type === 'warning') {
          // Surfaced via stats.types_found === 0 once the run completes.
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
          setError('Scan cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** The stream dropped before a terminal event; treat it as a failed scan. */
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
    state, jobId, progress, stats, rows, error,
    startScan, abortScan, reset, downloadUrl,
  }
}
