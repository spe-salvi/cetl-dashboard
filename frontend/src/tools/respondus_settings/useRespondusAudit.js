/**
 * useRespondusAudit — manages respondus_settings job lifecycle.
 *
 * Backend contract (see tools/respondus_settings/routes.py):
 *   POST   /api/respondus_settings             → { job_id }
 *   GET    /api/respondus_settings/{id}/stream → SSE events
 *   GET    /api/respondus_settings/{id}/rows   → completed summary rows
 *   GET    /api/respondus_settings/{id}/download → Excel report (Errors/Items/Course Summary)
 *   DELETE /api/respondus_settings/{id}        → request cancellation
 *
 * Result shape: { errors, items, summary, stats, metrics }. Only
 * `summary` is fetched for the in-app table — the errors/items sheets
 * are large and detailed enough that they're download-only.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/respondus_settings'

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
 * Hook behind the Respondus Settings page: starts an audit, follows its SSE
 * progress stream, then loads the per-course summary rows when it finishes.
 */
export function useRespondusAudit() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [instance, setInstance] = useState(null)
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open stream and clears every piece of job state back to idle. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ completed: 0, total: 0, pct: 0, desc: '' })
    setStats(null)
    setRows([])
    setInstance(null)
    setError(null)
  }, [])

  /**
   * POSTs the form payload, then listens to the job's event stream. A 422
   * goes back to the form via setFormError; other failures go to ERROR.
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

      /** Handles one SSE event from the job registry. */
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
          // Per-course failures are summarised by stats.api_errors once complete.
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits emit("result", result=...), so the payload is data.result.
          const value = data.result || {}
          setStats(value.stats || null)
          setInstance(value.instance || null)
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(r => {
              if (!r.ok) throw new Error('Could not load results')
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
          setError('Audit cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** Treats a dropped stream as a failed audit. */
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

  /** Asks the server to cancel the running job; the stream then reports "cancelled". */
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
    state, jobId, progress, stats, rows, instance, error,
    startAudit, abortAudit, reset, downloadUrl,
  }
}
