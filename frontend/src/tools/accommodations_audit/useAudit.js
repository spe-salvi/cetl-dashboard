/**
 * useAudit — manages accommodations_audit job lifecycle.
 *
 * Backend contract (see tools/accommodations_audit/routes.py):
 *   POST   /api/accommodations_audit             → { job_id }  (CAS comparison audit)
 *   POST   /api/accommodations_audit/extensions  → { job_id }  (extensions & attempts report)
 *   GET    /api/accommodations_audit/{id}/stream → SSE events
 *   GET    /api/accommodations_audit/{id}/rows   → completed rows
 *   GET    /api/accommodations_audit/{id}/reconciliation → comparison with the stored report
 *   GET    /api/accommodations_audit/{id}/download → Excel report
 *   DELETE /api/accommodations_audit/{id}        → request cancellation
 *
 * SSE event shape (from elearning_shared.jobs.Event.to_dict()):
 *   { type: 'start'    | 'progress' | 'enrich' | 'result' | 'error' | 'cancelled',
 *     data: { … type-specific fields … },
 *     timestamp: '…' }
 *
 * The `result` event carries `data.result`, the full result dict
 * (`{ rows, metrics, warnings, reconciliation, … }`). For large audits, rows may be sizable, so this
 * hook ignores that and fetches the rows separately via /rows — the SSE
 * event only tells us we're done.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/accommodations_audit'

export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Runs one job at a time: starts it, follows its SSE progress, then loads
 * rows (and the stored-report comparison, if one ran). Returns the job state
 * plus start/abort/reset actions and the Excel download URL.
 *
 * `startPath` picks the job: '' (default) for the CAS comparison audit,
 * '/extensions' for the stand-alone extensions & attempts report. Both are
 * followed, fetched and downloaded the same way.
 */
export function useAudit(startPath = '') {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [metrics, setMetrics] = useState(null)
  const [warnings, setWarnings] = useState([])
  const [comparison, setComparison] = useState(null)
  const [rows, setRows] = useState([])
  const [error, setError] = useState(null)
  const [phase, setPhase] = useState('')  // 'auditing' | 'enriching' | ''
  const esRef = useRef(null)

  /** Closes any open stream and clears everything back to the idle state. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ completed: 0, total: 0, pct: 0, desc: '' })
    setMetrics(null)
    setWarnings([])
    setComparison(null)
    setRows([])
    setError(null)
    setPhase('')
  }, [])

  /**
   * POSTs the form payload and opens the progress stream. A 422 is shown in
   * the form via `setFormError`; any other failure puts the hook in ERROR.
   */
  const startAudit = useCallback(async (formData, setFormError) => {
    reset()
    setState(JOB_STATE.RUNNING)
    setPhase('auditing')

    try {
      // Start the job
      const res = await fetch(`${API_BASE}${startPath}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(formData),
      })
      if (!res.ok) {
        const err = await res.json()
        const msg = err.detail || 'Failed to start audit'
        // 422 validation errors belong in the form, not the progress card.
        // 503 means missing config (Canvas env vars) — flag it separately.
        if (res.status === 422 && setFormError) {
          setFormError(msg)
          setState(JOB_STATE.IDLE)
          setPhase('')
          return
        }
        throw new Error(msg)
      }
      const { job_id } = await res.json()
      setJobId(job_id)

      // Open SSE stream
      const es = new EventSource(`${API_BASE}/${job_id}/stream`)
      esRef.current = es

      /** Handles one job event: start/progress/enrich update the bar; result/error/cancelled end the run. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress({
            completed: 0,
            total: data.total || 0,
            pct: 0,
            desc: 'Starting...',
          })
        }
        else if (event.type === 'progress') {
          setProgress({
            completed: data.completed,
            total: data.total,
            pct: data.pct,
            desc: data.desc || '',
          })
        }
        else if (event.type === 'enrich') {
          setPhase('enriching')
          setProgress(p => ({ ...p, desc: data.message }))
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // The runner emits the full result dict returned by run_audit as
          // event.data.result (elearning_shared.jobs: emit("result", result=...)).
          // Take metrics/warnings from the event; fetch rows separately (they can be large).
          const value = data.result || data.value || {}
          setMetrics(value.metrics || null)
          setWarnings(value.warnings || [])
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          setPhase('')
          // Rows are fetched separately (they can be large). If the audit was
          // compared against a stored report, the findings come the same way.
          const rowsRequest = fetch(`${API_BASE}/${job_id}/rows`).then(r => r.json())
          const comparisonRequest = value.reconciliation
            ? fetch(`${API_BASE}/${job_id}/reconciliation`)
                .then(r => (r.ok ? r.json() : null))
                .catch(() => null)
            : Promise.resolve(null)
          Promise.all([rowsRequest, comparisonRequest])
            .then(([rowsPayload, comparisonPayload]) => {
              setRows(rowsPayload)
              setComparison(comparisonPayload)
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
          setPhase('')
        }
        else if (event.type === 'cancelled') {
          es.close()
          esRef.current = null
          setError('Audit cancelled.')
          setState(JOB_STATE.ERROR)
          setPhase('')
        }
      }

      /** The stream dropped before a terminal event (server restart, network loss). */
      es.onerror = () => {
        if (esRef.current) {
          esRef.current.close()
          esRef.current = null
        }
        setError('Connection to server lost.')
        setState(JOB_STATE.ERROR)
        setPhase('')
      }

    } catch (err) {
      setError(err.message)
      setState(JOB_STATE.ERROR)
      setPhase('')
    }
  }, [reset, startPath])

  /** Asks the server to cancel the running job; the stream then reports 'cancelled'. */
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
    state, jobId, progress, metrics, warnings, comparison, rows, error, phase,
    startAudit, abortAudit, reset, downloadUrl,
  }
}
