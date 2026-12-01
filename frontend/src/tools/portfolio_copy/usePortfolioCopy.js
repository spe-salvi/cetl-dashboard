/**
 * usePortfolioCopy — manages a portfolio-copy job run.
 *
 * Backend contract (see tools/portfolio_copy/routes.py):
 *   GET    /api/portfolio_copy/profiles     → available profiles
 *   GET    /api/portfolio_copy/config       → which non-live envs are configured
 *   POST   /api/portfolio_copy              → { job_id }
 *   GET    /api/portfolio_copy/{id}/stream  → SSE events
 *   GET    /api/portfolio_copy/{id}         → status snapshot
 *   GET    /api/portfolio_copy/{id}/rows    → completed rows
 *   GET    /api/portfolio_copy/{id}/download → xlsx report
 *   DELETE /api/portfolio_copy/{id}          → request cancellation
 *
 * Unlike portfolio_provisioning/delete_inactive, this tool has a
 * genuine per-request "env" field (live/beta/test) — see
 * tools/portfolio_copy/config.py's module docstring.
 */

import { useState, useRef, useCallback, useEffect } from 'react'

const API_BASE = '/api/portfolio_copy'

export const JOB_STATE = {
  IDLE: 'idle',
  RUNNING: 'running',
  COMPLETE: 'complete',
  ERROR: 'error',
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
 * Loads the profile list and which non-live environments are configured,
 * once on mount. A failed request leaves the safe defaults (no profiles,
 * beta/test unavailable) rather than putting an error body into state.
 */
export function useProfilesAndConfig() {
  const [profiles, setProfiles] = useState([])
  const [betaConfigured, setBetaConfigured] = useState(false)
  const [testConfigured, setTestConfigured] = useState(false)

  useEffect(() => {
    fetch(`${API_BASE}/profiles`)
      .then(r => {
        if (!r.ok) throw new Error('Could not load profiles')
        return r.json()
      })
      .then(list => setProfiles(Array.isArray(list) ? list : []))
      .catch(() => {})
    fetch(`${API_BASE}/config`)
      .then(r => {
        if (!r.ok) throw new Error('Could not load config')
        return r.json()
      })
      .then(cfg => {
        setBetaConfigured(!!cfg.beta_configured)
        setTestConfigured(!!cfg.test_configured)
      })
      .catch(() => {})
  }, [])

  return { profiles, betaConfigured, testConfigured }
}

/**
 * Hook behind the Portfolio Copy page: starts a run, follows its SSE
 * progress stream, then loads the per-portfolio result rows when it finishes.
 */
export function usePortfolioCopy() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ desc: '' })
  const [summary, setSummary] = useState(null)
  const [rows, setRows] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open stream and clears every piece of job state back to idle. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ desc: '' })
    setSummary(null)
    setRows([])
    setError(null)
  }, [])

  /**
   * POSTs the form payload, then listens to the job's event stream. A 422
   * goes back to the form via setFormError; other failures go to ERROR.
   */
  const startRun = useCallback(async (payload, setFormError) => {
    reset()
    setState(JOB_STATE.RUNNING)

    try {
      const res = await fetch(API_BASE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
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

      /** Handles one SSE event from the job registry. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress(p => ({ ...p, desc: 'Starting…' }))
        } else if (event.type === 'progress') {
          setProgress(p => ({ ...p, desc: data.message || p.desc }))
        } else if (event.type === 'warning') {
          setProgress(p => ({ ...p, desc: data.message || p.desc }))
        } else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits emit("result", result=...), so the payload is data.result.
          const value = data.result || {}
          setSummary(value.summary || null)
          setProgress(p => ({ ...p, desc: 'Complete' }))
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

      /** Treats a dropped stream as a failed run. */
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
    state, jobId, progress, summary, rows, error,
    startRun, abortRun, reset, downloadUrl,
  }
}
