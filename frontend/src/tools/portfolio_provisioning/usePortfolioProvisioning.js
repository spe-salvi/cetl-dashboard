/**
 * usePortfolioProvisioning — the two hooks behind the Portfolio Provisioning
 * page: useSingleHire (one professor, answered synchronously) and useBatch
 * (an uploaded spreadsheet, run as a background job followed over SSE).
 *
 * Backend contract (see tools/portfolio_provisioning/routes.py):
 *   POST   /api/portfolio_provisioning/single      → synchronous single-hire result
 *   POST   /api/portfolio_provisioning              → { job_id } (multipart upload)
 *   GET    /api/portfolio_provisioning/{id}/stream  → SSE events
 *   GET    /api/portfolio_provisioning/{id}/rows    → completed rows
 *   GET    /api/portfolio_provisioning/{id}/skipped → blank-row skip descriptions
 *   GET    /api/portfolio_provisioning/{id}/download → color-coded xlsx report
 *   DELETE /api/portfolio_provisioning/{id}          → request cancellation
 *
 * No "env" field — the Canvas environment is fixed for the whole
 * dashboard process via CANVAS_ENV, same convention as delete_inactive.
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/portfolio_provisioning'

/**
 * Turn a FastAPI error `detail` into display text. Our own 422s send a
 * string; Pydantic validation 422s send an array of `{ msg }` objects,
 * which would crash React if rendered directly.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (Array.isArray(detail)) return detail.map(d => d?.msg ?? String(d)).join(' ')
  return typeof detail === 'string' ? detail : JSON.stringify(detail)
}

/** Batch run lifecycle states the page switches its layout on. */
export const JOB_STATE = {
  IDLE: 'idle',
  RUNNING: 'running',
  COMPLETE: 'complete',
  ERROR: 'error',
}

// ── Single hire ─────────────────────────────────────────────────────────

/**
 * Single-hire flow: POSTs one professor/department pair to /single and keeps
 * the response (success, failure, or an ambiguity with candidates to pick).
 */
export function useSingleHire() {
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)

  /** POST one request; stores and returns the response body, or null after setting `error`. */
  const submit = useCallback(async (payload) => {
    setLoading(true)
    setError(null)
    try {
      const res = await fetch(`${API_BASE}/single`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(formatDetail(err.detail) || 'Request failed')
      }
      const body = await res.json()
      setResult(body)
      return body
    } catch (err) {
      setError(err.message)
      return null
    } finally {
      setLoading(false)
    }
  }, [])

  /** Clear the last result and error (called whenever the form inputs change). */
  const reset = useCallback(() => {
    setResult(null)
    setError(null)
  }, [])

  return { loading, result, error, submit, reset }
}

// ── Batch ────────────────────────────────────────────────────────────────

/**
 * Batch flow: uploads the spreadsheet, follows the job's SSE progress, then
 * loads the result rows. Exposes abort (DELETE) and the xlsx download URL.
 */
export function useBatch() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [skipped, setSkipped] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Close any open stream and return everything to the idle state. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ completed: 0, total: 0, pct: 0, desc: '' })
    setStats(null)
    setRows([])
    setSkipped([])
    setError(null)
  }, [])

  /**
   * Upload the sheet and start a job. A 422 (bad sheet or options) goes to the
   * form via setFormError and leaves the page idle; other failures show as ERROR.
   */
  const startRun = useCallback(async (file, options, setFormError) => {
    reset()
    setState(JOB_STATE.RUNNING)

    try {
      const form = new FormData()
      form.append('file', file)
      form.append('dry_run', String(options.dry_run))
      form.append('professor_mode', options.professor_mode)
      form.append('department_mode', options.department_mode)

      const res = await fetch(API_BASE, { method: 'POST', body: form })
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

      /** Handle one SSE event from the job: progress updates, then a terminal result/error/cancelled. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress(p => ({ ...p, total: data.total ?? p.total, desc: 'Starting…' }))
        } else if (event.type === 'progress') {
          setProgress(p => ({
            completed: data.completed ?? p.completed,
            total: data.total ?? p.total,
            pct: data.pct ?? p.pct,
            desc: data.desc || data.message || p.desc,
          }))
        } else if (event.type === 'warning') {
          // surfaced via skipped/stats already; no separate warning list for this tool
        } else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits emit("result", result=...), so the payload is data.result.
          const value = data.result || {}
          setStats(value.stats || null)
          setSkipped(Array.isArray(value.skipped) ? value.skipped : [])
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(async r => {
              if (!r.ok) {
                const err = await r.json().catch(() => ({}))
                throw new Error(formatDetail(err.detail) || `Failed to load results (${r.status})`)
              }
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
        } else if (event.type === 'error') {
          es.close()
          esRef.current = null
          setError(data.error || data.message || 'An unexpected error occurred.')
          setState(JOB_STATE.ERROR)
        } else if (event.type === 'cancelled') {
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

  /** Ask the server to cancel the running job; the stream then delivers a `cancelled` event. */
  const abortRun = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch (e) {
      // ignore — SSE will surface the cancellation event
    }
  }, [jobId])

  const downloadUrl = jobId && state === JOB_STATE.COMPLETE ? `${API_BASE}/${jobId}/download` : null

  return {
    state, jobId, progress, stats, rows, skipped, error,
    startRun, abortRun, reset, downloadUrl,
  }
}
