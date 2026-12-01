/**
 * useReconciliation — manages the gold-standard upload + reconciliation
 * call for a completed audit job.
 *
 * Single endpoint, no polling or SSE — reconciliation is a synchronous
 * in-memory join, so this is a plain fetch with multipart form data.
 *
 *   POST /api/accommodations_audit/{jobId}/reconcile
 *     multipart field: gold_standard_file
 *     → { findings, summary, gold_standard_load, scope, report_filename }
 *
 * Only used when an audit ran without a stored report (see ReconciliationPanel).
 */

import { useState, useCallback } from 'react'

const API_BASE = '/api/accommodations_audit'

export const RECONCILE_STATE = {
  IDLE:    'idle',
  RUNNING: 'running',
  DONE:    'done',
  ERROR:   'error',
}

/** Holds the state of a one-off comparison for `jobId`: idle, running, done (with result) or error. */
export function useReconciliation(jobId) {
  const [state, setState] = useState(RECONCILE_STATE.IDLE)
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)

  /** Clears the last result so another file can be compared. */
  const reset = useCallback(() => {
    setState(RECONCILE_STATE.IDLE)
    setResult(null)
    setError(null)
  }, [])

  /** Uploads `file` as multipart field gold_standard_file and stores the comparison result. */
  const runReconciliation = useCallback(async (file) => {
    if (!jobId || !file) return
    setState(RECONCILE_STATE.RUNNING)
    setError(null)

    try {
      const formData = new FormData()
      formData.append('gold_standard_file', file)

      const res = await fetch(`${API_BASE}/${jobId}/reconcile`, {
        method: 'POST',
        body: formData,
      })

      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.detail || 'Reconciliation failed')
      }

      const data = await res.json()
      setResult(data)
      setState(RECONCILE_STATE.DONE)
    } catch (err) {
      setError(err.message)
      setState(RECONCILE_STATE.ERROR)
    }
  }, [jobId])

  return { state, result, error, runReconciliation, reset }
}
